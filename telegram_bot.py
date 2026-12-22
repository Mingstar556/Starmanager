"""Telegram Bot integration (@Starmanager007_bot) with custom buttons on every message."""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta
from typing import Any

import httpx

from agents import (
    DISCOVERY_QUESTIONS,
    create_custom_content,
    format_item_telegram,
    pick_random_question,
    planner,
    researcher,
    run_agent_pipeline,
)
from db import (
    add_agent_log,
    delete_content_item,
    get_content_item,
    get_sheet_data,
    list_content_items,
    list_users,
    mark_slot_sent,
    now_local,
    update_content_item,
    update_user_fields,
    upsert_user,
)

log = logging.getLogger("starmanager.telegram")

MEAL_SLOTS: list[tuple[str, int, int, str]] = [
    ("meal_0800", 8, 0, "☀️ Good morning! It's 8:00 AM — have you had breakfast yet?"),
    ("meal_1200", 12, 0, "🌤️ Lunch check-in (12:00 PM) — have you eaten yet?"),
    ("meal_1930", 19, 30, "🌙 Evening check-in (7:30 PM) — did you eat dinner yet?"),
]

CONTENT_SLOTS: list[tuple[str, int, int]] = [
    ("update_1000", 10, 0),
    ("question_1500", 15, 0),
    ("recap_2100", 21, 0),
]


def get_token() -> str:
    return os.getenv("TELEGRAMBOT_TOKEN", "").strip()


def get_public_url() -> str:
    """Return HTTPS public URL from PUBLIC_URL or Render's RENDER_EXTERNAL_URL."""
    return (os.getenv("PUBLIC_URL", "").strip() or os.getenv("RENDER_EXTERNAL_URL", "").strip())


def default_buttons(include_webapp: bool = True) -> list[list[dict[str, Any]]]:
    """Always return custom inline buttons; attach web_app button only on HTTPS."""
    rows: list[list[dict[str, Any]]] = [
        [
            {"text": "✨ Plan 2 Videos", "callback_data": "plan:generate"},
            {"text": "🔥 Trending Now", "callback_data": "plan:trends"},
        ],
        [
            {"text": "📅 My Calendar", "callback_data": "plan:list"},
            {"text": "🎲 Ask Me Idea", "callback_data": "ask:next"},
        ],
    ]
    public_url = get_public_url().rstrip("/")
    if include_webapp and public_url.startswith("https://"):
        rows.append([
            {"text": "🗓️ Calendar Mini App", "web_app": {"url": public_url}},
            {"text": "📋 Sheet Mini App", "web_app": {"url": f"{public_url}/sheet/"}},
        ])
    return rows


def meal_buttons() -> list[list[dict[str, Any]]]:
    return [
        [
            {"text": "✅ Yes, I ate!", "callback_data": "meal:yes"},
            {"text": "🍜 Eating soon", "callback_data": "meal:soon"},
        ],
        [
            {"text": "⏰ Remind in 30m", "callback_data": "meal:snooze"},
            {"text": "📅 Today's Content", "callback_data": "plan:list"},
        ],
    ]


def item_buttons(item_id: int) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = [
        [
            {"text": "✅ Mark Posted", "callback_data": f"item:done:{item_id}"},
            {"text": "🎬 Filming Now", "callback_data": f"item:film:{item_id}"},
        ],
        [
            {"text": "⏩ Busy (+2d)", "callback_data": f"item:resched_2d:{item_id}"},
            {"text": "🗓️ Move Weekend", "callback_data": f"item:resched_wknd:{item_id}"},
        ],
        [
            {"text": "💬 Custom Reschedule", "callback_data": f"item:resched_ask:{item_id}"},
            {"text": "🗑️ Delete", "callback_data": f"item:delete:{item_id}"},
        ],
        [
            {"text": "📅 Full Calendar", "callback_data": "plan:list"},
        ],
    ]
    public_url = get_public_url().rstrip("/")
    if public_url.startswith("https://"):
        rows.append([
            {"text": "🗓️ Calendar", "web_app": {"url": public_url}},
            {"text": "📋 Sheet", "web_app": {"url": f"{public_url}/sheet/"}},
        ])
    return rows


class TelegramBot:
    """Async Telegram Bot API client with polling + proactive scheduler."""

    def __init__(self) -> None:
        self.offset = 0
        self.bot_username = "Starmanager007_bot"
        self.connected = False

    def _base_url(self) -> str:
        return f"https://api.telegram.org/bot{get_token()}"

    async def api_call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        token = get_token()
        if not token:
            return {"ok": False, "description": "Missing TELEGRAMBOT_TOKEN"}
        async with httpx.AsyncClient(timeout=35.0) as client:
            resp = await client.post(f"{self._base_url()}/{method}", json=payload or {})
            return resp.json()

    async def verify_connection(self) -> dict[str, Any]:
        res = await self.api_call("getMe")
        if res.get("ok"):
            self.connected = True
            self.bot_username = res["result"].get("username", self.bot_username)
            public_url = get_public_url()
            if public_url.startswith("https://"):
                await self.api_call(
                    "setChatMenuButton",
                    {"menu_button": {"type": "web_app", "text": "Calendar", "web_app": {"url": public_url}}},
                )
        return res

    async def send_message(
        self,
        chat_id: int,
        text: str,
        buttons: list[list[dict[str, Any]]] | None = None,
        parse_mode: str | None = "Markdown",
    ) -> dict[str, Any]:
        """Send a Telegram message; ALWAYS attaches custom inline buttons."""
        if not chat_id:
            return {"ok": False, "description": "No chat_id"}
        kb = buttons if buttons else default_buttons()
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4000],
            "reply_markup": {"inline_keyboard": kb},
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        res = await self.api_call("sendMessage", payload)
        # Fallback without Markdown if dynamic trend text has unmatched formatting chars.
        if not res.get("ok") and parse_mode:
            payload.pop("parse_mode", None)
            res = await self.api_call("sendMessage", payload)
        return res

    async def answer_callback(self, callback_id: str, text: str = "") -> None:
        await self.api_call(
            "answerCallbackQuery",
            {"callback_query_id": callback_id, "text": text[:180]},
        )

    async def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            await self._handle_callback(update["callback_query"])
            return
        msg = update.get("message")
        if not msg:
            return
        chat_id = msg["chat"]["id"]
        username = msg.get("from", {}).get("username", "") or msg.get("from", {}).get("first_name", "")
        user = upsert_user(chat_id, username)
        text = (msg.get("text") or "").strip()
        if not text:
            await self.send_message(chat_id, "Send me text or tap a button below 👇")
            return

        if text.startswith("/"):
            head, _, rest = text.partition(" ")
            cmd = head.split("@")[0].lower()
            arg = rest.strip()
            if cmd == "/start":
                await self._cmd_start(chat_id, user)
            elif cmd == "/plan":
                await self._cmd_plan(chat_id, user)
            elif cmd == "/write":
                await self._cmd_write(chat_id, user, arg)
            elif cmd == "/trends":
                await self._cmd_trends(chat_id, user)
            elif cmd == "/calendar":
                await self._cmd_calendar(chat_id)
            elif cmd == "/sheet":
                await self._cmd_sheet(chat_id)
            elif cmd == "/meal":
                await self.send_message(chat_id, "🍽️ Quick check — have you eaten yet?", meal_buttons())
            elif cmd == "/ask":
                await self._send_random_question(chat_id)
            elif cmd == "/help":
                await self.send_message(
                    chat_id,
                    "🤖 *StarManager Commands*\n"
                    "/plan — Agents research trends & plan 2 TikToks/week\n"
                    "/write — Plan your own date & topic (e.g. /write Dec 25 desk setup)\n"
                    "/trends — Live social media trend scan\n"
                    "/calendar — View planned & future TikTok slots\n"
                    "/sheet — Open Name & Check Sheet Mini App\n"
                    "/ask — Answer a quick idea prompt\n"
                    "/meal — Meal check-in\n\n"
                    "Or tell me if you're busy (e.g. *'really busy, move to weekend'*) and I'll reschedule!",
                )
            else:
                await self._handle_free_text(chat_id, user, text)
        else:
            await self._handle_free_text(chat_id, user, text)

    async def _cmd_start(self, chat_id: int, user: dict[str, Any]) -> None:
        items = list_content_items(chat_id)
        if not items:
            items = await run_agent_pipeline(
                chat_id,
                niche=user["niche"],
                vibe=user["vibe"],
                duration_pref=user["duration_pref"],
                count=2,
            )
        public_url = get_public_url()
        mini_hint = f"\n🌐 Mini App: {public_url}" if public_url else ""
        await self.send_message(
            chat_id,
            f"👋 Hey {user.get('username') or 'Creator'}! I'm *@{self.bot_username}*.\n\n"
            "Your 3 agents are active:\n"
            "1️⃣ *Researcher Agent* — scans live social trends\n"
            "2️⃣ *Content Planner* — books 2 TikTok algorithm slots/week\n"
            "3️⃣ *Content Writer* — writes full hook, script, caption & to-dos\n\n"
            f"📅 You already have *{len(items)} videos* on your Calendar.\n"
            "⏰ Meal check-ins set for *08:00, 12:00, 19:30*."
            f"{mini_hint}",
        )

    async def _cmd_plan(self, chat_id: int, user: dict[str, Any], focus: str = "") -> None:
        await self.send_message(
            chat_id,
            "🧠 Researcher + Planner + Writer agents are collaborating on 2 new TikToks...",
            [[
                {"text": "📅 Check Calendar", "callback_data": "plan:list"},
                {"text": "🔥 View Trends", "callback_data": "plan:trends"},
            ]],
        )
        created = await run_agent_pipeline(
            chat_id,
            niche=user["niche"],
            vibe=user["vibe"],
            duration_pref=user["duration_pref"],
            count=2,
            custom_focus=focus,
        )
        for item in created:
            await self.send_message(
                chat_id,
                format_item_telegram(item),
                item_buttons(item["id"]),
            )

    async def _cmd_write(self, chat_id: int, user: dict[str, Any], arg: str) -> None:
        if not arg:
            update_user_fields(chat_id, pending_action="write", pending_item_id=None)
            await self.send_message(
                chat_id,
                "✍️ *Custom Content Plan*\n"
                "Send me the *date* and *topic* (e.g. `2026-12-24 AI desk setup` or `Friday morning routine`), "
                "or pick a quick date below:",
                [
                    [
                        {"text": "📅 Tomorrow", "callback_data": "write:tomorrow"},
                        {"text": "📅 This Weekend", "callback_data": "write:weekend"},
                    ],
                    [
                        {"text": "📅 Next Monday", "callback_data": "write:monday"},
                        {"text": "📅 My Calendar", "callback_data": "plan:list"},
                    ],
                ],
            )
            return
        update_user_fields(chat_id, pending_action="", pending_item_id=None)
        item = await create_custom_content(
            chat_id=chat_id,
            raw_input=arg,
            niche=user["niche"],
            vibe=user["vibe"],
            duration_pref=user["duration_pref"],
        )
        await self.send_message(
            chat_id,
            f"✨ Planned on your Calendar for *{item['scheduled_date']} {item['scheduled_time']}*!\n\n"
            + format_item_telegram(item),
            item_buttons(item["id"]),
        )

    async def _cmd_trends(self, chat_id: int, user: dict[str, Any]) -> None:
        trends = await researcher.fetch_trends(user["niche"], limit=4)
        lines = "\n\n".join(
            f"*{i+1}. {t['topic']}*\n_{t['angle']}_\nSource: {t['source']} • {t['signal']}"
            for i, t in enumerate(trends)
        )
        await self.send_message(
            chat_id,
            f"🔥 *Trending Now for {user['niche']}*\n\n{lines}",
            [[
                {"text": "✨ Turn Into 2 Videos", "callback_data": "plan:generate"},
                {"text": "🔄 Refresh Trends", "callback_data": "plan:trends"},
            ], *default_buttons()[1:]],
        )

    async def _cmd_sheet(self, chat_id: int) -> None:
        sheet = get_sheet_data()
        if not sheet:
            body = "No saved sheet data yet."
        else:
            title = sheet.get("title") or "My Name Sheet"
            cols = sheet.get("columns") or []
            rows = [r for r in (sheet.get("rows") or []) if str(r.get("name", "")).strip()]
            lines = [f"📋 *{title}* ({len(rows)} names)"]
            for r in rows[:20]:
                checks = r.get("checks") or {}
                done = sum(1 for c in cols if checks.get(c.get("id")))
                lines.append(f"• {r['name']} — {done}/{len(cols)}")
            body = "\n".join(lines) if rows else f"📋 *{title}* (0 names yet)"

        public_url = get_public_url().rstrip("/")
        if public_url.startswith("https://"):
            buttons = [[
                {"text": "📋 Open Sheet", "web_app": {"url": f"{public_url}/sheet/"}},
                {"text": "🗓️ Open Calendar", "web_app": {"url": public_url}},
            ]]
        else:
            body += "\n\nLocal: `http://127.0.0.1:7860/sheet/`"
            buttons = default_buttons(include_webapp=False)
        await self.send_message(chat_id, body, buttons)

    async def _cmd_calendar(self, chat_id: int) -> None:
        items = list_content_items(chat_id)
        if not items:
            await self.send_message(chat_id, "📅 Your calendar is empty. Want me to plan 2 TikToks?")
            return
        lines = []
        kb: list[list[dict[str, Any]]] = []
        for item in items[:6]:
            badge = {"planned": "🗓️", "filming": "🎬", "posted": "✅", "rescheduled": "⏩"}.get(
                item["status"], "🗓️"
            )
            lines.append(
                f"{badge} *{item['scheduled_date']} {item['scheduled_time']}* — {item['title']}"
            )
            kb.append([{"text": f"📄 {item['scheduled_date']}: {item['title'][:24]}", "callback_data": f"item:view:{item['id']}"}])
        kb.append([
            {"text": "✨ Plan +2 Videos", "callback_data": "plan:generate"},
            {"text": "🔥 Trends", "callback_data": "plan:trends"},
        ])
        await self.send_message(chat_id, "📅 *Content Calendar (TikTok Peak Slots)*\n\n" + "\n".join(lines), kb)

    async def _send_random_question(self, chat_id: int) -> None:
        q = pick_random_question()
        kb = [
            [{"text": label, "callback_data": f"pref:{q['key']}:{idx}"}]
            for idx, (label, _) in enumerate(q["options"])
        ]
        kb.append([
            {"text": "🎲 Another Question", "callback_data": "ask:next"},
            {"text": "✨ Plan 2 Videos", "callback_data": "plan:generate"},
        ])
        await self.send_message(chat_id, f"💡 *Creator Prompt*\n{q['question']}", kb)

    async def _handle_free_text(self, chat_id: int, user: dict[str, Any], text: str) -> None:
        lower = text.lower()
        pending_action = user.get("pending_action") or ""
        pending_item_id = user.get("pending_item_id")

        if pending_action == "write":
            await self._cmd_write(chat_id, user, text)
            return

        if pending_action == "reschedule" and pending_item_id:
            item = get_content_item(int(pending_item_id))
            update_user_fields(chat_id, pending_action="", pending_item_id=None)
            if item:
                updated, reply = planner.reschedule_from_message(
                    item, text, list_content_items(chat_id)
                )
                add_agent_log(chat_id, planner.name, f"Rescheduled #{item['id']} via Telegram: {reply}")
                await self.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
                return

        if any(w in lower for w in ("busy", "reschedule", "move", "push", "tomorrow", "next week")):
            items = [i for i in list_content_items(chat_id) if i["status"] != "posted"]
            if items:
                target = items[0]
                updated, reply = planner.reschedule_from_message(
                    target, text, list_content_items(chat_id)
                )
                add_agent_log(chat_id, planner.name, f"Rescheduled #{target['id']}: {reply}")
                await self.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
                return

        # Treat as creator idea/niche note and offer instant 2-video planning.
        update_user_fields(chat_id, niche=text[:120])
        add_agent_log(chat_id, "Creator Input", f"Updated focus to: {text[:80]}")
        await self.send_message(
            chat_id,
            f"✍️ Got it! Saved your focus: *{text[:100]}*.\nWant the agents to build 2 TikTok scripts around this now?",
            [
                [{"text": "✨ Plan 2 Videos On This", "callback_data": "plan:generate"}],
                [{"text": "📅 View Calendar", "callback_data": "plan:list"}, {"text": "🔥 Trends", "callback_data": "plan:trends"}],
            ],
        )

    async def _handle_callback(self, cb: dict[str, Any]) -> None:
        cb_id = cb["id"]
        data = cb.get("data", "")
        msg = cb.get("message", {})
        chat_id = msg.get("chat", {}).get("id")
        if not chat_id:
            await self.answer_callback(cb_id)
            return
        user = upsert_user(chat_id)
        await self.answer_callback(cb_id, "Working...")

        if data == "meal:yes":
            update_user_fields(chat_id, snooze_until="")
            await self.send_message(chat_id, "💪 Awesome — fueled up! Ready to crush today's content?")
        elif data == "meal:soon":
            await self.send_message(chat_id, "👍 Enjoy your meal! Tap below whenever you want content updates.")
        elif data == "meal:snooze":
            until = (now_local() + timedelta(minutes=30)).isoformat()
            update_user_fields(chat_id, snooze_until=until)
            await self.send_message(chat_id, "⏰ Got it — I'll check back on your meal in 30 minutes.")
        elif data == "plan:generate":
            await self._cmd_plan(chat_id, user)
        elif data == "plan:trends":
            await self._cmd_trends(chat_id, user)
        elif data == "plan:list":
            await self._cmd_calendar(chat_id)
        elif data.startswith("write:"):
            day_arg = data.split(":", 1)[1]
            await self._cmd_write(chat_id, user, day_arg)
        elif data == "ask:next":
            await self._send_random_question(chat_id)
        elif data.startswith("pref:"):
            _, key, idx_str = data.split(":", 2)
            idx = int(idx_str)
            q_match = next((q for q in DISCOVERY_QUESTIONS if q["key"] == key), None)
            if q_match and 0 <= idx < len(q_match["options"]):
                label, value = q_match["options"][idx]
                update_user_fields(chat_id, **{key: value})
                add_agent_log(chat_id, "Creator Input", f"Set {key} -> {value}")
                await self.send_message(
                    chat_id,
                    f"✅ Locked in *{label}*! Future scripts & slots will adapt to this.",
                )
        elif data.startswith("item:"):
            parts = data.split(":")
            action, item_id = parts[1], int(parts[2])
            item = get_content_item(item_id)
            if not item:
                await self.send_message(chat_id, "⚠️ Content item not found.")
                return
            if action == "view":
                await self.send_message(chat_id, format_item_telegram(item), item_buttons(item_id))
            elif action == "done":
                update_content_item(item_id, status="posted")
                await self.send_message(chat_id, f"🎉 Marked *{item['title']}* as POSTED!", item_buttons(item_id))
            elif action == "delete":
                delete_content_item(item_id)
                add_agent_log(chat_id, "Telegram", f"Deleted '{item['title']}'")
                await self.send_message(chat_id, f"🗑️ Deleted *{item['title']}* from your Calendar.")
            elif action == "film":
                update_content_item(item_id, status="filming")
                await self.send_message(chat_id, f"🎬 Nice! *{item['title']}* is now in FILMING.", item_buttons(item_id))
            elif action == "resched_2d":
                updated, reply = planner.reschedule_from_message(
                    item, "move 2 days", list_content_items(chat_id)
                )
                await self.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
            elif action == "resched_wknd":
                updated, reply = planner.reschedule_from_message(
                    item, "move to weekend", list_content_items(chat_id)
                )
                await self.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
            elif action == "resched_ask":
                update_user_fields(chat_id, pending_action="reschedule", pending_item_id=item_id)
                await self.send_message(
                    chat_id,
                    f"💬 Tell me when works for *{item['title']}* (e.g. *'really busy, push to next week'* or *'move 3 days'*):",
                    [[
                        {"text": "⏩ Move 3 Days", "callback_data": f"item:resched_2d:{item_id}"},
                        {"text": "🗓️ Next Weekend", "callback_data": f"item:resched_wknd:{item_id}"},
                    ]],
                )

    async def polling_loop(self, stop_event: asyncio.Event) -> None:
        """Long-poll Telegram updates cleanly until shutdown."""
        if not get_token():
            log.warning("TELEGRAMBOT_TOKEN missing; polling disabled.")
            return
        await self.verify_connection()
        while not stop_event.is_set():
            try:
                res = await self.api_call(
                    "getUpdates",
                    {"offset": self.offset, "timeout": 20, "allowed_updates": ["message", "callback_query"]},
                )
                if res.get("ok"):
                    for upd in res.get("result", []):
                        self.offset = max(self.offset, upd["update_id"] + 1)
                        await self.handle_update(upd)
            except asyncio.CancelledError:
                break
            except httpx.ReadTimeout:
                continue
            except Exception as exc:
                log.warning("Polling error: %r", exc)
                await asyncio.sleep(3)

    async def scheduler_loop(self, stop_event: asyncio.Event) -> None:
        """Run meal reminders (08:00, 12:00, 19:30) and daytime content check-ins."""
        while not stop_event.is_set():
            try:
                now = now_local()
                today_str = now.date().isoformat()
                now_min = now.hour * 60 + now.minute

                for user in list_users():
                    chat_id = user["chat_id"]

                    # 1) Snoozed meal reminder check.
                    snooze_iso = user.get("snooze_until") or ""
                    if snooze_iso:
                        try:
                            if now >= now.fromisoformat(snooze_iso):
                                update_user_fields(chat_id, snooze_until="")
                                await self.send_message(
                                    chat_id,
                                    "⏰ 30-minute reminder: have you grabbed food yet?",
                                    meal_buttons(),
                                )
                        except Exception:
                            update_user_fields(chat_id, snooze_until="")

                    # 2) Scheduled meal check-ins: 08:00, 12:00, 19:30.
                    for slot_key, h, m, prompt in MEAL_SLOTS:
                        target_min = h * 60 + m
                        if 0 <= (now_min - target_min) <= 5 and mark_slot_sent(chat_id, slot_key, today_str):
                            await self.send_message(chat_id, prompt, meal_buttons())

                    # 3) Auto-plan weekly 2-video batch if active queue < 2, notify + ask user.
                    active_items = [i for i in list_content_items(chat_id) if i["status"] != "posted"]
                    if len(active_items) < 2 and mark_slot_sent(chat_id, "auto_plan", today_str):
                        created = await run_agent_pipeline(
                            chat_id,
                            niche=user["niche"],
                            vibe=user["vibe"],
                            duration_pref=user["duration_pref"],
                            count=2 - len(active_items),
                        )
                        await self.send_message(
                            chat_id,
                            f"🧠 *New Content Plan Ready* ({len(created)} video(s) added to your Calendar)\n"
                            "Tap any video below to approve, film, or reschedule — or tell me what to change!",
                        )
                        for item in created:
                            await self.send_message(chat_id, format_item_telegram(item), item_buttons(item["id"]))

                    # 4) Daytime agent updates & discovery question.
                    for slot_key, h, m in CONTENT_SLOTS:
                        target_min = h * 60 + m
                        if 0 <= (now_min - target_min) <= 5 and mark_slot_sent(chat_id, slot_key, today_str):
                            if slot_key == "update_1000":
                                items = [i for i in list_content_items(chat_id) if i["status"] != "posted"]
                                next_line = (
                                    f"Next up: *{items[0]['title']}* on {items[0]['scheduled_date']} ({items[0]['scheduled_time']})."
                                    if items
                                    else "No upcoming videos booked yet!"
                                )
                                await self.send_message(
                                    chat_id,
                                    f"📊 *Morning Content Pulse*\n{next_line}\n\nHow's filming looking today?",
                                )
                            elif slot_key == "question_1500":
                                await self._send_random_question(chat_id)
                            elif slot_key == "recap_2100":
                                items = [i for i in list_content_items(chat_id) if i["status"] != "posted"]
                                await self.send_message(
                                    chat_id,
                                    f"🌙 *Evening Wrap-Up*\nYou have *{len(items)} active TikToks* queued on your Calendar. "
                                    "If tomorrow looks packed, tell me and I'll reschedule!",
                                )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Scheduler error: %s", exc)
            await asyncio.sleep(30)


bot = TelegramBot()
