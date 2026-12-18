"""Multi-agent system: Researcher, Content Planner, and Content Writer."""

from __future__ import annotations

import json
import os
import random
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from db import (
    add_agent_log,
    add_content_item,
    list_content_items,
    now_local,
    update_content_item,
)

# Optimal TikTok algorithm posting windows (weekday 0=Mon..6=Sun -> HH:MM, rationale).
PEAK_SLOTS: dict[int, tuple[str, str]] = {
    1: ("18:30", "Tuesday evening peak: high commute watch-through + saves."),
    4: ("19:30", "Friday night spike: strong weekend share & FYP momentum."),
    2: ("12:30", "Wednesday lunch break: quick-hit completion rate boost."),
    5: ("18:00", "Saturday early evening: relaxed browsing, ideal for storytelling."),
    6: ("20:00", "Sunday reset window: high bookmark rate for tips & routines."),
    0: ("19:00", "Monday night scroll: fresh weekly motivation engagement."),
    3: ("18:30", "Thursday pre-weekend surge: strong comment velocity."),
}

# Preferred 2-videos-per-week rhythm: Tuesday & Friday (fallback Wed/Sat).
PREFERRED_WEEKDAYS = [1, 4, 2, 5]

FALLBACK_TRENDS: list[dict[str, str]] = [
    {
        "topic": "The 3-Second 'Stop Doing This' Pattern Interrupt",
        "angle": "Call out a common mistake in your niche, then show the 10-second fix.",
        "source": "TikTok Format Pulse",
        "signal": "High retention + debate comments",
    },
    {
        "topic": "Day-in-the-Life Micro-Routine (Under 35s)",
        "angle": "Fast cuts every 1.8s showing real workflow + 1 surprising tool/habit.",
        "source": "Creator Retention Index",
        "signal": "Strong watch-time loop + saves",
    },
    {
        "topic": "Before vs. After Real Transformation",
        "angle": "Start with the final result in frame 1, then rewind to how you built it.",
        "source": "FYP Hook Tracker",
        "signal": "Rewatch trigger + shares",
    },
    {
        "topic": "3 Free Tools / Shortcuts Nobody Uses",
        "angle": "Numbered list with on-screen checklist so viewers bookmark for later.",
        "source": "Save-Rate Benchmark",
        "signal": "Top bookmark/save velocity",
    },
    {
        "topic": "Unpopular Opinion + Honest Proof",
        "angle": "Share one contrarian take backed by your real experience in 30 seconds.",
        "source": "Social Comment Velocity",
        "signal": "Drives replies & stitch engagement",
    },
]

DISCOVERY_QUESTIONS: list[dict[str, Any]] = [
    {
        "key": "niche",
        "question": "Quick creator check-in: what vibe or niche feels most exciting to film next?",
        "options": [
            ("Tech & Productivity", "tech & productivity hacks"),
            ("Lifestyle & Vlog", "daily lifestyle & routines"),
            ("Creator Tips", "content creation & storytelling"),
            ("Fun Trends", "trending reactions & POVs"),
        ],
    },
    {
        "key": "vibe",
        "question": "How do you want to film your next 2 videos when energy is low?",
        "options": [
            ("Talking Head", "direct camera talking-head"),
            ("B-Roll + Voiceover", "aesthetic b-roll with voiceover"),
            ("Screen + Demo", "quick screen demo + facecam"),
            ("POV Skit", "short relatable POV"),
        ],
    },
    {
        "key": "duration_pref",
        "question": "Which video length fits your schedule best this week?",
        "options": [
            ("15-20s Snappy", "15-20s"),
            ("30-45s Sweet Spot", "30-45s"),
            ("60s+ Deep Story", "60s+"),
        ],
    },
]


class ResearcherAgent:
    """Discovers live social trends and maps them to TikTok algorithm signals."""

    name = "Researcher Agent"

    async def fetch_trends(self, niche: str, limit: int = 5) -> list[dict[str, str]]:
        trends: list[dict[str, str]] = []
        async with httpx.AsyncClient(timeout=4.0, follow_redirects=True) as client:
            # 1) Google Trends daily RSS (fast, unauthenticated public feed).
            try:
                resp = await client.get("https://trends.google.com/trending/rss?geo=US")
                if resp.status_code == 200 and "<item>" in resp.text:
                    root = ET.fromstring(resp.text)
                    for item in root.findall(".//item")[:3]:
                        title = (item.findtext("title") or "").strip()
                        if title:
                            trends.append(
                                {
                                    "topic": f"Trend Spin: {title}",
                                    "angle": f"Connect '{title}' to {niche} in under 30s.",
                                    "source": "Google Trends Live",
                                    "signal": "Rising search velocity + early FYP wave",
                                }
                            )
            except Exception:
                pass

            # 2) Reddit popular creator/social pulse (public JSON).
            try:
                resp = await client.get(
                    "https://www.reddit.com/r/marketing/hot.json?limit=4",
                    headers={"User-Agent": "StarManagerBot/1.0"},
                )
                if resp.status_code == 200:
                    posts = resp.json().get("data", {}).get("children", [])
                    for p in posts:
                        title = (p.get("data", {}).get("title") or "").strip()
                        if title and len(title) < 90:
                            trends.append(
                                {
                                    "topic": title,
                                    "angle": f"Turn this hot discussion into a punchy {niche} take.",
                                    "source": "Reddit Social Pulse",
                                    "signal": "High debate & comment potential",
                                }
                            )
                            break
            except Exception:
                pass

        # Pad with proven TikTok format structures so output is always actionable.
        pool = list(FALLBACK_TRENDS)
        random.shuffle(pool)
        for fb in pool:
            if len(trends) >= limit:
                break
            trends.append(fb)
        return trends[:limit]


class ContentWriterAgent:
    """Writes full TikTok scripts, descriptions, hooks, and filming checklists."""

    name = "Content Writer Agent"

    async def write_packet(
        self,
        trend: dict[str, str],
        niche: str,
        vibe: str,
        duration_pref: str,
        slot_reason: str,
    ) -> dict[str, Any]:
        llm_packet = await self._try_llm_write(trend, niche, vibe, duration_pref, slot_reason)
        if llm_packet:
            return llm_packet

        topic = trend["topic"]
        clean_topic = re.sub(r"^Trend Spin:\s*", "", topic)
        tag_slug = re.sub(r"[^a-z0-9]", "", niche.split("&")[0].lower()) or "creator"
        hook = f"Stop scrolling if you care about {clean_topic} — here's the 20-second shortcut."
        title = f"{clean_topic} ({duration_pref} TikTok)"
        script = (
            f"[0-3s HOOK - Text on screen: 'Don't miss this']\n"
            f"\"{hook}\"\n\n"
            f"[3-18s BODY - Style: {vibe}]\n"
            f"Show the real problem in {niche}. Cut every 2 seconds. "
            f"Walk through the core angle: {trend['angle']}\n\n"
            f"[18-30s PAYOFF]\n"
            f"Reveal the clear before/after result so viewers feel an instant win.\n\n"
            f"[30-35s CTA & LOOP]\n"
            f"\"Save this so you don't forget, and comment 'PART 2' if you want my template.\""
        )
        description = (
            f"{clean_topic} — simple breakdown for {niche}. Save for later!\n\n"
            f"#{tag_slug} #tiktoktips #contentcreator #fyp #viralworkflow"
        )
        todo_steps = [
            f"Set framing 9:16 vertical ({vibe}) with clean front window/ring light.",
            "Record 2 takes of the 0-3s hook with high energy and hand movement.",
            f"Film 3 quick B-roll clips ({duration_pref} total runtime) and cut pauses tight.",
            "Add bold auto-captions in top-center safe zone + trending sound at 10-15% volume.",
        ]
        return {
            "title": title[:80],
            "topic": f"{clean_topic} — {trend['angle']}",
            "hook": hook,
            "script": script,
            "description": description,
            "todo_steps": todo_steps,
            "algorithm_reason": f"{slot_reason} | Signal: {trend['signal']}",
            "trend_source": trend["source"],
        }

    async def _try_llm_write(
        self,
        trend: dict[str, str],
        niche: str,
        vibe: str,
        duration_pref: str,
        slot_reason: str,
    ) -> dict[str, Any] | None:
        """Optionally enhance script with Gemini or OpenAI if API key is configured."""
        prompt = (
            "Create a tight TikTok video plan as strict JSON with keys: "
            "title, topic, hook, script, description, todo_steps (array of 4 short strings). "
            f"Trend: {trend['topic']} ({trend['angle']}). "
            f"Creator niche: {niche}. Style: {vibe}. Target length: {duration_pref}."
        )
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        if gemini_key:
            try:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.5-flash:generateContent?key={gemini_key}"
                )
                async with httpx.AsyncClient(timeout=12.0) as client:
                    r = await client.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseMimeType": "application/json"},
                        },
                    )
                if r.status_code == 200:
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    data = json.loads(text)
                    data["algorithm_reason"] = f"{slot_reason} | Signal: {trend['signal']}"
                    data["trend_source"] = f"{trend['source']} + Gemini"
                    return data
            except Exception:
                return None

        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        if openai_key:
            try:
                async with httpx.AsyncClient(timeout=12.0) as client:
                    r = await client.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={"Authorization": f"Bearer {openai_key}"},
                        json={
                            "model": "gpt-4o-mini",
                            "response_format": {"type": "json_object"},
                            "messages": [{"role": "user", "content": prompt}],
                        },
                    )
                if r.status_code == 200:
                    data = json.loads(r.json()["choices"][0]["message"]["content"])
                    data["algorithm_reason"] = f"{slot_reason} | Signal: {trend['signal']}"
                    data["trend_source"] = f"{trend['source']} + OpenAI"
                    return data
            except Exception:
                return None
        return None


class ContentPlannerAgent:
    """Schedules 2 videos/week on TikTok peak windows and handles AI rescheduling."""

    name = "Content Planner Agent"

    def pick_next_slots(
        self, existing_items: list[dict[str, Any]], count: int = 2, start_from: date | None = None
    ) -> list[tuple[str, str, str]]:
        """Pick `count` future open dates matching TikTok algorithm cadence (2/week)."""
        today = start_from or now_local().date()
        taken_dates = {
            item["scheduled_date"]
            for item in existing_items
            if item.get("status") != "posted"
        }
        chosen: list[tuple[str, str, str]] = []
        # Search up to 42 days ahead, keeping at least 2 days spacing between videos.
        candidate = today + timedelta(days=1)
        last_picked: date | None = None
        for _ in range(42):
            ds = candidate.isoformat()
            wd = candidate.weekday()
            if ds not in taken_dates and wd in PREFERRED_WEEKDAYS:
                if last_picked is None or (candidate - last_picked).days >= 2:
                    slot_time, reason = PEAK_SLOTS[wd]
                    chosen.append((ds, slot_time, reason))
                    taken_dates.add(ds)
                    last_picked = candidate
                    if len(chosen) >= count:
                        break
            candidate += timedelta(days=1)

        # Fallback if calendar is very packed.
        while len(chosen) < count:
            ds = candidate.isoformat()
            if ds not in taken_dates:
                slot_time, reason = PEAK_SLOTS[candidate.weekday()]
                chosen.append((ds, slot_time, reason))
                taken_dates.add(ds)
            candidate += timedelta(days=1)
        return chosen

    def reschedule_from_message(
        self, item: dict[str, Any], message: str, existing_items: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], str]:
        """Parse user's busy/reschedule note and move item to best TikTok peak slot."""
        text = message.lower().strip()
        cur_date = date.fromisoformat(item["scheduled_date"])
        today = now_local().date()
        base = max(cur_date, today)

        offset_days: int | None = None
        m = re.search(r"(\d+)\s*day", text)
        if m:
            offset_days = max(1, min(30, int(m.group(1))))
        elif "next week" in text or "really busy" in text or "super busy" in text:
            offset_days = 7
        elif "weekend" in text:
            days_to_sat = (5 - base.weekday()) % 7 or 7
            offset_days = days_to_sat
        elif "tomorrow" in text:
            offset_days = 1
        elif any(d in text for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")):
            day_map = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
            for k, wd in day_map.items():
                if k in text:
                    offset_days = (wd - base.weekday()) % 7 or 7
                    break

        other_items = [x for x in existing_items if x["id"] != item["id"]]
        if offset_days is not None:
            target = base + timedelta(days=offset_days)
            taken = {x["scheduled_date"] for x in other_items}
            while target.isoformat() in taken:
                target += timedelta(days=1)
            new_date = target.isoformat()
            new_time, reason = PEAK_SLOTS[target.weekday()]
        else:
            new_date, new_time, reason = self.pick_next_slots(
                other_items, count=1, start_from=base + timedelta(days=1)
            )[0]

        updated = update_content_item(
            item["id"],
            scheduled_date=new_date,
            scheduled_time=new_time,
            status="rescheduled",
            algorithm_reason=f"Rescheduled for busy day -> {reason}",
        )
        reply = (
            f"Got it — moved '{item['title']}' to {new_date} at {new_time}. "
            f"Algorithm fit: {reason}"
        )
        return updated or item, reply


researcher = ResearcherAgent()
planner = ContentPlannerAgent()
writer = ContentWriterAgent()


async def run_agent_pipeline(
    chat_id: int,
    niche: str = "creator lifestyle & tech hacks",
    vibe: str = "fast, authentic, storytelling",
    duration_pref: str = "30-45s",
    count: int = 2,
    custom_focus: str = "",
) -> list[dict[str, Any]]:
    """Run Researcher -> Content Planner -> Content Writer and persist to Calendar."""
    trends = await researcher.fetch_trends(niche=niche, limit=max(count + 2, 4))
    if custom_focus:
        trends.insert(
            0,
            {
                "topic": custom_focus,
                "angle": f"User requested focus tailored for {niche}.",
                "source": "Your Input",
                "signal": "Authentic creator energy boosts completion rate",
            },
        )
    add_agent_log(
        chat_id,
        researcher.name,
        f"Scanned {len(trends)} social trends for '{niche}'. Top pick: {trends[0]['topic']}",
    )

    existing = list_content_items(chat_id if chat_id else None)
    slots = planner.pick_next_slots(existing, count=count)
    add_agent_log(
        chat_id,
        planner.name,
        f"Planned {len(slots)} TikTok slots: " + ", ".join(f"{d} {t}" for d, t, _ in slots),
    )

    created: list[dict[str, Any]] = []
    for idx, (sched_date, sched_time, slot_reason) in enumerate(slots):
        trend = trends[idx % len(trends)]
        packet = await writer.write_packet(
            trend=trend,
            niche=niche,
            vibe=vibe,
            duration_pref=duration_pref,
            slot_reason=slot_reason,
        )
        packet.update(
            {
                "chat_id": chat_id,
                "scheduled_date": sched_date,
                "scheduled_time": sched_time,
                "status": "planned",
            }
        )
        item_id = add_content_item(packet)
        packet["id"] = item_id
        created.append(packet)

    add_agent_log(
        chat_id,
        writer.name,
        f"Wrote {len(created)} full scripts + checklists and updated the Calendar.",
    )
    return created


def parse_write_input(text: str) -> tuple[str, str, str, str]:
    """Parse '/write <date> <topic>' into (YYYY-MM-DD, HH:MM, algorithm_reason, topic)."""
    raw = text.strip()
    today = now_local().date()
    target_date: date | None = None
    cleaned = raw

    # 1) YYYY-MM-DD
    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", raw)
    if iso_match:
        try:
            target_date = date.fromisoformat(iso_match.group(1))
            cleaned = (raw[: iso_match.start()] + raw[iso_match.end() :]).strip()
        except ValueError:
            target_date = None

    # 2) Month DD or DD Month (e.g., Dec 25, 25 Dec, December 25)
    if target_date is None:
        months = {
            "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
            "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
            "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
        }
        m_pat = "|".join(months.keys())
        m1 = re.search(rf"\b({m_pat})\s+(\d{{1,2}})\b", raw, flags=re.IGNORECASE)
        m2 = re.search(rf"\b(\d{{1,2}})\s+({m_pat})\b", raw, flags=re.IGNORECASE)
        match = m1 or m2
        if match:
            mon_str = (m1.group(1) if m1 else m2.group(2)).lower()
            day_num = int(m1.group(2) if m1 else m2.group(1))
            try:
                cand = date(today.year, months[mon_str], day_num)
                if cand < today:
                    cand = date(today.year + 1, months[mon_str], day_num)
                target_date = cand
                cleaned = (raw[: match.start()] + raw[match.end() :]).strip()
            except ValueError:
                target_date = None

    # 3) MM/DD or DD/MM (e.g., 12/25 or 25/12)
    if target_date is None:
        slash_m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", raw)
        if slash_m:
            a, b = int(slash_m.group(1)), int(slash_m.group(2))
            month, day = (a, b) if a <= 12 else (b, a)
            try:
                cand = date(today.year, month, day)
                if cand < today:
                    cand = date(today.year + 1, month, day)
                target_date = cand
                cleaned = (raw[: slash_m.start()] + raw[slash_m.end() :]).strip()
            except ValueError:
                target_date = None

    # 4) Relative: +N days, in N days, today, tomorrow, weekend, weekday
    if target_date is None:
        lower = raw.lower()
        day_map = {
            "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "wednesday": 2, "wed": 2,
            "thursday": 3, "thu": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
            "sunday": 6, "sun": 6,
        }
        rel_m = re.search(r"(?:\bin\s+|\+)(\d{1,2})\s*days?\b", lower)
        if rel_m:
            target_date = today + timedelta(days=int(rel_m.group(1)))
            cleaned = (raw[: rel_m.start()] + raw[rel_m.end() :]).strip()
        elif re.search(r"\btomorrow\b", lower):
            target_date = today + timedelta(days=1)
            cleaned = re.sub(r"\btomorrow\b", "", raw, flags=re.IGNORECASE).strip()
        elif re.search(r"\btoday\b", lower):
            target_date = today
            cleaned = re.sub(r"\btoday\b", "", raw, flags=re.IGNORECASE).strip()
        elif re.search(r"\bweekend\b", lower):
            target_date = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
            cleaned = re.sub(r"\b(this|next)?\s*weekend\b", "", raw, flags=re.IGNORECASE).strip()
        else:
            for name, wd in day_map.items():
                m = re.search(rf"\b(?:next\s+)?{name}\b", lower)
                if m:
                    target_date = today + timedelta(days=(wd - today.weekday()) % 7 or 7)
                    cleaned = (raw[: m.start()] + raw[m.end() :]).strip()
                    break

    if target_date is None:
        target_date = today + timedelta(days=1)

    topic = re.sub(r"^[,:\-\s]+", "", cleaned).strip()
    sched_time, reason = PEAK_SLOTS[target_date.weekday()]
    return target_date.isoformat(), sched_time, reason, topic


async def create_custom_content(
    chat_id: int,
    raw_input: str,
    niche: str = "creator lifestyle & tech hacks",
    vibe: str = "fast, authentic, storytelling",
    duration_pref: str = "30-45s",
) -> dict[str, Any]:
    """Create a full TikTok script & checklist for a user-chosen date and optional topic."""
    sched_date, sched_time, slot_reason, topic = parse_write_input(raw_input)
    if not topic:
        trends = await researcher.fetch_trends(niche=niche, limit=1)
        trend = trends[0]
    else:
        trend = {
            "topic": topic,
            "angle": f"Custom creator plan for {sched_date} in {niche}.",
            "source": "Your /write Plan",
            "signal": "Creator-chosen topic + peak slot timing",
        }

    packet = await writer.write_packet(
        trend=trend,
        niche=niche,
        vibe=vibe,
        duration_pref=duration_pref,
        slot_reason=slot_reason,
    )
    packet.update(
        {
            "chat_id": chat_id,
            "scheduled_date": sched_date,
            "scheduled_time": sched_time,
            "status": "planned",
        }
    )
    item_id = add_content_item(packet)
    packet["id"] = item_id
    add_agent_log(chat_id, writer.name, f"/write planned '{packet['title']}' for {sched_date} {sched_time}")
    return packet


def pick_random_question() -> dict[str, Any]:
    """Return a useful creator preference question with quick-pick options."""
    return random.choice(DISCOVERY_QUESTIONS)


def format_item_telegram(item: dict[str, Any]) -> str:
    """Format a planned video with full details for Telegram."""
    todos = item.get("todo_steps", [])
    if isinstance(todos, str):
        todos = [todos]
    todo_lines = "\n".join(f"• {step}" for step in todos)
    return (
        f"🎬 *{item['title']}*\n"
        f"📅 {item['scheduled_date']} at {item['scheduled_time']} ({item['status'].upper()})\n\n"
        f"*Topic:* {item['topic']}\n"
        f"*0-3s Hook:* {item['hook']}\n\n"
        f"*Script:*\n{item['script']}\n\n"
        f"*Description:*\n{item['description']}\n\n"
        f"*What You Need To Do:*\n{todo_lines}\n\n"
        f"*TikTok Algorithm Fit:* {item['algorithm_reason']}"
    )
