"""FastAPI server for StarManager Telegram Agents + Calendar Mini App."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents import format_item_telegram, planner, researcher, run_agent_pipeline
from db import (
    BASE_DIR,
    add_agent_log,
    get_content_item,
    get_primary_chat_id,
    init_db,
    list_agent_logs,
    list_content_items,
    list_users,
    update_content_item,
)
from telegram_bot import bot, item_buttons

STATIC_DIR = BASE_DIR / "static"


class PlanRequest(BaseModel):
    focus: str = ""
    count: int = Field(default=2, ge=1, le=6)


class StatusRequest(BaseModel):
    status: str = Field(pattern="^(planned|filming|posted|rescheduled)$")


class RescheduleRequest(BaseModel):
    message: str = Field(min_length=1, max_length=300)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    item_id: int | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    # Seed initial 2-video TikTok plan so Calendar Mini App works out of the box.
    if not list_content_items():
        await run_agent_pipeline(chat_id=get_primary_chat_id(), count=2)

    stop_event = asyncio.Event()
    poll_task = asyncio.create_task(bot.polling_loop(stop_event))
    sched_task = asyncio.create_task(bot.scheduler_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        for task in (poll_task, sched_task):
            task.cancel()
        await asyncio.gather(poll_task, sched_task, return_exceptions=True)


app = FastAPI(title="StarManager", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.api_route("/", methods=["GET", "HEAD"])
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "bot": bot.bot_username,
        "telegram_connected": bot.connected,
        "users": len(list_users()),
    }


@app.get("/api/calendar")
async def get_calendar() -> dict[str, Any]:
    chat_id = get_primary_chat_id()
    items = list_content_items(chat_id if chat_id else None)
    logs = list_agent_logs(chat_id if chat_id else None, limit=8)
    users = list_users()
    profile = users[0] if users else {
        "niche": "creator lifestyle & tech hacks",
        "vibe": "fast, authentic, storytelling",
        "duration_pref": "30-45s",
    }
    return {
        "items": items,
        "logs": logs,
        "profile": {
            "niche": profile.get("niche"),
            "vibe": profile.get("vibe"),
            "duration_pref": profile.get("duration_pref"),
        },
        "bot_username": bot.bot_username,
    }


@app.get("/api/trends")
async def get_trends() -> dict[str, Any]:
    users = list_users()
    niche = users[0]["niche"] if users else "creator lifestyle & tech hacks"
    return {"trends": await researcher.fetch_trends(niche=niche, limit=5)}


@app.post("/api/agents/plan")
async def trigger_plan(req: PlanRequest) -> dict[str, Any]:
    chat_id = get_primary_chat_id()
    users = list_users()
    user = users[0] if users else {}
    created = await run_agent_pipeline(
        chat_id=chat_id,
        niche=user.get("niche", "creator lifestyle & tech hacks"),
        vibe=user.get("vibe", "fast, authentic, storytelling"),
        duration_pref=user.get("duration_pref", "30-45s"),
        count=req.count,
        custom_focus=req.focus.strip(),
    )
    users = list_users()
    for u in users:
        uid = u["chat_id"]
        await bot.send_message(
            uid,
            f"📅 *Content Plan Updated* — {len(created)} new TikTok(s) added to your Calendar.\n"
            "Does this lineup look good, or want to tweak/reschedule?",
        )
        for item in created:
            await bot.send_message(uid, format_item_telegram(item), item_buttons(item["id"]))
    return {"created": created}


@app.get("/api/content/{item_id}")
async def get_item(item_id: int) -> dict[str, Any]:
    item = get_content_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Content item not found")
    return item


@app.patch("/api/content/{item_id}/status")
async def set_status(item_id: int, req: StatusRequest) -> dict[str, Any]:
    updated = update_content_item(item_id, status=req.status)
    if not updated:
        raise HTTPException(status_code=404, detail="Content item not found")
    return updated


@app.post("/api/content/{item_id}/reschedule")
async def reschedule_item(item_id: int, req: RescheduleRequest) -> dict[str, Any]:
    item = get_content_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Content item not found")
    chat_id = item.get("chat_id") or get_primary_chat_id()
    updated, reply = planner.reschedule_from_message(
        item, req.message, list_content_items(chat_id if chat_id else None)
    )
    add_agent_log(chat_id, planner.name, f"Calendar reschedule: {reply}")
    if chat_id and bot.connected:
        await bot.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
    return {"item": updated, "reply": reply}


@app.post("/api/chat")
async def miniapp_chat(req: ChatRequest) -> dict[str, Any]:
    """Handle natural-language reschedule or new topic requests from Mini App."""
    chat_id = get_primary_chat_id()
    items = list_content_items(chat_id if chat_id else None)
    text = req.message.lower()

    if req.item_id or any(w in text for w in ("busy", "reschedule", "move", "push", "tomorrow", "week", "weekend")):
        target = get_content_item(req.item_id) if req.item_id else next(
            (i for i in items if i["status"] != "posted"), None
        )
        if not target:
            raise HTTPException(status_code=404, detail="No active content item to reschedule")
        updated, reply = planner.reschedule_from_message(target, req.message, items)
        add_agent_log(chat_id, planner.name, f"AI Chat reschedule: {reply}")
        if chat_id and bot.connected:
            await bot.send_message(chat_id, f"📅 {reply}", item_buttons(updated["id"]))
        return {"action": "rescheduled", "item": updated, "reply": reply}

    # Otherwise generate a new planned video around the user's message.
    users = list_users()
    user = users[0] if users else {}
    created = await run_agent_pipeline(
        chat_id=chat_id,
        niche=user.get("niche", "creator lifestyle & tech hacks"),
        vibe=user.get("vibe", "fast, authentic, storytelling"),
        duration_pref=user.get("duration_pref", "30-45s"),
        count=1,
        custom_focus=req.message.strip(),
    )
    return {
        "action": "planned",
        "item": created[0],
        "reply": f"Added '{created[0]['title']}' on {created[0]['scheduled_date']} at {created[0]['scheduled_time']}.",
    }
