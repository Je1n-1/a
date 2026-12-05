from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app import create_app
from tracker import db


class ObjectiveTimeContext(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "isolated.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()
        self.parent = self.create_objective("Meta profissional", "parent")
        self.child = self.create_objective("Fundamentos elétricos", "child", self.parent)

    def create_objective(self, title, key, parent_id=None):
        doc = {"schema_version": 1, "objective": {"title": title, "description": "", "stages": [
            {"key": "etapa", "title": "Etapa", "tasks": [
                {"key": "tarefa", "title": "Tarefa", "planned_minutes": 60, "source": None}
            ]}
        ]}}
        response = self.client.post("/api/objectives", json={"document": doc, "operation_key": key, "parent_id": parent_id})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["id"]

    def post(self, route, values, status=200):
        response = self.client.post("/api" + route, json=values)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def test_timer_keeps_objective_snapshot_and_session_totals(self):
        moment = "2026-12-05T12:00:00+00:00"
        with patch("tracker.timer.now", return_value=moment):
            active = self.post("/timer", {"title": "Estudo focado", "operation_key": "timer-context",
                                           "objective_id": self.child, "objective_stage_key": "etapa",
                                           "objective_task_key": "tarefa"})
        self.assertEqual(active["objective_id"], self.child)
        self.assertEqual(active["objective_title"], "Fundamentos elétricos")
        self.assertEqual((active["objective_stage_title"], active["objective_task_title"]), ("Etapa", "Tarefa"))
        with patch("tracker.timer.now", return_value="2026-12-05T12:02:00+00:00"):
            saved = self.post(f"/timer/{active['id']}/finish", {"version": active["version"], "note": ""})
        session = self.client.get(f"/api/sessions/{saved['session_id']}").json
        self.assertEqual((session["objective_id"], session["objective_title"], session["objective_stage_title"],
                          session["objective_task_title"], session["effective_seconds"]),
                         (self.child, "Fundamentos elétricos", "Etapa", "Tarefa", 120))
        report = self.client.get("/api/analytics?start=2026-12-05&end=2026-12-05").json
        self.assertEqual(report["summary"]["period"]["effective_seconds"], 120)
        row = next(item for item in report["history"]["rows"] if item["id"] == session["id"])
        self.assertEqual(row["objective_title"], "Fundamentos elétricos")
        self.assertEqual((row["objective_stage_title"], row["objective_task_title"]), ("Etapa", "Tarefa"))
        detail = self.client.get(f"/api/objectives/{self.child}").json
        self.assertEqual((detail["effective_seconds"], detail["stages"][0]["effective_seconds"],
                          detail["stages"][0]["tasks"][0]["effective_seconds"], detail["progress"]),
                         (120, 120, 120, 0))

    def test_manual_session_optional_label_and_validation(self):
        payload = {"mode": "duration", "date": date.today().isoformat(), "duration_seconds": 75,
                   "operation_key": "manual-context", "objective_id": self.child}
        saved = self.post("/sessions/manual", payload)
        self.assertEqual((saved["objective_id"], saved["objective_title"], saved["effective_seconds"]),
                         (self.child, "Fundamentos elétricos", 75))
        replay = self.post("/sessions/manual", payload)
        self.assertEqual(replay["id"], saved["id"])
        bad = {**payload, "operation_key": "manual-bool", "objective_id": True}
        self.post("/sessions/manual", bad, 400)
        self.post("/sessions/manual", {**payload, "operation_key": "manual-missing", "objective_id": 999999}, 404)
        overview = self.client.get("/api/today").json
        self.assertEqual([x["id"] for x in overview["objectives"]], [self.parent, self.child])
        self.assertEqual(overview["objectives"][1]["parent_title"], "Meta profissional")

    def test_stage_and_task_must_belong_to_selected_objective_path(self):
        payload = {"title": "Estudo", "operation_key": "bad-stage", "objective_id": self.child,
                   "objective_stage_key": "wrong-stage", "objective_task_key": "tarefa"}
        self.post("/timer", payload, 400)
        payload.update(operation_key="task-without-stage", objective_stage_key=None)
        self.post("/timer", payload, 400)

    def test_archived_objective_cannot_be_assigned(self):
        archived = self.client.patch(f"/api/objectives/{self.child}", json={"version": 1, "archived": True})
        self.assertEqual(archived.status_code, 200, archived.json)
        response = self.client.post("/api/timer", json={"title": "Estudo", "operation_key": "archived-context", "objective_id": self.child})
        self.assertEqual(response.status_code, 400, response.json)


if __name__ == "__main__":
    unittest.main()
