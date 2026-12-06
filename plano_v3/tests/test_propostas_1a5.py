"""Testes isolados das propostas de uso de afazeres em Hoje."""

from pathlib import Path
import csv
import io
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from tracker import db


class TodayTaskSuggestions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "today-suggestions.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()

    def create_objective(self, title, *, parent_id=None, task_key="primeiro", plan_kind="objective", deadline=None):
        document = {"schema_version": 1, "objective": {
            "title": title, "description": "", "stages": [{
                "key": "fundamentos", "title": "Fundamentos", "tasks": [{
                    "key": task_key, "title": f"Tarefa de {title}",
                    "planned_minutes": 30, "source": None,
                }],
            }],
        }}
        values = {"document": document, "operation_key": f"create-{title}-{task_key}", "plan_kind": plan_kind}
        if deadline is not None:
            values["deadline"] = deadline
        if parent_id is not None:
            values["parent_id"] = parent_id
        response = self.client.post("/api/objectives", json=values)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_today_returns_next_task_with_stage_context(self):
        objective = self.create_objective("Preparação profissional")

        response = self.client.get("/api/today")

        self.assertEqual(response.status_code, 200)
        suggestions = response.json["suggestions"]
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["objective_id"], objective["id"])
        self.assertEqual(suggestions[0]["task_key"], "primeiro")
        self.assertEqual(suggestions[0]["stage_key"], "fundamentos")
        self.assertEqual(suggestions[0]["stage_title"], "Fundamentos")
        self.assertIsNone(suggestions[0]["parent_title"])
        self.assertNotIn("suggestions", self.client.get("/api/today?catalog=0").json)

    def test_today_uses_available_child_when_parent_has_no_next_task(self):
        parent = self.create_objective("Área elétrica", task_key="base")
        parent_task = parent["stages"][0]["tasks"][0]
        updated = self.client.patch(f"/api/objectives/{parent['id']}/tasks", json={
            "version": parent["version"],
            "updates": [{"task_id": parent_task["id"], "status": "completed"}],
        })
        self.assertEqual(updated.status_code, 200, updated.json)
        child = self.create_objective("Preparação profissional", parent_id=parent["id"], task_key="pratica")

        suggestions = self.client.get("/api/today").json["suggestions"]

        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["objective_id"], child["id"])
        self.assertEqual(suggestions[0]["parent_title"], "Área elétrica")
        self.assertEqual(suggestions[0]["task_key"], "pratica")

    def test_today_limits_suggestions_to_five(self):
        for index in range(6):
            self.create_objective(f"Objetivo {index}", task_key=f"tarefa-{index}")

        suggestions = self.client.get("/api/today").json["suggestions"]

        self.assertEqual(len(suggestions), 5)
        self.assertEqual(len({item["objective_id"] for item in suggestions}), 5)

    def test_today_returns_only_unarchived_deadlines_within_seven_days(self):
        today = date.today()
        overdue = self.create_objective("Prazo vencido", plan_kind="project", deadline=(today-timedelta(days=2)).isoformat())
        due_today = self.create_objective("Entrega hoje", plan_kind="project", deadline=today.isoformat())
        due_in_seven = self.create_objective("Entrega em sete dias", plan_kind="project", deadline=(today+timedelta(days=7)).isoformat())
        too_far = self.create_objective("Entrega futura", plan_kind="project", deadline=(today+timedelta(days=8)).isoformat())
        archived = self.create_objective("Projeto arquivado", plan_kind="project", deadline=today.isoformat())
        archived_response = self.client.patch(f"/api/objectives/{archived['id']}", json={
            "version": archived["version"], "archived": True,
        })
        self.assertEqual(archived_response.status_code, 200, archived_response.json)

        response = self.client.get("/api/today")

        self.assertEqual(response.status_code, 200)
        alerts = response.json["deadline_alerts"]
        by_id = {item["id"]: item for item in alerts}
        self.assertEqual(set(by_id), {overdue["id"], due_today["id"], due_in_seven["id"]})
        self.assertEqual(by_id[overdue["id"]]["days_remaining"], -2)
        self.assertEqual(by_id[due_today["id"]]["days_remaining"], 0)
        self.assertEqual(by_id[due_in_seven["id"]]["days_remaining"], 7)
        self.assertNotIn(too_far["id"], by_id)
        self.assertNotIn(archived["id"], by_id)

    def test_analytics_filters_objective_totals_history_and_csv_once(self):
        parent = self.create_objective("Preparação profissional")
        child = self.create_objective("Fundamentos elétricos", parent_id=parent["id"], task_key="child-task")
        other = self.create_objective("Matemática", task_key="math-task")

        def record(token, objective_id, seconds):
            response = self.client.post("/api/sessions/manual", json={
                "mode": "duration", "date": "2026-12-05", "duration_seconds": seconds,
                "operation_key": token, "objective_id": objective_id,
            })
            self.assertEqual(response.status_code, 200, response.json)
            return response.json

        root_session = record("analytics-root", parent["id"], 60)
        child_session = record("analytics-child", child["id"], 120)
        record("analytics-other", other["id"], 30)

        response = self.client.get(f"/api/analytics?start=2026-12-05&end=2026-12-05&objective_id={child['id']}")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["summary"]["period"]["effective_seconds"], 120)
        self.assertEqual(response.json["summary"]["period"]["sessions"], 1)
        self.assertEqual([row["id"] for row in response.json["history"]["rows"]], [child_session["id"]])
        self.assertEqual(response.json["history"]["rows"][0]["objective_title"], "Fundamentos elétricos")

        exported = self.client.get(f"/api/analytics/export.csv?start=2026-12-05&end=2026-12-05&objective_id={parent['id']}")
        self.assertEqual(exported.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff")), delimiter=";"))
        self.assertEqual([int(row["ID"]) for row in rows], [root_session["id"]])


if __name__ == "__main__":
    unittest.main()
