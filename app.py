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

from agents import PEAK_SLOTS, format_item_telegram, planner, researcher, run_agent_pipeline, writer
from db import (
    BASE_DIR,
    add_agent_log,
    add_content_item,
    delete_content_item,
    delete_sheet_file,
    get_content_item,
    get_primary_chat_id,
    get_sheet_data,
    get_sheet_file,
    init_db,
    list_agent_logs,
    list_content_items,
    list_sheet_files,
    list_users,
    save_sheet_data,
    save_sheet_file,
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


class CreateContentRequest(BaseModel):
    scheduled_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    scheduled_time: str = "18:30"
    title: str = ""
    topic: str = ""
    hook: str = ""
    script: str = ""
    description: str = ""
    todo_steps: list[str] = Field(default_factory=list)


class EditContentRequest(BaseModel):
    scheduled_date: str | None = None
    scheduled_time: str | None = None
    title: str | None = None
    topic: str | None = None
    hook: str | None = None
    script: str | None = None
    description: str | None = None
    todo_steps: list[str] | None = None
    status: str | None = None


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
app.mount("/sheet", StaticFiles(directory=str(STATIC_DIR / "sheet"), html=True), name="sheet")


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


@app.get("/api/sheet")
async def read_sheet() -> dict[str, Any]:
    return {"sheet": get_sheet_data()}


@app.put("/api/sheet")
async def write_sheet(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload.get("columns"), list) or not isinstance(payload.get("rows"), list):
        raise HTTPException(status_code=400, detail="Invalid sheet payload")
    return {"sheet": save_sheet_data(payload)}


@app.get("/api/sheet/files")
async def get_sheet_files() -> dict[str, Any]:
    return {"files": list_sheet_files()}


@app.post("/api/sheet/files")
async def create_or_update_sheet_file(body: dict[str, Any]) -> dict[str, Any]:
    payload = body.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("columns"), list) or not isinstance(payload.get("rows"), list):
        raise HTTPException(status_code=400, detail="Invalid sheet payload")
    name = str(body.get("name") or payload.get("title") or "Untitled Sheet")
    file_id = body.get("id")
    if file_id is not None and not isinstance(file_id, int):
        raise HTTPException(status_code=400, detail="Invalid file id")
    saved = save_sheet_file(name=name, payload=payload, file_id=file_id)
    return {"file": saved}


@app.get("/api/sheet/files/{file_id}")
async def read_sheet_file(file_id: int) -> dict[str, Any]:
    item = get_sheet_file(file_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sheet file not found")
    return {"file": item}


@app.delete("/api/sheet/files/{file_id}")
async def remove_sheet_file(file_id: int) -> dict[str, Any]:
    if not delete_sheet_file(file_id):
        raise HTTPException(status_code=404, detail="Sheet file not found")
    return {"deleted": file_id}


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


@app.post("/api/content")
async def create_content(req: CreateContentRequest) -> dict[str, Any]:
    """Create a user-planned video on an exact date; AI fills any blank script fields."""
    from datetime import date as date_cls

    chat_id = get_primary_chat_id()
    users = list_users()
    user = users[0] if users else {}
    niche = user.get("niche", "creator lifestyle & tech hacks")
    vibe = user.get("vibe", "fast, authentic, storytelling")
    duration_pref = user.get("duration_pref", "30-45s")

    wd = date_cls.fromisoformat(req.scheduled_date).weekday()
    default_time, reason = PEAK_SLOTS[wd]
    sched_time = req.scheduled_time.strip() or default_time

    if req.script.strip() and req.title.strip():
        packet: dict[str, Any] = {
            "title": req.title.strip(),
            "topic": req.topic.strip() or req.title.strip(),
            "hook": req.hook.strip() or "Hook in first 3 seconds",
            "script": req.script.strip(),
            "description": req.description.strip() or f"{req.title.strip()} #tiktok #fyp",
            "todo_steps": req.todo_steps or ["Film 9:16 vertical", "Add captions & publish"],
            "algorithm_reason": f"Manual plan -> {reason}",
            "trend_source": "Manual Calendar Plan",
        }
    else:
        focus = req.topic.strip() or req.title.strip()
        if focus:
            trend = {
                "topic": focus,
                "angle": f"User-planned video for {req.scheduled_date}",
                "source": "Your Calendar Plan",
                "signal": "Creator-chosen topic + peak slot",
            }
        else:
            trend = (await researcher.fetch_trends(niche=niche, limit=1))[0]
        packet = await writer.write_packet(trend, niche, vibe, duration_pref, reason)
        if req.title.strip():
            packet["title"] = req.title.strip()
        if req.topic.strip():
            packet["topic"] = req.topic.strip()
        if req.hook.strip():
            packet["hook"] = req.hook.strip()
        if req.description.strip():
            packet["description"] = req.description.strip()
        if req.todo_steps:
            packet["todo_steps"] = req.todo_steps

    packet.update(
        {
            "chat_id": chat_id,
            "scheduled_date": req.scheduled_date,
            "scheduled_time": sched_time,
            "status": "planned",
        }
    )
    item_id = add_content_item(packet)
    created = get_content_item(item_id)
    add_agent_log(chat_id, "Calendar", f"Planned '{created['title']}' on {req.scheduled_date} {sched_time}")
    for u in users:
        await bot.send_message(u["chat_id"], format_item_telegram(created), item_buttons(created["id"]))
    return {"item": created}


@app.get("/api/content/{item_id}")
async def get_item(item_id: int) -> dict[str, Any]:
    item = get_content_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Content item not found")
    return item


@app.patch("/api/content/{item_id}")
async def edit_item(item_id: int, req: EditContentRequest) -> dict[str, Any]:
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    updated = update_content_item(item_id, **fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Content item not found")
    add_agent_log(updated.get("chat_id", 0), "Calendar", f"Edited '{updated['title']}' ({updated['scheduled_date']})")
    return {"item": updated}


@app.delete("/api/content/{item_id}")
async def remove_item(item_id: int) -> dict[str, Any]:
    item = get_content_item(item_id)
    if not item or not delete_content_item(item_id):
        raise HTTPException(status_code=404, detail="Content item not found")
    add_agent_log(item.get("chat_id", 0), "Calendar", f"Deleted '{item['title']}'")
    return {"deleted": item_id}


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
