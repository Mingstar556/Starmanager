"""SQLite persistence and env loading for StarManager bot & calendar."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "data.db")))


def load_env_files() -> None:
    """Load key=value pairs from .env and .env.txt without overwriting env."""
    for name in (".env", ".env.txt"):
        path = BASE_DIR / name
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


load_env_files()


def get_tz() -> tzinfo:
    """Return configured local timezone (defaults to Asia/Bangkok / +07:00)."""
    tz_name = os.getenv("TZ", "Asia/Bangkok")
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        # Windows/minimal containers without tzdata fall back to explicit UTC offset.
        offset_h = int(os.getenv("TZ_OFFSET_HOURS", "7"))
        return timezone(timedelta(hours=offset_h))


def now_local() -> datetime:
    """Return current timezone-aware local datetime."""
    return datetime.now(get_tz())


@contextmanager
def get_conn():
    """Yield an auto-committing SQLite connection with row factory."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create tables if missing."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                chat_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                niche TEXT DEFAULT 'creator lifestyle & tech hacks',
                vibe TEXT DEFAULT 'fast, authentic, storytelling',
                duration_pref TEXT DEFAULT '30-45s',
                pending_action TEXT DEFAULT '',
                pending_item_id INTEGER DEFAULT NULL,
                snooze_until TEXT DEFAULT '',
                last_slots TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS content_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL DEFAULT 0,
                scheduled_date TEXT NOT NULL,
                scheduled_time TEXT NOT NULL,
                title TEXT NOT NULL,
                topic TEXT NOT NULL,
                hook TEXT NOT NULL,
                script TEXT NOT NULL,
                description TEXT NOT NULL,
                todo_steps TEXT NOT NULL,
                algorithm_reason TEXT NOT NULL,
                trend_source TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL DEFAULT 0,
                agent_name TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sheet_data (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sheet_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def upsert_user(chat_id: int, username: str = "") -> dict[str, Any]:
    """Ensure user row exists and return it."""
    ts = now_local().isoformat()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users (chat_id, username, created_at) VALUES (?, ?, ?)",
                (chat_id, username, ts),
            )
            # Attach any seeded default items (chat_id=0) to the first real user.
            conn.execute("UPDATE content_items SET chat_id = ? WHERE chat_id = 0", (chat_id,))
            conn.execute("UPDATE agent_logs SET chat_id = ? WHERE chat_id = 0", (chat_id,))
            row = conn.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
        elif username and row["username"] != username:
            conn.execute("UPDATE users SET username = ? WHERE chat_id = ?", (username, chat_id))
            row = conn.execute("SELECT * FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
    return dict(row)


def list_users() -> list[dict[str, Any]]:
    """Return all registered Telegram users."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
    return [dict(r) for r in rows]


def get_primary_chat_id() -> int:
    """Return first registered Telegram chat_id, or 0 for local-only mode."""
    with get_conn() as conn:
        row = conn.execute("SELECT chat_id FROM users ORDER BY created_at ASC LIMIT 1").fetchone()
    return int(row["chat_id"]) if row else 0


def update_user_fields(chat_id: int, **fields: Any) -> None:
    """Update allowed user columns safely."""
    allowed = {
        "niche",
        "vibe",
        "duration_pref",
        "pending_action",
        "pending_item_id",
        "snooze_until",
        "last_slots",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return
    cols = ", ".join(f"{k} = ?" for k in clean)
    vals = list(clean.values()) + [chat_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE users SET {cols} WHERE chat_id = ?", vals)


def mark_slot_sent(chat_id: int, slot_key: str, date_str: str) -> bool:
    """Atomically check and mark a daily slot (e.g. meal_0800) as sent."""
    with get_conn() as conn:
        row = conn.execute("SELECT last_slots FROM users WHERE chat_id = ?", (chat_id,)).fetchone()
        if row is None:
            return False
        slots = json.loads(row["last_slots"] or "{}")
        if slots.get(slot_key) == date_str:
            return False
        slots[slot_key] = date_str
        conn.execute(
            "UPDATE users SET last_slots = ? WHERE chat_id = ?",
            (json.dumps(slots), chat_id),
        )
    return True


def add_agent_log(chat_id: int, agent_name: str, summary: str) -> None:
    """Record an agent action for visibility in the mini app."""
    ts = now_local().strftime("%Y-%m-%d %H:%M")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO agent_logs (chat_id, agent_name, summary, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, agent_name, summary, ts),
        )


def list_agent_logs(chat_id: int | None = None, limit: int = 12) -> list[dict[str, Any]]:
    """Return recent agent logs."""
    with get_conn() as conn:
        if chat_id:
            rows = conn.execute(
                "SELECT * FROM agent_logs WHERE chat_id IN (?, 0) ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return [dict(r) for r in rows]


def add_content_item(item: dict[str, Any]) -> int:
    """Insert a planned content item and return its id."""
    ts = now_local().isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO content_items (
                chat_id, scheduled_date, scheduled_time, title, topic, hook,
                script, description, todo_steps, algorithm_reason, trend_source,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.get("chat_id", 0),
                item["scheduled_date"],
                item["scheduled_time"],
                item["title"],
                item["topic"],
                item["hook"],
                item["script"],
                item["description"],
                json.dumps(item["todo_steps"]) if isinstance(item["todo_steps"], list) else item["todo_steps"],
                item["algorithm_reason"],
                item["trend_source"],
                item.get("status", "planned"),
                ts,
                ts,
            ),
        )
        return int(cur.lastrowid)


def _deserialize_item(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["todo_steps"] = json.loads(data["todo_steps"])
    except Exception:
        data["todo_steps"] = [s.strip() for s in str(data["todo_steps"]).splitlines() if s.strip()]
    return data


def list_content_items(chat_id: int | None = None) -> list[dict[str, Any]]:
    """Return all content items sorted chronologically."""
    with get_conn() as conn:
        if chat_id:
            rows = conn.execute(
                "SELECT * FROM content_items WHERE chat_id IN (?, 0) ORDER BY scheduled_date ASC, scheduled_time ASC",
                (chat_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM content_items ORDER BY scheduled_date ASC, scheduled_time ASC"
            ).fetchall()
    return [_deserialize_item(r) for r in rows]


def get_content_item(item_id: int) -> dict[str, Any] | None:
    """Return a single content item by id."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM content_items WHERE id = ?", (item_id,)).fetchone()
    return _deserialize_item(row) if row else None


def update_content_item(item_id: int, **fields: Any) -> dict[str, Any] | None:
    """Update fields on a content item and return the updated row."""
    allowed = {
        "scheduled_date",
        "scheduled_time",
        "title",
        "topic",
        "hook",
        "script",
        "description",
        "todo_steps",
        "algorithm_reason",
        "status",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return get_content_item(item_id)
    if "todo_steps" in clean and isinstance(clean["todo_steps"], list):
        clean["todo_steps"] = json.dumps(clean["todo_steps"])
    clean["updated_at"] = now_local().isoformat()
    cols = ", ".join(f"{k} = ?" for k in clean)
    vals = list(clean.values()) + [item_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE content_items SET {cols} WHERE id = ?", vals)
    return get_content_item(item_id)


def delete_content_item(item_id: int) -> bool:
    """Delete a content item by id and return True if a row was removed."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM content_items WHERE id = ?", (item_id,))
        return cur.rowcount > 0


def get_sheet_data() -> dict[str, Any] | None:
    """Return persisted sheet JSON payload, or None if not saved yet."""
    with get_conn() as conn:
        row = conn.execute("SELECT payload FROM sheet_data WHERE id = 1").fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["payload"])
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def save_sheet_data(payload: dict[str, Any]) -> dict[str, Any]:
    """Upsert the single sheet JSON payload into SQLite."""
    ts = now_local().isoformat()
    raw = json.dumps(payload)
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sheet_data (id, payload, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
            (raw, ts),
        )
    return payload


def list_sheet_files() -> list[dict[str, Any]]:
    """List saved sheet files (metadata only), newest first."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, name, updated_at FROM sheet_files ORDER BY updated_at DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_sheet_file(file_id: int) -> dict[str, Any] | None:
    """Return a saved sheet file with parsed payload, or None."""
    with get_conn() as conn:
        row = conn.execute("SELECT id, name, payload, updated_at FROM sheet_files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"])
    except json.JSONDecodeError:
        payload = {}
    return {"id": row["id"], "name": row["name"], "payload": payload, "updated_at": row["updated_at"]}


def save_sheet_file(name: str, payload: dict[str, Any], file_id: int | None = None) -> dict[str, Any]:
    """Insert or update a saved sheet file in SQLite."""
    ts = now_local().isoformat()
    clean_name = name.strip() or "Untitled Sheet"
    raw = json.dumps(payload)
    with get_conn() as conn:
        if file_id is not None:
            cur = conn.execute(
                "UPDATE sheet_files SET name = ?, payload = ?, updated_at = ? WHERE id = ?",
                (clean_name, raw, ts, file_id),
            )
            if cur.rowcount > 0:
                return {"id": file_id, "name": clean_name, "payload": payload, "updated_at": ts}
        cur = conn.execute(
            "INSERT INTO sheet_files (name, payload, updated_at) VALUES (?, ?, ?)",
            (clean_name, raw, ts),
        )
        new_id = int(cur.lastrowid)
    return {"id": new_id, "name": clean_name, "payload": payload, "updated_at": ts}


def delete_sheet_file(file_id: int) -> bool:
    """Delete a saved sheet file by id."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM sheet_files WHERE id = ?", (file_id,))
        return cur.rowcount > 0
