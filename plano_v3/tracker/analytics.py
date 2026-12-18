"""Indicadores, gráficos, histórico e CSV sobre a mesma projeção diária."""

import csv
import io
from datetime import date, datetime, timedelta
from . import timer
from .domain import DomainError, LOCAL_ZONE, now
from .sessions import split_interval


def number(value, label, default=None, maximum=2147483647):
    if value in (None, ""):
        return default
    try:
        result = int(value)
        if isinstance(value, bool) or str(result) != str(value) or not 1 <= result <= maximum:
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise DomainError(f"{label}: informe um inteiro válido.")


def filters(values):
    today = datetime.fromisoformat(now()).astimezone(LOCAL_ZONE).date()
    try:
        start = date.fromisoformat(values.get("start") or (today - timedelta(days=29)).isoformat())
        end = date.fromisoformat(values.get("end") or today.isoformat())
    except (ValueError, TypeError):
        raise DomainError("Informe datas válidas para o período.")
    if end < start or (end - start).days > 3660:
        raise DomainError("Escolha um período em ordem cronológica, com no máximo 3.661 dias.")
    activity = values.get('activity') or 'all'
    if activity not in ('all', 'study', 'project'):
        raise DomainError('Escolha tudo, disciplinas ou projetos.')
    objective_stage_key = (values.get("objective_stage_key") or "").strip() or None
    task_key = (values.get("task_key") or "").strip() or None
    if objective_stage_key and len(objective_stage_key) > 120:
        raise DomainError("Etapa do plano inválida.")
    if task_key and len(task_key) > 120:
        raise DomainError("Afazer inválido.")
    return {
        "activity": activity,
        "project_id": number(values.get('project_id'), 'Projeto'),
        "step_id": number(values.get('step_id'), 'Etapa'),
        "objective_id": number(values.get('objective_id'), 'Objetivo'),
        "objective_stage_key": objective_stage_key,
        "task_key": task_key,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "course_id": number(values.get("course_id"), "Curso"),
        "subject_id": "free"
        if values.get("subject_id") == "free"
        else number(values.get("subject_id"), "Disciplina"),
        "topic_id": "none"
        if values.get("topic_id") == "none"
        else number(values.get("topic_id"), "Tópico"),
        "page": number(values.get("page"), "Página", 1),
        "page_size": number(values.get("page_size"), "Tamanho da página", 20, 100),
        "today": today.isoformat(),
        "timezone": "America/Sao_Paulo",
    }


def selection(f, *, labels=False):
    where = ["d.local_date BETWEEN ? AND ?"]
    args = [f["start"], f["end"]]
    if f["course_id"]:
        where.append("COALESCE(s.course_id,x.project_course_id)=?")
        args.append(f["course_id"])
    if f["subject_id"] == "free":
        where.append("x.subject_id IS NULL AND x.project_id IS NULL")
    elif f["subject_id"]:
        where.append("x.subject_id=?")
        args.append(f["subject_id"])
    if f.get("topic_id") == "none":
        where.append("x.topic_id IS NULL AND NOT EXISTS (SELECT 1 FROM session_topic_links stl WHERE stl.session_id=x.id)")
    elif f.get("topic_id"):
        where.append("(x.topic_id=? OR EXISTS (SELECT 1 FROM session_topic_links stl WHERE stl.session_id=x.id AND stl.topic_id=?))")
        args.extend([f["topic_id"], f["topic_id"]])
    if f.get('activity') == 'project':
        where.append('x.project_id IS NOT NULL')
    elif f.get('activity') == 'study':
        where.append('x.project_id IS NULL')
    for field in ('project_id', 'step_id'):
        if f.get(field):
            where.append('x.' + field + '=?')
            args.append(f[field])
    if f.get('objective_id'):
        where.append('x.objective_id=?')
        args.append(f['objective_id'])
    if f.get("objective_stage_key"):
        where.append("(x.objective_stage_key=? OR EXISTS (SELECT 1 FROM session_task_links sl WHERE sl.session_id=x.id AND sl.stage_key=?))")
        args.extend([f["objective_stage_key"], f["objective_stage_key"]])
    if f.get("task_key"):
        where.append("(x.objective_task_key=? OR EXISTS (SELECT 1 FROM session_task_links sl WHERE sl.session_id=x.id AND sl.task_key=?))")
        args.extend([f["task_key"], f["task_key"]])
    joins = "FROM session_days d JOIN study_sessions x ON x.id=d.session_id"
    if labels or f["course_id"]:
        joins += " LEFT JOIN subjects s ON s.id=x.subject_id"
    if labels:
        joins += " LEFT JOIN courses c ON c.id=COALESCE(s.course_id,x.project_course_id)"
    return joins + " WHERE " + " AND ".join(where), args


def totals(conn, f):
    records = _selected_days(conn, f)
    return _totals_from_days(records)


def _item_links(conn, session_ids):
    """Load snapshot links in one query; legacy singular columns remain a fallback."""
    if not session_ids:
        return {}
    linked = {}
    # Stay below SQLite's bound-parameter limit while keeping the work batched.
    for offset in range(0, len(session_ids), 400):
        batch = session_ids[offset:offset + 400]
        marks = ",".join("?" for _ in batch)
        rows = conn.execute(f"""SELECT session_id,'task' kind,task_key ref,task_title title,
                allocated_seconds weight,stage_key FROM session_task_links WHERE session_id IN ({marks})
            UNION ALL
            SELECT session_id,'topic',CAST(topic_id AS TEXT),topic_name,allocated_seconds,NULL
                FROM session_topic_links WHERE session_id IN ({marks})""", [*batch, *batch]).fetchall()
        for row in rows:
            linked.setdefault(row["session_id"], {"task": [], "topic": []})[row["kind"]].append(dict(row))
        legacy = conn.execute(f"""SELECT id,objective_task_key,objective_task_title,objective_stage_key,
                topic_id,topic_name FROM study_sessions WHERE id IN ({marks})""", batch).fetchall()
        for row in legacy:
            bucket = linked.setdefault(row["id"], {"task": [], "topic": []})
            if row["objective_task_key"] and all(item["ref"] != row["objective_task_key"] for item in bucket["task"]):
                bucket["task"].append({"kind":"task","ref":row["objective_task_key"],
                    "title":row["objective_task_title"] or row["objective_task_key"],
                    "weight":None,"stage_key":row["objective_stage_key"]})
            if row["topic_id"] is not None and all(item["ref"] != str(row["topic_id"]) for item in bucket["topic"]):
                bucket["topic"].append({"kind":"topic","ref":str(row["topic_id"]),
                    "title":row["topic_name"] or "Tópico", "weight":None,"stage_key":None})
    for bucket in linked.values():
        for kind in ("task", "topic"):
            items = bucket[kind]
            if items and all(item.get("weight") is None for item in items):
                for item in items:
                    item["weight"] = 1
            elif items:
                for item in items:
                    item["weight"] = 1 if item.get("weight") is None else item["weight"]
    return linked


def _selected_days(conn, f, *, clause=None, args=None):
    clause, args = (clause, args) if clause is not None else selection(f, labels=True)
    join_sql, where_sql = clause.split(" WHERE ", 1)
    clause = join_sql + " LEFT JOIN projects p ON p.id=x.project_id LEFT JOIN project_steps ps ON ps.id=x.step_id WHERE " + where_sql
    rows = [dict(row) for row in conn.execute("""SELECT d.local_date date,d.effective_seconds,d.break_seconds,d.rest_seconds,
        x.id session_id,x.project_id,x.project_name,x.step_id,x.step_name,x.project_course_id,x.subject_id,
        x.topic_id,x.topic_name,x.title,x.objective_id,x.objective_title,x.objective_stage_key,
        x.objective_stage_title,x.objective_task_key,x.objective_task_title,
        s.name subject_name,c.id course_id,c.name course_name,p.name project_label,ps.name step_label
        """ + clause, args)]
    links = _item_links(conn, list({r["session_id"] for r in rows}))
    for row in rows:
        row["items"] = links.get(row["session_id"], {"task": [], "topic": []})
        row["factor"] = _filter_factor(row["items"], f)
        for field in ("effective_seconds", "break_seconds", "rest_seconds"):
            raw = row[field] or 0
            row[field] = raw if row["factor"] == 1 else float(raw) * row["factor"]
    return rows


def _filter_factor(items, f):
    factor = 1.0
    task_items = items.get("task", [])
    if f.get("task_key") or f.get("objective_stage_key"):
        matches = [item for item in task_items if
            (not f.get("task_key") or item["ref"] == f["task_key"]) and
            (not f.get("objective_stage_key") or item.get("stage_key") == f["objective_stage_key"])]
        factor *= sum(float(i.get("weight") or 0) for i in matches) / sum(float(i.get("weight") or 0) for i in task_items) if task_items else 0
    if isinstance(f.get("topic_id"), int):
        topic_items = items.get("topic", [])
        matches = [item for item in topic_items if item["ref"] == str(f["topic_id"])]
        factor *= sum(float(i.get("weight") or 0) for i in matches) / sum(float(i.get("weight") or 0) for i in topic_items) if topic_items else 0
    return factor


def _totals_from_days(rows):
    return {"effective_seconds": int(round(sum(r["effective_seconds"] for r in rows))),
        "break_seconds": int(round(sum(r["break_seconds"] for r in rows))),
        "rest_seconds": int(round(sum(r["rest_seconds"] for r in rows))),
        "sessions": len({r["session_id"] for r in rows})}


def active_focus(conn, f):
    """Return the active timer's provisional focus split by local date."""
    row = conn.execute("""SELECT t.*,s.name subject_name,s.course_id subject_course_id,
        c.name course_name FROM timers t
        LEFT JOIN subjects s ON s.id=t.subject_id
        LEFT JOIN courses c ON c.id=COALESCE(s.course_id,t.project_course_id)
        WHERE t.status IN ('running','paused') ORDER BY t.id LIMIT 1""").fetchone()
    if not row:
        return None
    item = dict(row)
    item["objective_tasks"] = [dict(r) for r in conn.execute(
        "SELECT task_key,task_title,stage_key FROM timer_task_links WHERE timer_id=? ORDER BY task_key", (item["id"],)
    )]
    item["objective_task_keys"] = [task["task_key"] for task in item["objective_tasks"]]
    if not item["objective_task_keys"] and item.get("objective_task_key"):
        item["objective_task_keys"] = [item["objective_task_key"]]
        item["objective_tasks"] = [{"task_key":item["objective_task_key"],"task_title":item.get("objective_task_title"),"stage_key":item.get("objective_stage_key")}]
    item["course_id"] = item["project_course_id"] if item["project_id"] else item["subject_course_id"]
    state = timer.snapshot(conn, item["id"])
    days = {}
    for interval in conn.execute(
        "SELECT kind,is_rest,started_at,ended_at FROM timer_intervals WHERE timer_id=? ORDER BY id",
        (item["id"],),
    ):
        if interval["kind"] != "focus" or interval["is_rest"]:
            continue
        if interval["ended_at"] is None and state["recovery_required"]:
            continue
        end = interval["ended_at"] or state["server_now"]
        for day, seconds in split_interval(interval["started_at"], end):
            days[day] = days.get(day, 0) + seconds
    return {"timer": item, "days": days}


def live_matches(active, f):
    if not active:
        return False
    item = active["timer"]
    if f["course_id"] and item["course_id"] != f["course_id"]:
        return False
    if f["subject_id"] == "free" and (item["subject_id"] is not None or item["project_id"] is not None):
        return False
    if isinstance(f["subject_id"], int) and item["subject_id"] != f["subject_id"]:
        return False
    if f["topic_id"] == "none" and item["topic_id"] is not None:
        return False
    if isinstance(f["topic_id"], int) and item["topic_id"] != f["topic_id"]:
        return False
    if f["activity"] == "project" and item["project_id"] is None:
        return False
    if f["activity"] == "study" and item["project_id"] is not None:
        return False
    if f["project_id"] and item["project_id"] != f["project_id"]:
        return False
    if f["step_id"] and item["step_id"] != f["step_id"]:
        return False
    if f["objective_id"] and item.get("objective_id") != f["objective_id"]:
        return False
    if f.get("objective_stage_key") and item.get("objective_stage_key") != f["objective_stage_key"]:
        return False
    if f.get("task_key") and f["task_key"] not in item.get("objective_task_keys", [item.get("objective_task_key")]):
        return False
    return True


def _add_live_total(target, days, start, end):
    seconds = sum(value for day, value in days.items() if start <= day <= end)
    target["effective_seconds"] += seconds
    target["active_seconds"] = seconds


def _merge_live(rows, key, live_key, value):
    keys = key if isinstance(key, tuple) else (key,)
    live_values = live_key if isinstance(live_key, tuple) else (live_key,)
    existing = next((item for item in rows if tuple(item.get(field) for field in keys) == live_values), None)
    if existing is None:
        rows.append(value)
    else:
        existing["effective_seconds"] += value["effective_seconds"]
        existing["active_seconds"] = existing.get("active_seconds", 0) + value["effective_seconds"]


def quick_summary(conn):
    f = filters({})
    today = date.fromisoformat(f["today"])
    summary_today = totals(conn, {**f, "start": today.isoformat(), "end": today.isoformat()})
    week_start = (today - timedelta(days=today.weekday())).isoformat()
    summary_week = totals(conn, {**f, "start": week_start, "end": today.isoformat()})
    active = active_focus(conn, f)
    days = active["days"] if live_matches(active, f) else {}
    _add_live_total(summary_today, days, today.isoformat(), today.isoformat())
    _add_live_total(summary_week, days, week_start, today.isoformat())
    return {
        "today": summary_today,
        "week": summary_week,
        "timezone": f["timezone"],
    }


def history_query(f):
    clause, args = selection(f)
    return (
        """WITH selected AS (SELECT x.id,SUM(d.effective_seconds) effective_seconds,
        SUM(d.break_seconds) break_seconds,SUM(d.rest_seconds) rest_seconds,MIN(d.local_date) first_day,MAX(d.local_date) last_day
        """
        + clause
        + """ GROUP BY x.id)
        SELECT x.id,x.project_id,x.project_name,x.step_id,x.step_name,x.project_course_id,x.subject_id,x.topic_id,x.topic_name,x.session_kind,x.title,x.source,x.started_at,x.ended_at,x.local_date,x.note,
        x.objective_id,x.objective_title,x.objective_stage_key,x.objective_stage_title,x.objective_task_key,x.objective_task_title,
        x.correction_version,x.allocation_mode,x.time_split_version,c.name course_name,
        selected.effective_seconds,selected.break_seconds,selected.rest_seconds,selected.first_day,selected.last_day,
        x.effective_seconds total_effective_seconds,x.break_seconds total_break_seconds,x.rest_seconds total_rest_seconds
        FROM selected JOIN study_sessions x ON x.id=selected.id
        LEFT JOIN subjects s ON s.id=x.subject_id LEFT JOIN courses c ON c.id=COALESCE(s.course_id,x.project_course_id)
        ORDER BY selected.last_day DESC,COALESCE(x.started_at,x.local_date) DESC,x.id DESC""",
        args,
    )


def _attach_history_items(rows, selected_days, f=None):
    by_session = {}
    for day in selected_days:
        entry = by_session.setdefault(day["session_id"], {"effective_seconds":0,"break_seconds":0,"rest_seconds":0,"items":{"task":{},"topic":{}}})
        for field in ("effective_seconds","break_seconds","rest_seconds"):
            entry[field] += day[field]
        for kind in ("task","topic"):
            items = day["items"][kind]
            if not items:
                continue
            requested = (f or {}).get("task_key") or (f or {}).get("objective_stage_key") if kind == "task" else isinstance((f or {}).get("topic_id"), int)
            if requested:
                if kind == "task":
                    matches = [item for item in items if
                        (not (f or {}).get("task_key") or item["ref"] == (f or {}).get("task_key")) and
                        (not (f or {}).get("objective_stage_key") or item.get("stage_key") == (f or {}).get("objective_stage_key"))]
                else:
                    matches = [item for item in items if item["ref"] == str((f or {}).get("topic_id"))]
                for item in matches:
                    target = entry["items"][kind].setdefault(item["ref"], {"kind":kind,"title":item["title"],"seconds":0})
                    target["seconds"] += day["effective_seconds"]
                continue
            total = sum(float(item.get("weight") or 0) for item in items) or len(items)
            for item in items:
                seconds = day["effective_seconds"] * (float(item.get("weight") or 0) / total)
                target = entry["items"][kind].setdefault(item["ref"], {"kind":kind,"title":item["title"],"seconds":0})
                target["seconds"] += seconds
    for row in rows:
        details = by_session.get(row["id"], {"effective_seconds":0,"break_seconds":0,"rest_seconds":0,"items":{"task":{},"topic":{}}})
        row["effective_seconds"] = details["effective_seconds"]
        row["break_seconds"] = details["break_seconds"]
        row["rest_seconds"] = details["rest_seconds"]
        row["items"] = list(details["items"]["task"].values()) + list(details["items"]["topic"].values())
        for field in ("effective_seconds","break_seconds","rest_seconds"):
            row[field] = int(round(row[field] or 0))
        for item in row["items"]:
            item["seconds"] = int(round(item["seconds"] or 0))
    return rows


def report(conn, values):
    f = filters(values)
    selected_days = _selected_days(conn, f)
    period = _totals_from_days(selected_days)
    today = date.fromisoformat(f["today"])
    active = active_focus(conn, f)
    active_item = active["timer"] if live_matches(active, f) else None
    active_days = active["days"] if active_item else {}
    if active_item and (f.get("task_key") or f.get("objective_stage_key")):
        active_tasks = active_item.get("objective_tasks", [])
        selected = [task for task in active_tasks if
            (not f.get("task_key") or task["task_key"] == f["task_key"]) and
            (not f.get("objective_stage_key") or task["stage_key"] == f["objective_stage_key"])]
        factor = len(selected) / len(active_tasks) if active_tasks else 0
        active_days = {day: seconds * factor for day, seconds in active_days.items()}
    _add_live_total(period, active_days, f["start"], f["end"])
    summary = {"period": period}
    for label, start in [
        ("today", today),
        ("week", today - timedelta(days=today.weekday())),
        ("month", today.replace(day=1)),
    ]:
        summary[label] = totals(conn, {**f, "start": start.isoformat(), "end": today.isoformat()})
        _add_live_total(summary[label], active_days, start.isoformat(), today.isoformat())
    existing = {}
    for row in selected_days:
        existing[row["date"]] = existing.get(row["date"], 0) + row["effective_seconds"]
    start = date.fromisoformat(f["start"])
    end = date.fromisoformat(f["end"])
    by_day = []
    for offset in range((end - start).days + 1):
        key = (start + timedelta(days=offset)).isoformat()
        live_seconds = active_days.get(key, 0)
        by_day.append({"date": key,
                       "effective_seconds": int(round(existing.get(key, 0) + live_seconds)),
                       "active_seconds": live_seconds})
    def aggregate(key_fn, row_fn):
        grouped = {}
        for record in selected_days:
            key = key_fn(record)
            if key is None:
                continue
            item = grouped.setdefault(key, row_fn(record))
            item["effective_seconds"] += record["effective_seconds"]
        return sorted(grouped.values(), key=lambda item: (-item["effective_seconds"], item.get("name") or ""))
    by_subject = aggregate(lambda r: (r["subject_id"] or 0) if r["project_id"] is None else None,
        lambda r: {"subject_id":r["subject_id"],"name":r["subject_name"] or "Estudo avulso","course_name":r["course_name"],"effective_seconds":0})
    by_course = aggregate(lambda r: r["course_id"] if r["course_id"] is not None else 0,
        lambda r: {"course_id":r["course_id"],"name":r["course_name"] or "Estudo avulso","effective_seconds":0})
    by_project = aggregate(lambda r: r["project_id"],
        lambda r: {"project_id":r["project_id"],"name":r["project_label"] or r["project_name"],"effective_seconds":0})
    by_step = aggregate((lambda r: (r["project_id"],r["step_id"]) if r["project_id"] else None),
        lambda r: {"project_id":r["project_id"],"step_id":r["step_id"],"name":r["step_label"] or r["step_name"] or "Sem etapa informada","subject_name":r["project_label"] or r["project_name"],"effective_seconds":0})
    by_activity = aggregate(lambda r: (r["project_id"],r["subject_id"]),
        lambda r: {"project_id":r["project_id"],"subject_id":r["subject_id"],"name":("Projeto · "+(r["project_label"] or r["project_name"])) if r["project_id"] else ("Disciplina · "+r["subject_name"] if r["subject_id"] else "Estudo avulso"),"course_name":r["course_name"],"effective_seconds":0})
    def item_aggregate(kind, empty_label):
        grouped = {}
        for record in selected_days:
            items = record["items"][kind]
            if kind == "task" and (f.get("task_key") or f.get("objective_stage_key")):
                items = [item for item in items if
                    (not f.get("task_key") or item["ref"] == f["task_key"]) and
                    (not f.get("objective_stage_key") or item.get("stage_key") == f["objective_stage_key"])]
            elif kind == "topic" and isinstance(f.get("topic_id"), int):
                items = [item for item in items if item["ref"] == str(f["topic_id"])]
            if not items:
                if (kind == "task" and (f.get("task_key") or f.get("objective_stage_key"))) or (kind == "topic" and isinstance(f.get("topic_id"), int)):
                    continue
                items = [{"ref":None,"title":empty_label,"weight":1}]
            total_weight = sum(float(item.get("weight") or 0) for item in items) or len(items)
            for item in items:
                share = (float(item.get("weight") or 0) / total_weight) if total_weight else 0
                seconds = record["effective_seconds"] * share
                ref = item.get("ref")
                if kind == "topic":
                    key = (ref or empty_label, record["subject_id"])
                    try:
                        topic_id = int(ref) if ref is not None else None
                    except (TypeError, ValueError):
                        topic_id = None
                    entry_value = {"topic_id":topic_id,"subject_id":record["subject_id"],
                        "name":item.get("title") or empty_label,"subject_name":record["subject_name"],
                        "course_name":record["course_name"],"effective_seconds":0}
                else:
                    key = (record["objective_id"], ref or empty_label)
                    entry_value = {"task_key":ref,"objective_id":record["objective_id"],
                        "objective_title":record["objective_title"],"name":item.get("title") or empty_label,
                        "effective_seconds":0}
                entry = grouped.setdefault(key, entry_value)
                entry["effective_seconds"] += seconds
        return sorted(grouped.values(),key=lambda item:(-item["effective_seconds"],item["name"].casefold()))
    by_topic = item_aggregate("topic", "Sem tópico informado")
    by_task = item_aggregate("task", "Sem afazer informado")
    live_seconds = sum(value for day, value in active_days.items() if f["start"] <= day <= f["end"])
    if active_item and live_seconds:
        is_project = active_item["project_id"] is not None
        subject_id = active_item["subject_id"]
        project_id = active_item["project_id"]
        course_name = active_item["course_name"]
        topic_name = active_item["topic_name"] or "Sem tópico informado"
        _merge_live(by_activity, ("project_id", "subject_id"), (project_id, subject_id), {
            "project_id": project_id, "subject_id": subject_id,
            "name": ("Projeto · " + (active_item["project_name"] or active_item["title"])) if is_project else ("Disciplina · " + active_item["title"] if subject_id else "Estudo avulso"),
            "course_name": course_name or "Estudo avulso", "effective_seconds": live_seconds,
        })
        _merge_live(by_course, "course_id", active_item["course_id"], {
            "course_id": active_item["course_id"], "name": course_name or "Estudo avulso", "effective_seconds": live_seconds,
        })
        if is_project:
            _merge_live(by_project, "project_id", project_id, {
                "project_id": project_id, "name": active_item["project_name"] or active_item["title"], "effective_seconds": live_seconds,
            })
            _merge_live(by_step, ("project_id", "step_id"), (project_id, active_item["step_id"]), {
                "project_id": project_id, "step_id": active_item["step_id"],
                "name": active_item["step_name"] or "Sem etapa informada",
                "subject_name": active_item["project_name"] or active_item["title"], "effective_seconds": live_seconds,
            })
        else:
            _merge_live(by_subject, "subject_id", subject_id, {
                "subject_id": subject_id, "name": active_item["subject_name"] or "Estudo avulso",
                "course_name": course_name, "effective_seconds": live_seconds,
            })
            topic_key = (active_item["topic_id"], topic_name, subject_id)
            existing_topic = next((item for item in by_topic if (item.get("topic_id"), item["name"], item.get("subject_id")) == topic_key), None)
            if existing_topic is None:
                by_topic.append({"topic_id": active_item["topic_id"], "subject_id": subject_id,
                    "name": topic_name, "subject_name": active_item["subject_name"],
                    "course_name": course_name, "effective_seconds": live_seconds})
            else:
                existing_topic["effective_seconds"] += live_seconds
            live_tasks = [task for task in active_item.get("objective_tasks", []) if
                (not f.get("task_key") or task["task_key"] == f["task_key"]) and
                (not f.get("objective_stage_key") or task["stage_key"] == f["objective_stage_key"])]
            if live_tasks:
                for task in live_tasks:
                    existing_task = next((item for item in by_task if item.get("task_key") == task["task_key"] and item.get("objective_id") == active_item.get("objective_id")), None)
                    share = live_seconds / len(live_tasks)
                    if existing_task is None:
                        by_task.append({"task_key":task["task_key"],"objective_id":active_item.get("objective_id"),"objective_title":active_item.get("objective_title"),"name":task.get("task_title") or task["task_key"],"effective_seconds":share})
                    else:
                        existing_task["effective_seconds"] += share
            else:
                existing_task = next((item for item in by_task if item.get("task_key") is None), None)
                if existing_task is None:
                    by_task.append({"task_key":None,"name":"Sem afazer informado","effective_seconds":live_seconds})
                else:
                    existing_task["effective_seconds"] += live_seconds
    pages = max(1, (period["sessions"] + f["page_size"] - 1) // f["page_size"])
    f["page"] = min(f["page"], pages)
    sql, args = history_query(f)
    rows = [
        dict(r)
        for r in conn.execute(
            sql + " LIMIT ? OFFSET ?", [*args, f["page_size"], (f["page"] - 1) * f["page_size"]]
        )
    ]
    rows = _attach_history_items(rows, selected_days, f)
    return {
        "filters": f,
        "summary": summary,
        "by_day": by_day,
        "by_activity": by_activity,
        "by_project": by_project,
        "by_step": by_step,
        "by_subject": by_subject,
        "by_course": by_course,
        "by_topic": by_topic,
        "by_task": by_task,
        "history": {
            "rows": rows,
            "page": f["page"],
            "pages": pages,
            "page_size": f["page_size"],
            "total": period["sessions"],
        },
    }


def safe_cell(value):
    text = "" if value is None else str(value)
    # Prefix text which Excel might evaluate, even after leading whitespace.
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def item_time_label(seconds):
    seconds = max(0, int(round(seconds or 0)))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min"
    return f"{seconds} s"


def local_time(value):
    return datetime.fromisoformat(value).astimezone(LOCAL_ZONE).isoformat() if value else ""


def export_csv(conn, values):
    f = filters(values)
    sql, args = history_query(f)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        [
            "ID",
            "Data inicial no período",
            "Data final no período",
            "Curso",
            "Disciplina/estudo",
            "Origem",
            "Versão",
            "Início da sessão (São Paulo)",
            "Fim da sessão (São Paulo)",
            "Bruto no período (s)",
            "Pausas curtas no período (s)",
            "Líquido no período (s)",
            "Líquido total da sessão (s)",
            "Nota",
            "Filtro inicial",
            "Filtro final",
            "Fuso",
            "Tópico",
            "Tipo de sessão",
            "Intervalos programados no período (s)",
            "Atividade", "Projeto", "Etapa", "Objetivo", "Etapa do plano", "Afazeres", "Tópicos",
        ]
    )
    export_rows = [dict(row) for row in conn.execute(sql, args)]
    export_rows = _attach_history_items(export_rows, _selected_days(conn, f), f)
    for row in export_rows:
        task_text = " · ".join(f"{item['title']} ({item_time_label(item['seconds'])})" for item in row["items"] if item["kind"] == "task")
        topic_text = " · ".join(f"{item['title']} ({item_time_label(item['seconds'])})" for item in row["items"] if item["kind"] == "topic")
        writer.writerow(
            [
                row["id"],
                row["first_day"],
                row["last_day"],
                safe_cell(row["course_name"]),
                safe_cell(row["title"]),
                row["source"],
                row["correction_version"],
                local_time(row["started_at"]),
                local_time(row["ended_at"]),
                row["effective_seconds"] + row["break_seconds"] + row["rest_seconds"],
                row["break_seconds"],
                row["effective_seconds"],
                row["total_effective_seconds"],
                safe_cell(row["note"]),
                f["start"],
                f["end"],
                f["timezone"],
                safe_cell(row["topic_name"]),
                row["session_kind"] or "",
                row["rest_seconds"],
                "Projeto" if row["project_id"] else "Estudo",
                safe_cell(row["project_name"]),safe_cell(row["step_name"]),
                safe_cell(row["objective_title"]),safe_cell(row["objective_stage_title"]),
                safe_cell(task_text),safe_cell(topic_text),
            ]
        )
    return "\ufeff" + output.getvalue()
