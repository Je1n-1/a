"""Optional objective prerequisites and manual task selection, isolated from user data."""

from pathlib import Path
import tempfile
import unittest

from app import create_app
from tracker import db


class OptionalPrerequisiteFlows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "isolated.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()
        document = {
            "schema_version": 1,
            "objective": {
                "title": "Preparação elétrica",
                "description": "",
                "stages": [{
                    "key": "fundamentos",
                    "title": "Fundamentos",
                    "tasks": [
                        {"key": "base", "title": "Revisar fundamentos", "planned_minutes": 30,
                         "source": None},
                        {"key": "aplicar", "title": "Aplicar os fundamentos", "planned_minutes": 60,
                         "source": None, "requires": ["base"]},
                    ],
                }],
            },
        }
        response = self.client.post("/api/objectives", json={
            "document": document, "operation_key": "optional-prerequisite-objective",
        })
        self.assertEqual(response.status_code, 200, response.json)
        self.objective = response.json
        self.tasks = {task["task_key"]: task for task in self.objective["stages"][0]["tasks"]}

    def test_stage_route_includes_pending_titles_and_timer_accepts_task(self):
        response = self.client.get(
            f"/api/objectives/{self.objective['id']}/stages/fundamentos/tasks"
        )
        self.assertEqual(response.status_code, 200, response.json)
        task = next(item for item in response.json["tasks"] if item["task_key"] == "aplicar")
        self.assertEqual(task["pending_requires"], ["base"])
        self.assertEqual(task["pending_titles"], ["Revisar fundamentos"])

        started = self.client.post("/api/timer", json={
            "title": "Preparação",
            "operation_key": "start-with-pending-prerequisite",
            "objective_id": self.objective["id"],
            "objective_stage_key": "fundamentos",
            "objective_task_keys": ["aplicar"],
        })
        self.assertEqual(started.status_code, 200, started.json)
        with db.read_transaction(self.path) as conn:
            linked = conn.execute(
                "SELECT task_key FROM timer_task_links WHERE timer_id=?",
                (started.json["id"],),
            ).fetchall()
        self.assertEqual([row["task_key"] for row in linked], ["aplicar"])

    def test_edit_and_batch_updates_allow_pending_prerequisites(self):
        edited = self.client.patch(
            f"/api/objectives/{self.objective['id']}/tasks/{self.tasks['aplicar']['id']}",
            json={"version": self.objective["version"], "status": "in_progress"},
        )
        self.assertEqual(edited.status_code, 200, edited.json)
        current = next(
            task for task in edited.json["stages"][0]["tasks"]
            if task["task_key"] == "aplicar"
        )
        self.assertEqual(current["status"], "in_progress")

        batched = self.client.patch(
            f"/api/objectives/{self.objective['id']}/tasks",
            json={
                "version": edited.json["version"],
                "updates": [{"task_id": self.tasks["aplicar"]["id"], "status": "completed"}],
            },
        )
        self.assertEqual(batched.status_code, 200, batched.json)
        current = next(
            task for task in batched.json["stages"][0]["tasks"]
            if task["task_key"] == "aplicar"
        )
        self.assertEqual(current["status"], "completed")

    def test_suggested_next_task_still_respects_prerequisite_order(self):
        detail = self.client.get(f"/api/objectives/{self.objective['id']}")
        self.assertEqual(detail.status_code, 200, detail.json)
        self.assertEqual(detail.json["next_task"]["task_key"], "base")
        self.assertEqual(detail.json["blocked_count"], 1)


if __name__ == "__main__":
    unittest.main()
