"""Multi-task objective context, isolated from the personal database."""

from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from tracker import db


class MultiTaskObjectiveFlows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "isolated.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()
        self.course = self.post("/courses", {"name": "Curso"})["id"]
        self.subject = self.post("/subjects", {"course_id": self.course, "name": "Circuitos"})["id"]
        self.topic = self.post("/topics", {"subject_id": self.subject, "name": "Lei de Ohm"})["id"]
        self.objective = self.create_objective()

    def post(self, route, values, status=200):
        response = self.client.post("/api" + route, json=values)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def create_objective(self):
        document = {"schema_version": 1, "objective": {"title": "Automação", "description": "", "stages": [
            {"key": "base", "title": "Preparação", "tasks": [
                {"key": "planejar", "title": "Planejar", "planned_minutes": 30, "source": None},
                {"key": "desenhar", "title": "Desenhar", "planned_minutes": 60, "source": None},
                {"key": "validar", "title": "Validar", "planned_minutes": 60, "source": None},
                {"key": "lei_ohm", "title": "Revisar Lei de Ohm", "planned_minutes": 30,
                 "source": {"kind": "topic", "id": self.topic}},
            ]}
        ]}}
        response = self.client.post("/api/objectives", json={"document": document, "operation_key": "multi-objective"})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_timer_accepts_task_list_copies_links_and_does_not_duplicate_time(self):
        with patch("tracker.timer.now", return_value="2026-12-05T12:00:00+00:00"):
            active = self.post("/timer", {
                "title": "Estudo avulso", "operation_key": "multi-timer",
                "objective_id": self.objective["id"], "objective_stage_key": "base",
                "objective_task_keys": ["planejar", "desenhar"],
            })
        self.assertEqual(active["objective_task_key"], "planejar")
        self.assertEqual(set(active["objective_task_keys"]), {"planejar", "desenhar"})
        current = self.client.get(f"/api/objectives/{self.objective['id']}").json
        self.assertEqual([task["status"] for task in current["stages"][0]["tasks"][:2]], ["not_started", "not_started"])
        with db.read_transaction(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM timer_task_links").fetchone()[0], 2)
        with patch("tracker.timer.now", return_value="2026-12-05T12:02:00+00:00"):
            finished = self.post(f"/timer/{active['id']}/finish", {"version": active["version"], "note": ""})
        with db.read_transaction(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM session_task_links").fetchone()[0], 2)
        detail = self.client.get(f"/api/objectives/{self.objective['id']}").json
        tasks = {task["task_key"]: task for task in detail["stages"][0]["tasks"]}
        self.assertEqual(detail["effective_seconds"], 120)
        self.assertEqual(detail["stages"][0]["effective_seconds"], 120)
        self.assertEqual(tasks["planejar"]["effective_seconds"], 120)
        self.assertEqual(tasks["desenhar"]["effective_seconds"], 120)
        self.assertEqual(finished["session_id"], detail["recent"][0]["id"])

    def test_finish_updates_selected_independent_tasks_and_skips_automatic_links(self):
        tasks = {task["task_key"]: task for task in self.objective["stages"][0]["tasks"]}
        with patch("tracker.timer.now", return_value="2026-12-05T12:00:00+00:00"):
            active = self.post("/timer", {
                "title": "Estudo avulso", "operation_key": "finish-updates",
                "objective_id": self.objective["id"], "objective_stage_key": "base",
                "objective_task_keys": ["planejar", "desenhar", "lei_ohm"],
            })
        listed = self.client.get(
            f"/api/objectives/{self.objective['id']}/session-tasks?timer_id={active['id']}"
        )
        self.assertEqual(listed.status_code, 200)
        listed_tasks = {task["task_key"]: task for task in listed.json["tasks"]}
        self.assertTrue(listed_tasks["lei_ohm"]["linked"])
        self.assertFalse(listed_tasks["planejar"]["linked"])
        with patch("tracker.timer.now", return_value="2026-12-05T12:02:00+00:00"):
            self.post(f"/timer/{active['id']}/finish", {
                "version": active["version"], "note": "",
                "task_updates": [
                    {"task_id": tasks["planejar"]["id"], "status": "completed"},
                    {"task_id": tasks["desenhar"]["id"], "status": "in_progress"},
                    {"task_id": tasks["lei_ohm"]["id"], "status": "completed"},
                    {"task_id": tasks["validar"]["id"], "status": "completed"},
                ],
            })
        detail = self.client.get(f"/api/objectives/{self.objective['id']}").json
        current = {task["task_key"]: task for task in detail["stages"][0]["tasks"]}
        self.assertEqual(current["planejar"]["status"], "completed")
        self.assertEqual(current["desenhar"]["status"], "in_progress")
        self.assertEqual(current["lei_ohm"]["status"], "in_progress")
        self.assertEqual(current["validar"]["status"], "not_started")
        self.assertEqual(detail["version"], self.objective["version"] + 1)
        self.assertEqual(detail["effective_seconds"], 120)

    def test_manual_session_accepts_and_attributes_multiple_tasks(self):
        saved = self.post("/sessions/manual", {
            "operation_key": "manual-multi", "mode": "duration", "date": date.today().isoformat(),
            "duration_seconds": 900, "objective_id": self.objective["id"],
            "objective_stage_key": "base", "objective_task_keys": ["planejar", "validar"],
        })
        with db.read_transaction(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM session_task_links WHERE session_id=?", (saved["id"],)).fetchone()[0], 2)
        detail = self.client.get(f"/api/objectives/{self.objective['id']}").json
        self.assertEqual(detail["effective_seconds"], 900)
        per_task = {task["task_key"]: task["effective_seconds"] for task in detail["stages"][0]["tasks"]}
        self.assertEqual((per_task["planejar"], per_task["validar"]), (900, 900))

    def test_explicit_batch_updates_are_atomic_and_increment_once(self):
        tasks = {task["task_key"]: task for task in self.objective["stages"][0]["tasks"]}
        changed = self.client.patch(f"/api/objectives/{self.objective['id']}/tasks", json={
            "version": self.objective["version"], "updates": [
                {"task_id": tasks["planejar"]["id"], "status": "completed"},
                {"task_id": tasks["desenhar"]["id"], "status": "in_progress"},
            ]
        })
        self.assertEqual(changed.status_code, 200, changed.json)
        self.assertEqual(changed.json["version"], self.objective["version"] + 1)
        self.assertEqual(changed.json["progress"], 25)
        failed = self.client.patch(f"/api/objectives/{self.objective['id']}/tasks", json={
            "version": changed.json["version"], "updates": [
                {"task_id": tasks["validar"]["id"], "status": "completed"},
                {"task_id": tasks["lei_ohm"]["id"], "status": "completed"},
            ]
        })
        self.assertEqual(failed.status_code, 400, failed.json)
        current = self.client.get(f"/api/objectives/{self.objective['id']}").json
        self.assertEqual(current["version"], changed.json["version"])
        self.assertEqual(next(t for t in current["stages"][0]["tasks"] if t["task_key"] == "validar")["status"], "not_started")

    def test_stage_tasks_route_returns_status_and_prerequisites(self):
        response = self.client.get(f"/api/objectives/{self.objective['id']}/stages/base/tasks")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual({task["task_key"] for task in response.json["tasks"]}, {"planejar", "desenhar", "validar", "lei_ohm"})
        linked = next(task for task in response.json["tasks"] if task["task_key"] == "lei_ohm")
        self.assertEqual(linked["status"], "not_started")
        self.assertTrue(linked["id"])

    def test_rejects_wrong_stage_duplicate_and_missing_objective(self):
        bad = self.client.post("/api/timer", json={
            "title": "Estudo", "operation_key": "wrong-stage", "objective_id": self.objective["id"],
            "objective_stage_key": "missing", "objective_task_keys": ["planejar"],
        })
        self.assertEqual(bad.status_code, 400, bad.json)
        duplicate = self.client.post("/api/timer", json={
            "title": "Estudo", "operation_key": "duplicate", "objective_id": self.objective["id"],
            "objective_stage_key": "base", "objective_task_keys": ["planejar", "planejar"],
        })
        self.assertEqual(duplicate.status_code, 400, duplicate.json)
        missing = self.client.post("/api/timer", json={
            "title": "Estudo", "operation_key": "missing-objective", "objective_task_keys": ["planejar"],
        })
        self.assertEqual(missing.status_code, 400, missing.json)
        with db.read_transaction(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM timers").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
