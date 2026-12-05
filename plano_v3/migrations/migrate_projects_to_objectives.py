"""Copy legacy projects and their steps into objectives without deleting sources.

Run once after creating and verifying a database backup:
    python migrations/migrate_projects_to_objectives.py <absolute-database-path>

The operation is atomic and safe to repeat. Legacy projects, steps, timers, and
study sessions remain in their original tables for history and foreign keys.
"""
import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import secrets
import sqlite3
import sys


def _columns(conn, table):
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def migrate(conn):
    """Migrate active projects; absorb singly linked projects into their objective.

    Returns (created_as_project, merged_into_objective, skipped) counts.
    """
    required = {'plan_kind', 'deadline', 'project_ref'}
    if not required.issubset(_columns(conn, 'objectives')):
        raise RuntimeError('Aplique a migration 0015 antes de migrar os projetos.')
    project_columns = _columns(conn, 'projects')
    if not {'id', 'name', 'objective', 'archived_at', 'created_at', 'deleted_at'}.issubset(project_columns):
        raise RuntimeError('A tabela projects não tem o schema V3 esperado.')
    if not {'id', 'project_id', 'name', 'completed'}.issubset(_columns(conn, 'project_steps')):
        raise RuntimeError('A tabela project_steps não tem o schema V3 esperado.')

    started_here = not conn.in_transaction
    if started_here:
        conn.execute('BEGIN IMMEDIATE')
    created = merged = skipped = 0
    try:
        projects = conn.execute(
            'SELECT * FROM projects WHERE deleted_at IS NULL ORDER BY id'
        ).fetchall()
        for project in projects:
            existing = conn.execute(
                'SELECT id FROM objectives WHERE project_ref=?', (project['id'],)
            ).fetchone()
            if existing:
                skipped += 1
                continue

            links = conn.execute('''
                SELECT o.id,o.project_ref,o.archived_at,o.plan_kind
                FROM objective_projects op
                JOIN objectives o ON o.id=op.objective_id
                WHERE op.project_id=? AND o.archived_at IS NULL
                ORDER BY o.id
            ''', (project['id'],)).fetchall()
            merge_target = links[0] if len(links) == 1 and not links[0]['project_ref'] \
                and links[0]['plan_kind'] == 'objective' else None

            if merge_target:
                objective_id = merge_target['id']
                conn.execute(
                    'UPDATE objectives SET project_ref=?,updated_at=?,version=version+1 WHERE id=?',
                    (project['id'], datetime.now(timezone.utc).replace(microsecond=0).isoformat(), objective_id),
                )
                merged += 1
            else:
                stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
                operation_key = 'migrated-project-' + secrets.token_hex(16)
                signature = hashlib.sha256(
                    f"project:{project['id']}:{project['name']}:{project['created_at']}".encode('utf-8')
                ).hexdigest()
                objective_id = conn.execute('''
                    INSERT INTO objectives(
                        title,description,plan_kind,deadline,project_ref,archived_at,
                        created_at,updated_at,operation_key,request_signature
                    ) VALUES (?,?, 'project', NULL, ?, ?, ?, ?, ?, ?)
                ''', (
                    project['name'], project['objective'] or '', project['id'],
                    project['archived_at'], project['created_at'], stamp,
                    operation_key, signature,
                )).lastrowid
                created += 1

            steps = conn.execute(
                'SELECT * FROM project_steps WHERE project_id=? ORDER BY id',
                (project['id'],),
            ).fetchall()
            if steps:
                stage_key = f"project_{project['id']}_steps"
                stage_title = 'Etapas do projeto' if merge_target else 'Etapas'
                stage_id = conn.execute('''
                    INSERT INTO objective_stages(objective_id,stage_key,title,description,position)
                    SELECT ?,?,?, '', COALESCE(MAX(position),-1)+1
                    FROM objective_stages WHERE objective_id=?
                ''', (objective_id, stage_key, stage_title, objective_id)).lastrowid
                for position, step in enumerate(steps):
                    conn.execute('''
                        INSERT INTO objective_tasks(
                            objective_id,stage_id,task_key,title,description,position,
                            planned_minutes,status,step_id
                        ) VALUES (?,?,?,?,?,?,60,?,?)
                    ''', (
                        objective_id, stage_id, f"project_{project['id']}_step_{step['id']}", step['name'],
                        '', position,
                        'completed' if step['completed'] else 'not_started',
                        step['id'],
                    ))

        violations = conn.execute('PRAGMA foreign_key_check').fetchall()
        if violations:
            raise RuntimeError('A migração gerou vínculos inválidos; nenhuma alteração foi confirmada.')
        if started_here:
            conn.commit()
    except Exception:
        if started_here:
            conn.rollback()
        raise
    return created, merged, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', help='Caminho absoluto do banco V3')
    args = parser.parse_args(argv)
    database = Path(args.database).expanduser().resolve()
    if not database.is_absolute() or not database.is_file():
        parser.error('Informe o caminho absoluto de um banco existente.')

    conn = sqlite3.connect(database)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        created, merged, skipped = migrate(conn)
        print(
            f'Migração concluída: {created} projeto(s) adicionado(s) ao Plano, '
            f'{merged} incorporado(s) ao objetivo associado, {skipped} já existente(s).'
        )
    except Exception as exc:
        print(f'Migração cancelada: {exc}', file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
