"""Self-check tests for StarManager agents, Telegram buttons, and FastAPI endpoints."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Isolate DB in a temp file before importing app modules.
TMP_DB = Path(tempfile.gettempdir()) / "starmanager_test.db"
if TMP_DB.exists():
    TMP_DB.unlink()
os.environ["DB_PATH"] = str(TMP_DB)

from fastapi.testclient import TestClient  # noqa: E402

import app as app_mod  # noqa: E402
from agents import parse_write_input  # noqa: E402
from telegram_bot import default_buttons, meal_buttons, MEAL_SLOTS  # noqa: E402


def run_checks() -> None:
    # Verify meal slots match 08:00, 12:00, 19:30 and /write parser.
    times = [(h, m) for _, h, m, _ in MEAL_SLOTS]
    assert times == [(8, 0), (12, 0), (19, 30)], f"Unexpected meal times: {times}"
    d, t, _, topic = parse_write_input("2026-12-25 Holiday desk setup")
    assert d == "2026-12-25" and t == "19:30" and topic == "Holiday desk setup"
    d2, _, _, topic2 = parse_write_input("Dec 25 Holiday vlog")
    assert d2.endswith("-12-25") and topic2 == "Holiday vlog"
    assert len(default_buttons(include_webapp=False)) >= 2
    assert len(meal_buttons()) >= 2

    with TestClient(app_mod.app) as client:
        # 1) Health & initial seeded 2-video TikTok calendar.
        h = client.get("/api/health")
        assert h.status_code == 200 and h.json()["ok"] is True

        cal = client.get("/api/calendar")
        assert cal.status_code == 200
        items = cal.json()["items"]
        assert len(items) == 2, f"Expected 2 seeded weekly videos, got {len(items)}"

        # 2) Index HTML serves Calendar Mini App & Sheet Mini App.
        page = client.get("/")
        assert page.status_code == 200 and "Content Calendar" in page.text
        sheet_page = client.get("/sheet/")
        assert sheet_page.status_code == 200 and "Local Sheet" in sheet_page.text
        assert client.get("/sheet/style.css").status_code == 200
        assert client.get("/sheet/app.js").status_code == 200

        # 2b) Sheet SQL persistence round-trip.
        assert client.get("/api/sheet").json() == {"sheet": None}
        payload = {"title": "Team List", "theme": "dark", "columns": [{"id": "c1", "label": "Done"}], "rows": [{"id": "r1", "name": "Alice", "checks": {"c1": True}}]}
        put_res = client.put("/api/sheet", json=payload)
        assert put_res.status_code == 200 and put_res.json()["sheet"]["title"] == "Team List"
        assert client.get("/api/sheet").json()["sheet"]["rows"][0]["name"] == "Alice"

        # 2c) Saved sheet files CRUD in SQLite.
        assert client.get("/api/sheet/files").json()["files"] == []
        sf = client.post("/api/sheet/files", json={"name": "Roster", "payload": payload})
        assert sf.status_code == 200
        fid = sf.json()["file"]["id"]
        assert len(client.get("/api/sheet/files").json()["files"]) == 1
        assert client.get(f"/api/sheet/files/{fid}").json()["file"]["payload"]["rows"][0]["name"] == "Alice"
        assert client.delete(f"/api/sheet/files/{fid}").status_code == 200
        assert client.get(f"/api/sheet/files/{fid}").status_code == 404

        # 3) Reschedule via natural-language message.
        first_id = items[0]["id"]
        old_date = items[0]["scheduled_date"]
        res = client.post(
            f"/api/content/{first_id}/reschedule",
            json={"message": "Really busy today, push to next week"},
        )
        assert res.status_code == 200
        new_item = res.json()["item"]
        assert new_item["status"] == "rescheduled"
        assert new_item["scheduled_date"] != old_date

        # 4) Global AI chat reschedules or plans cleanly.
        chat_res = client.post("/api/chat", json={"message": "Super busy, move 3 days"})
        assert chat_res.status_code == 200
        assert chat_res.json()["action"] == "rescheduled"

        # 5) Trigger agents to plan 2 more videos.
        plan_res = client.post("/api/agents/plan", json={"count": 2, "focus": "morning workflow"})
        assert plan_res.status_code == 200
        assert len(plan_res.json()["created"]) == 2

        # 6) Create on exact date, edit, and delete.
        cr = client.post("/api/content", json={"scheduled_date": "2026-12-28", "title": "My Custom Video"})
        assert cr.status_code == 200
        cid = cr.json()["item"]["id"]
        assert cr.json()["item"]["scheduled_date"] == "2026-12-28"

        ed = client.patch(f"/api/content/{cid}", json={"title": "Edited Video Title"})
        assert ed.status_code == 200 and ed.json()["item"]["title"] == "Edited Video Title"

        dl = client.delete(f"/api/content/{cid}")
        assert dl.status_code == 200 and dl.json()["deleted"] == cid
        assert client.get(f"/api/content/{cid}").status_code == 404

    if TMP_DB.exists():
        TMP_DB.unlink()
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    run_checks()
