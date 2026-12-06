"""Leitura da tela Hoje em uma única transação, sem alterar o relógio."""

from sqlite3 import Connection

from . import analytics, catalog, timer


def overview(conn: Connection, *, include_catalog: bool = True) -> dict[str, object]:
    result = {
        "timer": timer.active(conn),
        "recent": timer.recent(conn),
        "summary": analytics.quick_summary(conn),
    }
    if include_catalog:
        result["courses"] = catalog.courses(conn)
        result["subjects"] = catalog.subjects(conn)
        result["review_subject_ids"] = [
            row[0] for row in conn.execute("""SELECT DISTINCT t.subject_id
                FROM topics t JOIN subjects s ON s.id=t.subject_id
                JOIN courses c ON c.id=s.course_id
                WHERE t.needs_review=1 AND s.archived_at IS NULL AND c.archived_at IS NULL
                ORDER BY t.subject_id""")
        ]
        result["objectives"] = [dict(row) for row in conn.execute("""SELECT o.id,o.title,o.parent_id,
            (SELECT p.title FROM objectives p WHERE p.id=o.parent_id) parent_title
            FROM objectives o WHERE o.archived_at IS NULL
            ORDER BY COALESCE(o.parent_id,o.id),o.parent_id IS NOT NULL,o.id""")]
        from . import objectives as obj_module
        sources = obj_module.source_map(conn)
        suggestions = []
        roots = conn.execute("""SELECT id FROM objectives
            WHERE archived_at IS NULL AND parent_id IS NULL
            ORDER BY updated_at DESC,id DESC LIMIT 10""")
        for row in roots:
            if len(suggestions) >= 5:
                break
            detail = obj_module.detail(conn, row["id"], sources, include_children=False)
            task = detail.get("next_task")
            if task:
                suggestions.append({
                    "objective_id": detail["id"], "objective_title": detail["title"],
                    "parent_title": None, "task_id": task["id"],
                    "task_key": task["task_key"], "task_title": task["title"],
                    "stage_key": task.get("stage_key", ""),
                    "stage_title": task.get("stage_title", ""),
                    "status": task["status"], "plan_kind": detail.get("plan_kind", "objective"),
                })
            else:
                children = conn.execute("""SELECT id FROM objectives
                    WHERE parent_id=? AND archived_at IS NULL
                    ORDER BY updated_at DESC,id DESC""", (detail["id"],))
                for child in children:
                    child_detail = obj_module.detail(conn, child["id"], sources)
                    task = child_detail.get("next_task")
                    if not task:
                        continue
                    suggestions.append({
                        "objective_id": child_detail["id"],
                        "objective_title": child_detail["title"],
                        "parent_title": detail["title"], "task_id": task["id"],
                        "task_key": task["task_key"], "task_title": task["title"],
                        "stage_key": task.get("stage_key", ""),
                        "stage_title": task.get("stage_title", ""),
                        "status": task["status"],
                        "plan_kind": child_detail.get("plan_kind", "objective"),
                    })
                    break
        result["suggestions"] = suggestions
        result["deadline_alerts"] = [dict(row) for row in conn.execute("""
            SELECT id,title,deadline,plan_kind,
                CAST(julianday(deadline)-julianday(date('now','localtime')) AS INTEGER) days_remaining
            FROM objectives
            WHERE archived_at IS NULL AND deadline IS NOT NULL
              AND julianday(deadline)-julianday(date('now','localtime')) <= 7
            ORDER BY deadline ASC,id ASC LIMIT 5
        """)]
    return result
