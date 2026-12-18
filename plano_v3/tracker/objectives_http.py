from flask import Blueprint, request
from .http import endpoint, body
from . import objectives
from .domain import DomainError

api = Blueprint('objectives', __name__, url_prefix='/api/objectives')


@api.get('')
@endpoint()
def listing(conn):
    return objectives.listing(
        conn, request.args.get('archived') == '1', request.args.get('kind')
    )


@api.get('/context')
@endpoint()
def context(conn):
    return {'sources': objectives.catalog(conn)}


@api.post('/preview')
@endpoint()
def preview(conn):
    return objectives.validate(conn, body().get('document'))


@api.post('')
@endpoint(True)
def create(conn):
    return objectives.create(conn, body())


@api.get('/<int:ident>')
@endpoint()
def detail(conn, ident):
    return objectives.detail(conn, ident)


@api.get('/<int:ident>/projects')
@endpoint()
def linked_projects(conn, ident):
    return {'projects': objectives.linked_projects(conn, ident)}


@api.put('/<int:ident>/projects')
@endpoint(True)
def set_projects(conn, ident):
    data = body()
    return objectives.set_linked_projects(
        conn, ident, data.get('project_ids', []), data.get('version')
    )


@api.get('/<int:ident>/contents')
@endpoint()
def get_contents(conn, ident):
    return {'contents': objectives.linked_contents(conn, ident)}


@api.put('/<int:ident>/contents')
@endpoint(True)
def set_contents(conn, ident):
    data = body()
    return objectives.set_linked_contents(
        conn, ident, data.get('items', []), data.get('version')
    )


@api.get('/<int:ident>/document')
@endpoint()
def document(conn, ident):
    return objectives.document(conn, ident)


@api.patch('/<int:ident>')
@endpoint(True)
def edit(conn, ident):
    return objectives.edit(conn, ident, body())


@api.put('/<int:ident>/path')
@endpoint(True)
def revise(conn, ident):
    return objectives.revise(conn, ident, body())


@api.patch('/<int:ident>/tasks/<int:task_id>')
@endpoint(True)
def task(conn, ident, task_id):
    return objectives.edit_task(conn, ident, task_id, body())


@api.patch('/<int:ident>/tasks')
@endpoint(True)
def batch_tasks(conn, ident):
    data = body()
    return objectives.batch_update_tasks(conn, ident, data.get('updates', []), data.get('version'))


@api.get('/<int:ident>/session-tasks')
@endpoint()
def session_tasks(conn, ident):
    timer_id = request.args.get('timer_id', type=int)
    if not timer_id:
        return {'tasks': []}
    timer = conn.execute('SELECT objective_id,objective_task_key FROM timers WHERE id=?',
                         (timer_id,)).fetchone()
    if not timer or timer['objective_id'] != ident:
        return {'tasks': []}
    rows = conn.execute('''SELECT t.id task_id,ttl.task_key,ttl.task_title title,t.status,t.needs_review,
            t.subject_id,t.topic_id,t.project_id,t.step_id
        FROM timer_task_links ttl JOIN objective_tasks t
          ON t.objective_id=ttl.objective_id AND t.task_key=ttl.task_key
        WHERE ttl.timer_id=? AND ttl.objective_id=? ORDER BY t.position,t.id''',
        (timer_id, ident)).fetchall()
    if not rows and timer['objective_task_key']:
        rows = conn.execute('''SELECT t.id task_id,t.task_key,t.title,t.status,t.needs_review,
                t.subject_id,t.topic_id,t.project_id,t.step_id
            FROM objective_tasks t WHERE t.objective_id=? AND t.task_key=?''',
            (ident, timer['objective_task_key'])).fetchall()
    return {'tasks': [{
        'task_id': row['task_id'], 'task_key': row['task_key'], 'title': row['title'],
        'status': row['status'], 'needs_review': bool(row['needs_review']),
        'linked': any(row[column] is not None for column in
                      ('subject_id', 'topic_id', 'project_id', 'step_id')),
    } for row in rows]}


@api.get('/<int:ident>/stages/<stage_key>/tasks')
@endpoint()
def stage_tasks(conn, ident, stage_key):
    obj = objectives.detail(conn, ident)
    stage = next((item for item in obj.get('stages', []) if item['stage_key'] == stage_key), None)
    if not stage:
        raise DomainError('Etapa não encontrada.', 404)
    return {'tasks': [{
        'task_key': task['task_key'], 'title': task['title'], 'status': task['status'],
        'id': task['id'], 'needs_review': task['needs_review'],
        'pending_requires': task['pending_requires'],
        'pending_titles': task['pending_titles'],
    } for task in stage['tasks']]}
