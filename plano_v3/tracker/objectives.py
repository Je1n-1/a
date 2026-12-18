"""Objectives own a path; optional links read existing study records without copying them."""
import hashlib
import json
import re
from datetime import date
from .domain import DomainError, clean, get, now
from . import topics

KINDS = {'subject': ('subjects', 'subject_id'), 'topic': ('topics', 'topic_id'),
         'project': ('projects', 'project_id'), 'step': ('project_steps', 'step_id')}
STATUSES = ('not_started', 'in_progress', 'completed')


def catalog(conn):
    result = []
    queries = {
        'subject': "SELECT s.id,s.name,s.course_id,s.academic_status state,s.version,s.archived_at,c.name parent,c.archived_at parent_archived FROM subjects s JOIN courses c ON c.id=s.course_id",
        'topic': "SELECT t.id,t.name,t.subject_id,s.course_id,c.name course,t.completed,t.needs_review,t.version,s.name parent,COALESCE(s.archived_at,c.archived_at) archived_at,EXISTS(SELECT 1 FROM study_sessions x WHERE x.topic_id=t.id) has_sessions FROM topics t JOIN subjects s ON s.id=t.subject_id JOIN courses c ON c.id=s.course_id",
        'project': "SELECT id,name,status state,version,archived_at,'' parent FROM projects",
        'step': "SELECT st.id,st.name,st.project_id,st.completed,st.version,p.name parent,p.archived_at,EXISTS(SELECT 1 FROM study_sessions x WHERE x.step_id=st.id) has_sessions FROM project_steps st JOIN projects p ON p.id=st.project_id",
    }
    for kind, query in queries.items():
        for record in conn.execute(query):
            row = dict(record)
            state = row.get('state')
            completed = bool(row.get('completed')) or state in ('completed', 'exempted')
            if kind in ('subject', 'topic'):
                subject_id = row['id'] if kind == 'subject' else row['subject_id']
                url = f"/subjects?course={row['course_id']}&subject={subject_id}"
                if kind == 'topic':
                    url += f"&topic={row['id']}"
            else:
                project_id = row['id'] if kind == 'project' else row['project_id']
                plan = conn.execute(
                    'SELECT id,plan_kind,archived_at FROM objectives WHERE project_ref=?', (project_id,)
                ).fetchone()
                if plan:
                    archived_param = 'archived=1&' if plan['archived_at'] else ''
                    kind_param = 'kind=project&' if plan['plan_kind'] == 'project' else ''
                    url = f"/objectives?{archived_param}{kind_param}objective={plan['id']}&view=detail"
                else:
                    url = '/objectives?kind=project'
            if kind in ('subject', 'topic') and (row.get('archived_at') or row.get('parent_archived')):
                url = url.replace('?', '?archived=1&', 1)
            result.append({'kind': kind, 'id': row['id'], 'name': row['name'], 'parent': row['parent'],
                           'course': row.get('course', ''), 'url': url,
                           'status': 'completed' if completed else 'in_progress' if state == 'in_progress' or row.get('has_sessions') else 'not_started',
                           'needs_review': bool(row.get('needs_review')), 'version': row['version'],
                           'archived': bool(row.get('archived_at') or row.get('parent_archived'))})
    return result


def source_map(conn):
    return {(s['kind'], s['id']): s for s in catalog(conn)}


def linked_projects(conn, objective_id):
    """Return projects linked to an objective, with progress and session totals."""
    get(conn, 'objectives', objective_id)
    rows = conn.execute("""
        SELECT p.id,p.name,p.status,p.archived_at,p.deleted_at,
               plan.id plan_objective_id,plan.plan_kind plan_objective_kind,
               plan.archived_at plan_archived_at,
               COALESCE(t.total,0) step_count,COALESCE(t.done,0) completed_steps,
               COALESCE(x.seconds,0) effective_seconds,COALESCE(x.total,0) session_count,
               op.position
        FROM objective_projects op
        JOIN projects p ON p.id=op.project_id
        LEFT JOIN objectives plan ON plan.project_ref=p.id
        LEFT JOIN (SELECT project_id,COUNT(*) total,SUM(completed) done
                   FROM project_steps GROUP BY project_id) t ON t.project_id=p.id
        LEFT JOIN (SELECT project_id,COUNT(*) total,SUM(effective_seconds) seconds
                   FROM study_sessions GROUP BY project_id) x ON x.project_id=p.id
        WHERE op.objective_id=?
        ORDER BY op.position,p.id
    """, (objective_id,))
    return [dict(row) for row in rows]


def set_linked_projects(conn, ident, project_ids, obj_version):
    """Replace active project links while retaining links to archived/trash projects."""
    obj = get(conn, 'objectives', ident)
    _check_version(obj, {'version': obj_version})
    if obj['archived_at']:
        raise DomainError('Restaure o objetivo antes de alterar projetos vinculados.', 409)
    if not isinstance(project_ids, list):
        raise DomainError('Envie uma lista de IDs de projetos.')
    if any(type(pid) is not int for pid in project_ids):
        raise DomainError('IDs de projetos devem ser inteiros.')
    if len(project_ids) != len(set(project_ids)):
        raise DomainError('Projetos duplicados na lista.')

    previous = [dict(row) for row in conn.execute("""
        SELECT p.id,p.archived_at,p.deleted_at,op.position
        FROM objective_projects op JOIN projects p ON p.id=op.project_id
        WHERE op.objective_id=? ORDER BY op.position,p.id
    """, (ident,))]
    previous_by_id = {row['id']: row for row in previous}
    for pid in project_ids:
        project = conn.execute('SELECT id,archived_at,deleted_at FROM projects WHERE id=?', (pid,)).fetchone()
        if not project:
            raise DomainError(f'Projeto {pid} não encontrado.')
        if (project['archived_at'] or project['deleted_at']) and pid not in previous_by_id:
            raise DomainError(f'Projeto {pid} está arquivado ou excluído e não pode ser vinculado.')

    ordered = list(project_ids)
    ordered.extend(row['id'] for row in previous
                   if (row['archived_at'] or row['deleted_at']) and row['id'] not in project_ids)
    conn.execute('DELETE FROM objective_projects WHERE objective_id=?', (ident,))
    conn.executemany(
        'INSERT INTO objective_projects(objective_id,project_id,position) VALUES (?,?,?)',
        [(ident, pid, pos) for pos, pid in enumerate(ordered)]
    )
    conn.execute('UPDATE objectives SET updated_at=?,version=version+1 WHERE id=?', (now(), ident))
    return detail(conn, ident)


def linked_contents(conn, objective_id):
    """Return linked disciplines/topics as knowledge references for an objective."""
    get(conn, 'objectives', objective_id)
    rows = conn.execute("""
        SELECT ocl.id,ocl.kind,ocl.position,
               s.id subject_id,s.name subject_name,s.academic_status subject_status,s.course_id subject_course_id,
               t.id topic_id,t.name topic_name,t.completed topic_completed,
               ts.id topic_subject_id,ts.course_id topic_course_id,c.name course_name
        FROM objective_content_links ocl
        LEFT JOIN subjects s ON s.id=ocl.subject_id
        LEFT JOIN topics t ON t.id=ocl.topic_id
        LEFT JOIN subjects ts ON ts.id=t.subject_id
        LEFT JOIN courses c ON c.id=COALESCE(s.course_id,ts.course_id)
        WHERE ocl.objective_id=?
        ORDER BY ocl.position,ocl.id
    """, (objective_id,))
    result = []
    for row in rows:
        row = dict(row)
        if row['kind'] == 'subject':
            subject_id = row['subject_id']
            course_id = row['subject_course_id']
            result.append({
                'id': row['id'], 'kind': 'subject', 'subject_id': subject_id,
                'topic_id': None, 'source_id': subject_id,
                'name': row['subject_name'], 'parent': row['course_name'],
                'status': row['subject_status'],
                'url': f"/subjects?course={course_id}&subject={subject_id}",
            })
        else:
            topic_id = row['topic_id']
            subject_id = row['topic_subject_id']
            course_id = row['topic_course_id']
            result.append({
                'id': row['id'], 'kind': 'topic', 'subject_id': subject_id,
                'topic_id': topic_id, 'source_id': topic_id,
                'name': row['topic_name'], 'parent': row['course_name'],
                'status': 'completed' if row['topic_completed'] else 'in_progress',
                'url': f"/subjects?course={course_id}&subject={subject_id}&topic={topic_id}",
            })
    return result


def set_linked_contents(conn, objective_id, items, obj_version):
    """Replace an objective's linked subject/topic knowledge references."""
    obj = get(conn, 'objectives', objective_id)
    _check_version(obj, {'version': obj_version})
    if obj['archived_at']:
        raise DomainError('Restaure o objetivo antes de alterar conteúdos vinculados.', 409)
    if not isinstance(items, list):
        raise DomainError('Envie uma lista de vínculos.')

    validated, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise DomainError('Cada vínculo deve ter tipo e ID.')
        kind, ref_id = item.get('kind'), item.get('id')
        if kind not in ('subject', 'topic') or type(ref_id) is not int:
            raise DomainError('Vínculo inválido.')
        key_tuple = (kind, ref_id)
        if key_tuple in seen:
            raise DomainError('Vínculo duplicado.')
        seen.add(key_tuple)
        table = 'subjects' if kind == 'subject' else 'topics'
        if not conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (ref_id,)).fetchone():
            label = 'Disciplina' if kind == 'subject' else 'Tópico'
            raise DomainError(f'{label} {ref_id} não encontrado.')
        validated.append((kind, ref_id))

    conn.execute('DELETE FROM objective_content_links WHERE objective_id=?', (objective_id,))
    for position, (kind, ref_id) in enumerate(validated):
        column = 'subject_id' if kind == 'subject' else 'topic_id'
        conn.execute(
            f'INSERT INTO objective_content_links(objective_id,kind,{column},position) VALUES (?,?,?,?)',
            (objective_id, kind, ref_id, position)
        )
    conn.execute('UPDATE objectives SET updated_at=?,version=version+1 WHERE id=?', (now(), objective_id))
    return detail(conn, objective_id)


def key(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', value):
        raise DomainError(label + ': use uma chave única com letras, números, hífen ou sublinhado.')
    return value


def validate(conn, document):
    if not isinstance(document, dict) or type(document.get('schema_version')) is not int or document['schema_version'] != 1:
        raise DomainError('Use o formato de objetivos com schema_version 1.')
    obj = document.get('objective')
    if not isinstance(obj, dict):
        raise DomainError('O arquivo deve conter o objeto objective.')
    output = {'schema_version': 1, 'objective': {
        'title': clean(obj.get('title'), 'Objetivo', 200, True),
        'description': clean(obj.get('description'), 'Descrição', 5000), 'stages': []}}
    stages = obj.get('stages')
    if not isinstance(stages, list) or not 1 <= len(stages) <= 30:
        raise DomainError('Inclua de 1 a 30 etapas.')
    sources, stage_keys, tasks, used_sources = source_map(conn), set(), {}, set()
    for raw in stages:
        if not isinstance(raw, dict):
            raise DomainError('Cada etapa deve ser um objeto.')
        stage_key = key(raw.get('key'), 'Etapa')
        if stage_key in stage_keys:
            raise DomainError('As chaves das etapas devem ser diferentes.')
        stage_keys.add(stage_key)
        stage = {'key': stage_key, 'title': clean(raw.get('title'), 'Etapa', 200, True),
                 'description': clean(raw.get('description'), 'Descrição da etapa', 2000), 'tasks': []}
        rows = raw.get('tasks')
        if not isinstance(rows, list) or not rows:
            raise DomainError('Cada etapa precisa ter pelo menos um afazer.')
        for row in rows:
            if not isinstance(row, dict):
                raise DomainError('Cada afazer deve ser um objeto.')
            ident = key(row.get('key'), 'Afazer')
            if ident in tasks:
                raise DomainError('As chaves dos afazeres devem ser diferentes em todo o objetivo.')
            minutes = row.get('planned_minutes')
            if type(minutes) is not int or not 1 <= minutes <= 600000:
                raise DomainError('Horas previstas: use planned_minutes inteiro entre 1 e 600000.')
            source = row.get('source')
            if source is not None:
                if not isinstance(source, dict) or not isinstance(source.get('kind'), str) or source['kind'] not in KINDS or type(source.get('id')) is not int:
                    raise DomainError('Vínculo inválido. Use kind e id do contexto, ou null.')
                ref = (source['kind'], source['id'])
                if ref not in sources:
                    raise DomainError('Um vínculo não existe mais. Corrija a proposta antes de importar.')
                if ref in used_sources:
                    raise DomainError('O mesmo registro não pode aparecer em dois afazeres do objetivo. Vincule conteúdos específicos.')
                used_sources.add(ref)
                source = {'kind': ref[0], 'id': ref[1]}
            requires = row.get('requires', [])
            if not isinstance(requires, list) or len(requires) > 200:
                raise DomainError('Os requisitos devem ser uma lista de chaves.')
            requires = [key(v, 'Requisito') for v in requires]
            if len(requires) != len(set(requires)):
                raise DomainError('Remova requisitos repetidos.')
            task = {'key': ident, 'title': clean(row.get('title'), 'Afazer', 200, True),
                    'description': clean(row.get('description'), 'Descrição do afazer', 5000),
                    'planned_minutes': minutes, 'source': source, 'requires': requires}
            tasks[ident] = task
            stage['tasks'].append(task)
            if len(tasks) > 200:
                raise DomainError('Use no máximo 200 afazeres por objetivo.')
        output['objective']['stages'].append(stage)
    visiting, done = set(), set()

    def visit(ident):
        if ident not in tasks:
            raise DomainError('Há um requisito que não corresponde a nenhum afazer.')
        if ident in visiting:
            raise DomainError('Os requisitos formam um ciclo. Um afazer não pode depender de si, direta ou indiretamente.')
        if ident in done:
            return
        visiting.add(ident)
        for dependency in tasks[ident]['requires']:
            visit(dependency)
        visiting.remove(ident)
        done.add(ident)

    for ident in tasks:
        visit(ident)
    return output


def _signature(document):
    return hashlib.sha256(json.dumps(document, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _check_version(old, values):
    if type(values.get('version')) is not int or values['version'] != old['version']:
        raise DomainError('Este objetivo mudou em outra aba. Atualize antes de salvar.', 409)


def _validate_parent(conn, parent_id, ident=None):
    if parent_id is None:
        return
    if type(parent_id) is not int:
        raise DomainError('Objetivo pai inválido.')
    if ident is not None and parent_id == ident:
        raise DomainError('Um objetivo não pode ser pai de si mesmo.')
    parent = conn.execute(
        'SELECT id,parent_id,archived_at FROM objectives WHERE id=?', (parent_id,)
    ).fetchone()
    if not parent:
        raise DomainError('Objetivo pai não encontrado.', 404)
    if parent['parent_id'] is not None:
        raise DomainError('Subobjetivos não podem ter filhos. Use apenas dois níveis.')
    if parent['archived_at']:
        raise DomainError('Restaure o objetivo pai antes de vincular subobjetivos.')


def _write_path(conn, ident, document, previous=None):
    previous = previous or {}
    ids, dependencies = {}, []
    for pos, stage in enumerate(document['objective']['stages']):
        sid = conn.execute('INSERT INTO objective_stages(objective_id,stage_key,title,description,position) VALUES (?,?,?,?,?)',
                           (ident, stage['key'], stage['title'], stage['description'], pos)).lastrowid
        for index, task in enumerate(stage['tasks']):
            source = task['source']
            refs = dict.fromkeys(['subject_id', 'topic_id', 'project_id', 'step_id'])
            if source:
                refs[KINDS[source['kind']][1]] = source['id']
            old = previous.get(task['key'], {})
            # Preserve manual state only while the same task retains the same source.
            same = all(old.get(column) == value for column, value in refs.items())
            status = old.get('status', 'not_started') if same else 'not_started'
            review = old.get('needs_review', 0) if same else 0
            ids[task['key']] = conn.execute('''INSERT INTO objective_tasks
                (objective_id,stage_id,task_key,title,description,position,planned_minutes,status,needs_review,subject_id,topic_id,project_id,step_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''', (ident, sid, task['key'], task['title'], task['description'], index,
                task['planned_minutes'], status, review, *refs.values())).lastrowid
            dependencies.extend((task['key'], dep) for dep in task['requires'])
    conn.executemany('INSERT INTO objective_dependencies VALUES (?,?)', [(ids[a], ids[b]) for a, b in dependencies])


def create(conn, values):
    document = validate(conn, values.get('document'))
    parent_id = values.get('parent_id')
    _validate_parent(conn, parent_id)
    plan_kind = values.get('plan_kind', 'objective')
    if plan_kind not in ('objective', 'project'):
        raise DomainError("plan_kind deve ser 'objective' ou 'project'.")
    deadline = values.get('deadline')
    if deadline is not None:
        if not isinstance(deadline, str):
            raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.')
        try:
            parsed_deadline = date.fromisoformat(deadline)
        except ValueError as exc:
            raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.') from exc
        if parsed_deadline.isoformat() != deadline:
            raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.')
    token = clean(values.get('operation_key'), 'Identificação da operação', 120, True)
    signature = _signature(document)
    if plan_kind != 'objective' or deadline is not None or parent_id is not None:
        signature = _signature({
            'document': document, 'plan_kind': plan_kind,
            'deadline': deadline, 'parent_id': parent_id,
        })
    old = conn.execute('SELECT * FROM objectives WHERE operation_key=?', (token,)).fetchone()
    if old:
        if old['request_signature'] != signature:
            raise DomainError('Esta operação já foi usada com outro conteúdo.', 409)
        return detail(conn, old['id'])
    stamp = now()
    obj = document['objective']
    ident = conn.execute('''INSERT INTO objectives(
        title,description,parent_id,plan_kind,deadline,created_at,updated_at,operation_key,request_signature
    ) VALUES (?,?,?,?,?,?,?,?,?)''',
        (obj['title'], obj['description'], parent_id, plan_kind, deadline,
         stamp, stamp, token, signature)).lastrowid
    _write_path(conn, ident, document)
    return detail(conn, ident)


def revise(conn, ident, values):
    old = get(conn, 'objectives', ident)
    _check_version(old, values)
    if old['archived_at']:
        raise DomainError('Restaure o objetivo antes de revisar o caminho.', 409)
    document = validate(conn, values.get('document'))
    previous = {r['task_key']: dict(r) for r in conn.execute('SELECT * FROM objective_tasks WHERE objective_id=?', (ident,))}
    conn.execute('DELETE FROM objective_tasks WHERE objective_id=?', (ident,))
    conn.execute('DELETE FROM objective_stages WHERE objective_id=?', (ident,))
    _write_path(conn, ident, document, previous)
    obj = document['objective']
    conn.execute('UPDATE objectives SET title=?,description=?,updated_at=?,version=version+1 WHERE id=?', (obj['title'], obj['description'], now(), ident))
    return detail(conn, ident)


def edit(conn, ident, values):
    old = get(conn, 'objectives', ident)
    _check_version(old, values)
    title = clean(values.get('title', old['title']), 'Objetivo', 200, True)
    description = clean(values.get('description', old['description']), 'Descrição', 5000)
    deadline = old.get('deadline')
    if 'deadline' in values:
        deadline = values['deadline']
        if deadline is not None:
            if not isinstance(deadline, str):
                raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.')
            try:
                parsed_deadline = date.fromisoformat(deadline)
            except ValueError as exc:
                raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.') from exc
            if parsed_deadline.isoformat() != deadline:
                raise DomainError('Prazo deve ser uma data válida no formato AAAA-MM-DD.')
    archived = old['archived_at']
    if 'archived' in values:
        if type(values['archived']) is not bool:
            raise DomainError('Informe arquivar ou restaurar.')
        archived = (archived or now()) if values['archived'] else None
    parent_id = old['parent_id']
    if 'parent_id' in values:
        new_parent = values['parent_id']
        _validate_parent(conn, new_parent, ident)
        if new_parent is not None and conn.execute(
            'SELECT 1 FROM objectives WHERE parent_id=? LIMIT 1', (ident,)
        ).fetchone():
            raise DomainError('Este objetivo tem subobjetivos. Remova-os antes de transformá-lo em subobjetivo.')
        parent_id = new_parent
    conn.execute('UPDATE objectives SET title=?,description=?,parent_id=?,deadline=?,archived_at=?,updated_at=?,version=version+1 WHERE id=?',
                 (title, description, parent_id, deadline, archived, now(), ident))
    return detail(conn, ident)


def edit_task(conn, ident, task_id, values):
    obj, task = get(conn, 'objectives', ident), get(conn, 'objective_tasks', task_id)
    _check_version(obj, values)
    if task['objective_id'] != ident or obj['archived_at']:
        raise DomainError('O afazer não está disponível neste objetivo.', 409)
    linked = any(task[column] is not None for _, column in KINDS.values())
    if 'status' in values:
        if linked:
            raise DomainError('O estado deste afazer vem do registro vinculado. Altere-o na origem.')
        if values['status'] not in STATUSES:
            raise DomainError('Escolha um estado válido.')
        conn.execute('UPDATE objective_tasks SET status=? WHERE id=?', (values['status'], task_id))
    if 'needs_review' in values:
        if type(values['needs_review']) is not bool:
            raise DomainError('Informe se o afazer precisa de revisão.')
        if task['topic_id'] is not None:
            topics.update(conn, task['topic_id'], {'version': values.get('source_version'), 'needs_review': values['needs_review']})
        else:
            conn.execute('UPDATE objective_tasks SET needs_review=? WHERE id=?', (int(values['needs_review']), task_id))
    conn.execute('UPDATE objectives SET updated_at=?,version=version+1 WHERE id=?', (now(), ident))
    return detail(conn, ident)


def batch_update_tasks(conn, ident, updates, obj_version):
    """Update several independent task statuses in one versioned mutation."""
    if not isinstance(updates, list) or not updates:
        raise DomainError('Envie uma lista de atualizações.')
    obj = get(conn, 'objectives', ident)
    _check_version(obj, {'version': obj_version})
    if obj['archived_at']:
        raise DomainError('Restaure o objetivo antes de atualizar afazeres.')
    task_ids = [item.get('task_id') if isinstance(item, dict) else None for item in updates]
    if any(type(task_id) is not int for task_id in task_ids):
        raise DomainError('task_id deve ser um inteiro.')
    if len(task_ids) != len(set(task_ids)):
        raise DomainError('Afazeres duplicados na lista.')
    validated = []
    for item, task_id in zip(updates, task_ids):
        status = item.get('status')
        if not isinstance(status, str) or status not in STATUSES:
            raise DomainError(f'Status inválido para o afazer {task_id}.')
        task = get(conn, 'objective_tasks', task_id)
        if task['objective_id'] != ident:
            raise DomainError(f'O afazer {task_id} não pertence a este objetivo.')
        linked = any(task[column] is not None for _, column in KINDS.values())
        if linked:
            raise DomainError(f"O afazer '{task['title']}' tem vínculo automático. Altere-o na origem.")
        validated.append((status, task_id))
    conn.executemany('UPDATE objective_tasks SET status=? WHERE id=?', validated)
    conn.execute('UPDATE objectives SET updated_at=?,version=version+1 WHERE id=?', (now(), ident))
    return detail(conn, ident)


def batch_update_from_session(conn, objective_id, task_updates):
    """Apply confirmed timer task statuses; source-linked tasks remain automatic."""
    if type(objective_id) is not int or not isinstance(task_updates, list):
        return []
    updates, skipped = {}, []
    for update in task_updates:
        if not isinstance(update, dict):
            continue
        task_id, status = update.get('task_id'), update.get('status')
        if type(task_id) is not int or status not in STATUSES:
            continue
        task = conn.execute(
            'SELECT * FROM objective_tasks WHERE id=? AND objective_id=?', (task_id, objective_id)
        ).fetchone()
        if not task:
            continue
        if any(task[column] is not None for _, column in KINDS.values()):
            skipped.append(task_id)
            continue
        updates[task_id] = status
    if updates:
        conn.executemany('UPDATE objective_tasks SET status=? WHERE id=?',
                         [(status, task_id) for task_id, status in updates.items()])
        conn.execute('UPDATE objectives SET updated_at=?,version=version+1 WHERE id=?',
                     (now(), objective_id))
    return skipped


def detail(conn, ident, sources=None, *, include_children=True):
    obj = get(conn, 'objectives', ident)
    if obj.get('deadline'):
        try:
            parsed_deadline = date.fromisoformat(obj['deadline'])
            obj['days_remaining'] = (parsed_deadline - date.today()).days
        except ValueError:
            obj['days_remaining'] = None
    else:
        obj['days_remaining'] = None
    if obj.get('parent_id'):
        parent_row = conn.execute(
            'SELECT id,title FROM objectives WHERE id=?', (obj['parent_id'],)
        ).fetchone()
        obj['parent_title'] = parent_row['title'] if parent_row else None
    else:
        obj['parent_title'] = None
    sources = sources if sources is not None else source_map(conn)
    stages = [dict(r) for r in conn.execute('SELECT * FROM objective_stages WHERE objective_id=? ORDER BY position,id', (ident,))]
    tasks = [dict(r) for r in conn.execute('SELECT * FROM objective_tasks WHERE objective_id=? ORDER BY stage_id,position,id', (ident,))]
    by_id = {t['id']: t for t in tasks}
    for task in tasks:
        task['requires'] = []
        task['source'] = None
        task['needs_review'] = bool(task['needs_review'])
        for kind, (_, column) in KINDS.items():
            if task[column] is not None:
                source = sources[(kind, task[column])]
                task['source'] = source
                task['status'] = source['status']
                if kind == 'topic':
                    task['needs_review'] = source['needs_review']
                break
    for row in conn.execute('''SELECT d.task_id,d.prerequisite_id FROM objective_dependencies d
            JOIN objective_tasks t ON t.id=d.task_id WHERE t.objective_id=?''', (ident,)):
        by_id[row['task_id']]['requires'].append(by_id[row['prerequisite_id']]['task_key'])
    conditions, args = ['objective_id=?'], [ident]
    for task in tasks:
        if task['source']:
            column = KINDS[task['source']['kind']][1]
            conditions.append(column + '=?')
            args.append(task['source']['id'])
    records = [dict(r) for r in conn.execute('SELECT * FROM study_sessions WHERE (' + ') OR ('.join(conditions) + ') ORDER BY local_date DESC,id DESC', args)]
    # OR selects each session once, even when it has an objective and source links.
    source_records = [s for s in records if s['objective_id'] != ident or
                      (s['objective_stage_key'] is None and s['objective_task_key'] is None)]
    linked_tasks = {}
    linked_stages = {}
    task_seconds = {}
    link_rows = [dict(r) for r in conn.execute('''SELECT l.session_id,l.stage_key,l.task_key,l.allocated_seconds,
            COALESCE(SUM(d.effective_seconds),0) session_seconds
        FROM session_task_links l LEFT JOIN session_days d ON d.session_id=l.session_id
        WHERE l.objective_id=? GROUP BY l.session_id,l.stage_key,l.task_key,l.allocated_seconds''', (ident,))]
    by_session_links = {}
    for row in link_rows:
        linked_tasks.setdefault(row['task_key'], set()).add(row['session_id'])
        linked_stages.setdefault(row['stage_key'], set()).add(row['session_id'])
        by_session_links.setdefault(row['session_id'], []).append(row)
    for session_rows in by_session_links.values():
        total_weight = sum((row['allocated_seconds'] if row['allocated_seconds'] is not None else 1)
                           for row in session_rows)
        session_seconds = session_rows[0]['session_seconds']
        for row in session_rows:
            weight = row['allocated_seconds'] if row['allocated_seconds'] is not None else 1
            task_seconds[row['task_key']] = task_seconds.get(row['task_key'], 0) + session_seconds * weight / total_weight
    for row in conn.execute('SELECT session_id,stage_key,task_key FROM session_task_links WHERE objective_id=?', (ident,)):
        linked_tasks.setdefault(row['task_key'], set()).add(row['session_id'])
        linked_stages.setdefault(row['stage_key'], set()).add(row['session_id'])
    for task in tasks:
        source = task['source']
        direct = [s for s in records if s['objective_id'] == ident and
                  s['objective_task_key'] == task['task_key'] and
                  s['id'] not in linked_tasks.get(task['task_key'], set())]
        direct.extend(s for s in records if s['id'] in linked_tasks.get(task['task_key'], set()))
        matched = [s for s in source_records if source and
                   s[KINDS[source['kind']][1]] == source['id']]
        attributed = {s['id']: s for s in [*direct, *matched]}
        task['effective_seconds'] = task_seconds.get(task['task_key'], 0) + sum(
            s['effective_seconds'] for s in matched if s['id'] not in linked_tasks.get(task['task_key'], set())
        ) + sum(s['effective_seconds'] for s in direct if s['id'] not in linked_tasks.get(task['task_key'], set()))
        if task['status'] == 'not_started' and direct:
            task['status'] = 'in_progress'
        if source and task['status'] == 'not_started' and matched and source['kind'] in ('topic', 'step'):
            task['status'] = 'in_progress'
    by_key = {t['task_key']: t for t in tasks}
    for task in tasks:
        task['pending_requires'] = [k for k in task['requires'] if by_key[k]['status'] != 'completed' or by_key[k]['needs_review']]
        task['pending_titles'] = [by_key[key]['title'] for key in task['pending_requires']]
    for stage in stages:
        stage['tasks'] = [t for t in tasks if t['stage_id'] == stage['id']]
        stage['completed'] = sum(t['status'] == 'completed' for t in stage['tasks'])
        stage['planned_minutes'] = sum(t['planned_minutes'] for t in stage['tasks'])
        direct = [s for s in records if s['objective_id'] == ident and
                  s['objective_stage_key'] == stage['stage_key']]
        direct.extend(s for s in records if s['id'] in linked_stages.get(stage['stage_key'], set()))
        matched = [s for s in source_records if any(
            t['source'] and s[KINDS[t['source']['kind']][1]] == t['source']['id']
            for t in stage['tasks'])]
        attributed = {s['id']: s for s in [*direct, *matched]}
        stage['effective_seconds'] = sum(s['effective_seconds'] for s in attributed.values())
    obj.update(stages=stages, task_count=len(tasks), completed=sum(t['status'] == 'completed' for t in tasks),
               planned_minutes=sum(t['planned_minutes'] for t in tasks), effective_seconds=sum(s['effective_seconds'] for s in records),
               review_count=sum(t['needs_review'] for t in tasks), recent=records[:5])
    obj['progress'] = round(100 * obj['completed'] / len(tasks)) if tasks else 0
    available = [t for t in tasks if not t['pending_requires'] and (t['status'] != 'completed' or t['needs_review'])]
    obj['next_task'] = (next((t for t in available if t['needs_review']), None)
                        or next((t for t in available if t['status'] == 'in_progress'), None)
                        or next(iter(available), None))
    if obj['next_task']:
        next_task = dict(obj['next_task'])
        stage = next((item for item in stages if any(
            task['task_key'] == next_task['task_key'] for task in item['tasks'])), None)
        if stage:
            next_task['stage_key'] = stage['stage_key']
            next_task['stage_title'] = stage['title']
        obj['next_task'] = next_task
    obj['blocked_count'] = sum(t['status'] != 'completed' and bool(t['pending_requires']) for t in tasks)
    obj['projects'] = linked_projects(conn, ident)
    obj['contents'] = linked_contents(conn, ident)
    child_rows = conn.execute(
        'SELECT id FROM objectives WHERE parent_id=? AND archived_at IS NULL', (ident,)
    ).fetchall() if include_children else []
    if child_rows and not obj.get('parent_id'):
        child_details = [detail(conn, row['id'], sources) for row in child_rows]
        total = obj['task_count'] + sum(child['task_count'] for child in child_details)
        done = obj['completed'] + sum(child['completed'] for child in child_details)
        obj['aggregate_progress'] = round(100 * done / total) if total else 0
        obj['aggregate_task_count'] = total
        obj['aggregate_completed'] = done
    else:
        obj['aggregate_progress'] = obj['progress']
        obj['aggregate_task_count'] = obj['task_count']
        obj['aggregate_completed'] = obj['completed']
    return obj


def listing(conn, archived=False, plan_kind=None):
    if plan_kind not in (None, 'objective', 'project'):
        raise DomainError("kind deve ser 'objective' ou 'project'.")
    sources = source_map(conn)
    result = []
    archived_sql = 'archived_at IS ' + ('NOT NULL' if archived else 'NULL')
    kind_sql = ' AND plan_kind=?' if plan_kind is not None else ''
    params = (plan_kind,) if plan_kind is not None else ()
    for row in conn.execute(
        f'SELECT id FROM objectives WHERE {archived_sql} AND parent_id IS NULL{kind_sql} ORDER BY id DESC',
        params,
    ):
        obj = detail(conn, row['id'], sources)
        obj.pop('stages')
        obj.pop('recent')
        children = []
        for child_row in conn.execute(
            f'SELECT id FROM objectives WHERE parent_id=? AND {archived_sql} ORDER BY id',
            (row['id'],)
        ):
            child = detail(conn, child_row['id'], sources)
            child.pop('stages')
            child.pop('recent')
            children.append(child)
        obj['children'] = children
        result.append(obj)
    return result


def document(conn, ident):
    obj = detail(conn, ident)
    return {'schema_version': 1, 'objective': {'title': obj['title'], 'description': obj['description'],
        'stages': [{'key': s['stage_key'], 'title': s['title'], 'description': s['description'],
        'tasks': [{'key': t['task_key'], 'title': t['title'], 'description': t['description'], 'planned_minutes': t['planned_minutes'],
                   'source': {k: t['source'][k] for k in ('kind', 'id')} if t['source'] else None, 'requires': t['requires']} for t in s['tasks']]} for s in obj['stages']]}}
