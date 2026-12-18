"""Session time allocation stays separate from the session's own daily totals."""

from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from tracker import db
from tracker.domain import DomainError
from tracker.time_split import normalize


class TimeSplitFlows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "isolated.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()
        course = self.post("/courses", {"name": "Curso"})
        self.subject = self.post("/subjects", {"course_id": course["id"], "name": "Circuitos"})
        self.topic = self.post("/topics", {"subject_id": self.subject["id"], "name": "Lei de Ohm"})
        document = {
            "schema_version": 1,
            "objective": {
                "title": "Automação",
                "description": "",
                "stages": [{
                    "key": "base", "title": "Fundamentos", "tasks": [
                        {"key": "a", "title": "Afazer A", "planned_minutes": 90, "source": None},
                        {"key": "b", "title": "Afazer B", "planned_minutes": 60, "source": None},
                        {"key": "c", "title": "Afazer C", "planned_minutes": 30, "source": None},
                    ],
                }],
            },
        }
        self.objective = self.post("/objectives", {
            "document": document, "operation_key": "split-objective",
        })
        self.tasks = {task["task_key"]: task for task in self.objective["stages"][0]["tasks"]}

    def post(self, path, data, status=200):
        response = self.client.post("/api" + path, json=data)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def manual(self, operation_key, *, seconds=10800, split=None, with_topic=False):
        payload = {
            "operation_key": operation_key, "mode": "duration", "date": date.today().isoformat(),
            "duration_seconds": seconds, "objective_id": self.objective["id"],
            "objective_stage_key": "base", "objective_task_keys": ["a", "b", "c"],
            "subject_id": self.subject["id"],
        }
        if with_topic:
            payload["topic_id"] = self.topic["id"]
        if split is not None:
            payload["time_split"] = split
        return self.post("/sessions/manual", payload)

    def weights(self):
        with db.read_transaction(self.path) as conn:
            return [row["allocated_seconds"] for row in conn.execute(
                "SELECT allocated_seconds FROM session_task_links WHERE session_id=? ORDER BY task_key",
                (self.session_id,),
            )]

    def test_normalize_exact_seconds_and_largest_remainder(self):
        items = [
            {"kind": "task", "key": "a", "minutes": 90},
            {"kind": "task", "key": "b", "minutes": 60},
            {"kind": "task", "key": "c", "minutes": 30},
        ]
        result = normalize(10800, items)
        self.assertEqual([item["allocated_seconds"] for item in result], [5400, 3600, 1800])
        self.assertEqual(sum(item["allocated_seconds"] for item in result), 10800)
        remainder = normalize(10, [
            {"kind": "task", "key": key, "minutes": 1} for key in ("a", "b", "c")
        ])
        self.assertEqual([item["allocated_seconds"] for item in remainder], [4, 3, 3])

    def test_normalize_rejects_zero_duplicate_and_invalid_minutes(self):
        with self.assertRaises(DomainError):
            normalize(100, [{"kind": "task", "key": "a", "minutes": 0}])
        with self.assertRaises(DomainError):
            normalize(100, [
                {"kind": "task", "key": "a", "minutes": 1},
                {"kind": "task", "key": "a", "minutes": 1},
            ])
        with self.assertRaises(DomainError):
            normalize(100, [{"kind": "task", "key": "a", "minutes": -1}])
        with self.assertRaises(DomainError):
            normalize(100, [{"kind": "task", "key": "a", "minutes": 1441}])

    def test_manual_registration_splits_tasks_without_changing_session_totals(self):
        split = {"mode": "manual", "items": [
            {"kind": "task", "key": "a", "minutes": 90},
            {"kind": "task", "key": "b", "minutes": 60},
            {"kind": "task", "key": "c", "minutes": 30},
        ]}
        saved = self.manual("manual-split", split=split, with_topic=True)
        self.session_id = saved["id"]
        self.assertEqual(saved["effective_seconds"], 10800)
        self.assertEqual(self.weights(), [5400, 3600, 1800])
        with db.read_transaction(self.path) as conn:
            day_total = conn.execute(
                "SELECT SUM(effective_seconds) FROM session_days WHERE session_id=?", (saved["id"],)
            ).fetchone()[0]
            topic_slice = conn.execute(
                "SELECT allocated_seconds FROM session_topic_links WHERE session_id=? AND topic_id=?",
                (saved["id"], self.topic["id"]),
            ).fetchone()
        self.assertEqual(day_total, 10800)
        self.assertIsNone(topic_slice)

    def test_equal_default_keeps_null_and_type_allocations_are_independent(self):
        saved = self.manual("equal-default")
        self.assertEqual(saved["effective_seconds"], 10800)
        with db.read_transaction(self.path) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM session_task_links WHERE session_id=? AND allocated_seconds IS NOT NULL",
                (saved["id"],),
            ).fetchone()[0], 0)

        split = {"mode": "manual", "items": [
            {"kind": "task", "key": key, "minutes": minutes}
            for key, minutes in (("a", 90), ("b", 60), ("c", 30))
        ] + [{"kind": "topic", "key": self.topic["id"], "minutes": 30}]}
        with_topic = self.manual("independent-kinds", split=split, with_topic=True)
        with db.read_transaction(self.path) as conn:
            topic_seconds = conn.execute(
                "SELECT allocated_seconds FROM session_topic_links WHERE session_id=? AND topic_id=?",
                (with_topic["id"], self.topic["id"]),
            ).fetchone()[0]
        self.assertEqual(topic_seconds, 10800)

    def test_adjust_split_endpoint_is_versioned_and_idempotent(self):
        saved = self.manual("update-split")
        split = {"mode": "manual", "items": [
            {"kind": "task", "key": key, "minutes": minutes}
            for key, minutes in (("a", 90), ("b", 60), ("c", 30))
        ]}
        response = self.client.put(f"/api/sessions/{saved['id']}/split", json={
            "version": saved["time_split_version"], "time_split": split,
        })
        self.assertEqual(response.status_code, 200, response.json)
        self.session_id = saved["id"]
        self.assertEqual(self.weights(), [5400, 3600, 1800])
        replay = self.client.put(f"/api/sessions/{saved['id']}/split", json={
            "version": response.json["time_split_version"], "time_split": split,
        })
        self.assertEqual(replay.status_code, 200, replay.json)
        self.assertEqual(replay.json["effective_seconds"], 10800)
        stale = self.client.put(f"/api/sessions/{saved['id']}/split", json={
            "version": saved["time_split_version"], "time_split": {"mode": "equal", "items": split["items"]},
        })
        self.assertEqual(stale.status_code, 409, stale.json)

    def test_split_rejects_items_outside_session_and_invalid_payload(self):
        saved = self.manual("invalid-split")
        wrong = self.client.put(f"/api/sessions/{saved['id']}/split", json={
            "version": saved["time_split_version"], "time_split": {"mode": "manual", "items": [
                {"kind": "task", "key": "other", "minutes": 10},
            ]},
        })
        self.assertEqual(wrong.status_code, 400, wrong.json)
        duplicate = self.client.put(f"/api/sessions/{saved['id']}/split", json={
            "version": saved["time_split_version"], "time_split": {"mode": "manual", "items": [
                {"kind": "task", "key": "a", "minutes": 5},
                {"kind": "task", "key": "a", "minutes": 5},
                {"kind": "task", "key": "b", "minutes": 5},
                {"kind": "task", "key": "c", "minutes": 5},
            ]},
        })
        self.assertEqual(duplicate.status_code, 400, duplicate.json)
        with db.read_transaction(self.path) as conn:
            total = conn.execute(
                "SELECT SUM(allocated_seconds) FROM session_task_links WHERE session_id=?",
                (saved["id"],),
            ).fetchone()[0]
        self.assertIsNone(total)

    def test_timer_finish_accepts_manual_time_split(self):
        with patch("tracker.timer.now", return_value="2026-12-05T12:00:00+00:00"):
            active = self.post("/timer", {
                "title": "Estudo focado", "operation_key": "timer-manual-split",
                "objective_id": self.objective["id"], "objective_stage_key": "base",
                "objective_task_keys": ["a", "b"],
            })
        split = {"mode": "manual", "items": [
            {"kind": "task", "key": "a", "minutes": 90},
            {"kind": "task", "key": "b", "minutes": 30},
        ]}
        with patch("tracker.timer.now", return_value="2026-12-05T12:30:00+00:00"):
            finished = self.post(f"/timer/{active['id']}/finish", {
                "version": active["version"], "time_split": split,
            })
        self.assertEqual(finished["effective_seconds"], 1800)
        with db.read_transaction(self.path) as conn:
            rows = conn.execute(
                "SELECT task_key,allocated_seconds FROM session_task_links WHERE session_id=? ORDER BY task_key",
                (finished["session_id"],),
            ).fetchall()
            total = conn.execute(
                "SELECT SUM(effective_seconds) FROM session_days WHERE session_id=?",
                (finished["session_id"],),
            ).fetchone()[0]
        self.assertEqual([(row["task_key"], row["allocated_seconds"]) for row in rows], [("a", 1350), ("b", 450)])
        self.assertEqual(total, 1800)


if __name__ == "__main__":
    unittest.main()
