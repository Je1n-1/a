from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from migrations.migrate_projects_to_objectives import migrate
from tracker import db, objectives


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

    def patch(self, route, data, status=200):
        response = self.client.patch('/api' + route, json=data)
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def objective_document(self, title):
        return {
            'schema_version': 1,
            'objective': {'title': title, 'description': '', 'stages': [{
                'key': 'start', 'title': 'Início', 'tasks': [{
                    'key': 'first', 'title': 'Primeiro afazer', 'planned_minutes': 60,
                    'source': None, 'requires': [],
                }],
            }]},
        }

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
            sources = {(item['kind'], item['id']): item for item in objectives.catalog(conn)}
            self.assertEqual(sources['step', first['id']]['url'],
                             f'/objectives?objective={goal["id"]}&view=detail')
            self.assertEqual(sources['project', archived['id']]['url'],
                             f'/objectives?archived=1&kind=project&objective={standalone["id"]}&view=detail')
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

    def test_plan_kind_deadline_validation_and_listing_filters(self):
        base = self.post('/objectives', {
            'document': self.objective_document('Objetivo principal'),
            'operation_key': 'kind-default',
        })
        deadline = (date.today() + timedelta(days=12)).isoformat()
        project = self.post('/objectives', {
            'document': self.objective_document('Projeto de instalação'),
            'operation_key': 'kind-project', 'plan_kind': 'project', 'deadline': deadline,
        })
        self.assertEqual((base['plan_kind'], base['deadline'], base['days_remaining']),
                         ('objective', None, None))
        self.assertEqual((project['plan_kind'], project['deadline'], project['days_remaining']),
                         ('project', deadline, 12))
        self.assertEqual([o['id'] for o in self.client.get('/api/objectives?kind=objective').json], [base['id']])
        self.assertEqual([o['id'] for o in self.client.get('/api/objectives?kind=project').json], [project['id']])
        self.assertEqual(len(self.client.get('/api/objectives').json), 2)

        for invalid_kind in ('goal', '', 1):
            self.post('/objectives', {
                'document': self.objective_document('Inválido'),
                'operation_key': f'invalid-kind-{invalid_kind}', 'plan_kind': invalid_kind,
            }, 400)
        for invalid_deadline in ('2026-2-01', '2026-02-30', '', 20261205, []):
            self.post('/objectives', {
                'document': self.objective_document('Prazo inválido'),
                'operation_key': f'invalid-deadline-{str(invalid_deadline)}',
                'plan_kind': 'project', 'deadline': invalid_deadline,
            }, 400)
        self.assertEqual(self.client.get('/api/objectives?kind=invalid').status_code, 400)

        updated = self.patch(f'/objectives/{project["id"]}', {
            'version': project['version'], 'deadline': None,
        })
        self.assertIsNone(updated['deadline'])
        self.assertIsNone(updated['days_remaining'])
        rejected = self.client.patch(f'/api/objectives/{project["id"]}', json={
            'version': updated['version'], 'deadline': '2026-02-30',
        })
        self.assertEqual(rejected.status_code, 400)
        unchanged = self.client.get(f'/api/objectives/{project["id"]}').json
        self.assertIsNone(unchanged['deadline'])

    def test_legacy_projects_page_redirects_and_project_api_stays_available(self):
        project = self.post('/projects', {'name': 'Projeto do relógio'})
        response = self.client.get(f'/projects?project={project["id"]}', follow_redirects=False)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers['Location'], '/objectives')
        self.assertIn(project['id'], [item['id'] for item in self.client.get('/api/projects').json])


if __name__ == '__main__':
    unittest.main()
