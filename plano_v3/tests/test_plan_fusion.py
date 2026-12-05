from pathlib import Path
import sqlite3
import tempfile
import unittest

from app import create_app
from migrations.migrate_projects_to_objectives import migrate
from tracker import db


class MigrateProjectsToObjectives(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'fusion.db'
        db.initialize(self.path)
        self.client = create_app(self.path).test_client()

    def post(self, route, data, status=200):
        response = self.client.post('/api' + route, json=data)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def test_projects_steps_and_history_are_preserved_and_migration_is_repeatable(self):
        active = self.post('/projects', {'name': 'Painel de comando', 'objective': 'Montar e testar'})
        first = self.post(f'/projects/{active["id"]}/steps', {'name': 'Selecionar componentes'})
        second = self.post(f'/projects/{active["id"]}/steps', {'name': 'Testar o painel'})
        response = self.client.patch(
            f'/api/projects/{active["id"]}/steps/{second["id"]}',
            json={'version': second['version'], 'completed': True},
        )
        self.assertEqual(response.status_code, 200, response.json)

        goal = self.post('/objectives', {'operation_key': 'fusion-goal', 'document': {
            'schema_version': 1,
            'objective': {'title': 'Preparação profissional em elétrica', 'description': 'Plano principal',
                          'stages': [{'key': 'fundamentos', 'title': 'Fundamentos', 'tasks': [
                              {'key': 'base', 'title': 'Estudar fundamentos', 'planned_minutes': 60,
                               'source': None, 'requires': []}]}]},
        }})
        response = self.client.put(
            f'/api/objectives/{goal["id"]}/projects',
            json={'project_ids': [active['id']], 'version': goal['version']},
        )
        self.assertEqual(response.status_code, 200, response.json)

        archived = self.post('/projects', {'name': 'Projeto arquivado'})
        response = self.client.patch(
            f'/api/projects/{archived["id"]}',
            json={'version': archived['version'], 'archived': True},
        )
        self.assertEqual(response.status_code, 200, response.json)
        trashed = self.post('/projects', {'name': 'Projeto na lixeira'})
        response = self.client.post(
            f'/api/projects/{trashed["id"]}/delete', json={'version': trashed['version']}
        )
        self.assertEqual(response.status_code, 200, response.json)

        with sqlite3.connect(self.path) as conn:
            self.addCleanup(conn.close)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute(
                "INSERT INTO study_sessions(title,source,local_date,started_at,ended_at,effective_seconds,break_seconds,rest_seconds,session_kind,project_id,project_name,step_id,step_name,created_at) "
                "VALUES ('Registro de teste','manual','2026-12-04','2026-12-04T10:00:00+00:00','2026-12-04T10:10:00+00:00',600,0,0,'study',?,?,?,?,'2026-12-04T10:10:00+00:00')",
                (active['id'], active['name'], first['id'], first['name']),
            )
            before = {
                table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY 1')]
                for table in ('projects', 'project_steps', 'study_sessions', 'objective_projects')
            }
            created, merged, skipped = migrate(conn)
            self.assertEqual((created, merged, skipped), (1, 1, 0))
            migrated = conn.execute(
                'SELECT * FROM objectives WHERE project_ref=?', (active['id'],)
            ).fetchone()
            self.assertEqual((migrated['id'], migrated['plan_kind'], migrated['title']),
                             (goal['id'], 'objective', 'Preparação profissional em elétrica'))
            self.assertEqual(migrated['description'], 'Plano principal')
            stage = conn.execute(
                'SELECT id FROM objective_stages WHERE objective_id=? AND stage_key=?',
                (migrated['id'], f'project_{active["id"]}_steps'),
            ).fetchone()
            tasks = conn.execute(
                'SELECT * FROM objective_tasks WHERE objective_id=? AND stage_id=? ORDER BY position',
                (migrated['id'], stage['id']),
            ).fetchall()
            self.assertEqual(len(tasks), 2)
            self.assertEqual((tasks[0]['project_id'], tasks[0]['step_id']), (None, first['id']))
            self.assertEqual((tasks[1]['project_id'], tasks[1]['step_id']), (None, second['id']))
            standalone = conn.execute(
                'SELECT * FROM objectives WHERE project_ref=?', (archived['id'],)
            ).fetchone()
            self.assertEqual((standalone['plan_kind'], standalone['title'], standalone['archived_at']),
                             ('project', archived['name'], conn.execute('SELECT archived_at FROM projects WHERE id=?', (archived['id'],)).fetchone()[0]))
            self.assertEqual(conn.execute(
                'SELECT COUNT(*) FROM objective_projects WHERE objective_id=? AND project_id=?',
                (goal['id'], active['id']),
            ).fetchone()[0], 1)
            self.assertEqual([tuple(row) for row in conn.execute('SELECT * FROM projects ORDER BY id')], before['projects'])
            self.assertEqual([tuple(row) for row in conn.execute('SELECT * FROM project_steps ORDER BY id')], before['project_steps'])
            self.assertEqual([tuple(row) for row in conn.execute('SELECT * FROM study_sessions ORDER BY id')], before['study_sessions'])
            self.assertEqual([tuple(row) for row in conn.execute('SELECT * FROM objective_projects ORDER BY 1')], before['objective_projects'])
            self.assertIsNone(conn.execute('SELECT 1 FROM objectives WHERE project_ref=?', (trashed['id'],)).fetchone())
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(migrate(conn), (0, 0, 2))


if __name__ == '__main__':
    unittest.main()
