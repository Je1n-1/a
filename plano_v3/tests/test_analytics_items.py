"""Weighted analytics keeps multi-item time inside the original session total."""

from datetime import date
from pathlib import Path
import csv
import io
import tempfile
import unittest

from app import create_app
from tracker import db


class AnalyticsItemFlows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "analytics-items.db"
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()
        self.course = self.post("/courses", {"name":"Curso"})["id"]
        self.subject = self.post("/subjects", {"course_id":self.course,"name":"Circuitos"})["id"]
        self.topic_ids = [self.post("/topics", {"subject_id":self.subject,"name":name})["id"]
                         for name in ("Lei de Ohm", "Potência")]
        self.objective = self.post("/objectives", {"operation_key":"analytics-objective", "document":{
            "schema_version":1,"objective":{"title":"Automação","description":"","stages":[{
                "key":"fundamentos","title":"Fundamentos","tasks":[
                    {"key":"a","title":"Afazer A","planned_minutes":90,"source":None},
                    {"key":"b","title":"Afazer B","planned_minutes":60,"source":None},
                    {"key":"c","title":"Afazer C","planned_minutes":30,"source":None},
                ]}]}}})

    def post(self, path, body):
        response = self.client.post("/api" + path, json=body)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def session(self, key, *, seconds=10800, split=True):
        payload={"operation_key":key,"mode":"duration","date":date.today().isoformat(),
            "duration_seconds":seconds,"subject_id":self.subject,"topic_id":self.topic_ids[0],
            "objective_id":self.objective["id"],"objective_stage_key":"fundamentos",
            "objective_task_keys":["a","b","c"]}
        if split:
            payload["time_split"]={"mode":"manual","items":[
                {"kind":"task","key":"a","minutes":90},
                {"kind":"task","key":"b","minutes":60},
                {"kind":"task","key":"c","minutes":30},
                {"kind":"topic","key":self.topic_ids[0],"minutes":90},
            ]}
        return self.post("/sessions/manual",payload)

    def test_task_filter_returns_only_its_slice_and_one_session(self):
        saved=self.session("split")
        response=self.client.get(f"/api/analytics?start={date.today()}&end={date.today()}&task_key=b")
        self.assertEqual(response.status_code,200,response.json)
        data=response.json
        self.assertEqual(data["summary"]["period"]["effective_seconds"],3600)
        self.assertEqual(data["summary"]["period"]["sessions"],1)
        self.assertEqual(len(data["history"]["rows"]),1)
        self.assertEqual(data["history"]["rows"][0]["id"],saved["id"])
        self.assertEqual(data["history"]["rows"][0]["objective_title"],"Automação")
        self.assertEqual([(i["kind"],i["title"],i["seconds"]) for i in data["history"]["rows"][0]["items"] if i["kind"]=="task"],
                         [("task","Afazer B",3600)])
        objective=self.client.get(f"/api/objectives/{self.objective['id']}").json
        task_seconds={task["task_key"]:task["effective_seconds"] for stage in objective["stages"] for task in stage["tasks"]}
        self.assertEqual(task_seconds,{"a":5400,"b":3600,"c":1800})

    def test_task_distribution_reconciles_total_and_csv_has_snapshots(self):
        self.session("split")
        data=self.client.get(f"/api/analytics?start={date.today()}&end={date.today()}").json
        self.assertEqual(sum(item["effective_seconds"] for item in data["by_task"]),10800)
        csv_response=self.client.get(f"/api/analytics/export.csv?start={date.today()}&end={date.today()}")
        self.assertEqual(csv_response.status_code,200)
        rows=list(csv.DictReader(io.StringIO(csv_response.text.lstrip("\ufeff")),delimiter=";"))
        self.assertEqual(rows[0]["Objetivo"],"Automação")
        self.assertEqual(rows[0]["Etapa do plano"],"Fundamentos")
        self.assertIn("Afazer B (1 h 00 min)",rows[0]["Afazeres"])
        self.assertIn("Lei de Ohm (3 h 00 min)",rows[0]["Tópicos"])

    def test_topic_filter_slices_and_session_topic_links_can_be_multiple(self):
        saved=self.session("topic-split")
        with db.transaction(self.path) as conn:
            conn.execute("INSERT INTO session_topic_links(session_id,topic_id,topic_name,position,allocated_seconds) VALUES (?,?,?,?,?)",
                         (saved["id"],self.topic_ids[1],"Potência",1,3600))
            conn.execute("UPDATE session_topic_links SET allocated_seconds=7200 WHERE session_id=? AND topic_id=?",
                         (saved["id"],self.topic_ids[0]))
        # Rebuild day attribution after the second topic is attached to this test fixture.
        data=self.client.get(f"/api/analytics?start={date.today()}&end={date.today()}&topic_id={self.topic_ids[1]}").json
        self.assertEqual(data["summary"]["period"]["effective_seconds"],3600)
        self.assertEqual(data["history"]["total"],1)
        items=[item for item in data["history"]["rows"][0]["items"] if item["kind"]=="topic"]
        self.assertEqual([(item["title"],item["seconds"]) for item in items],[ ("Potência",3600) ])

    def test_legacy_singular_task_is_still_reported_without_duplicate_time(self):
        saved=self.session("legacy-session")
        with db.transaction(self.path) as conn:
            conn.execute("DELETE FROM session_task_links WHERE session_id=?",(saved["id"],))
        data=self.client.get(f"/api/analytics?start={date.today()}&end={date.today()}&task_key=a").json
        self.assertEqual(data["summary"]["period"]["effective_seconds"],10800)
        self.assertEqual(data["history"]["rows"][0]["items"],[
            {"kind":"task","title":"Afazer A","seconds":10800},
            {"kind":"topic","title":"Lei de Ohm","seconds":10800},
        ])


if __name__ == "__main__":
    unittest.main()
