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
    return {
        "activity": activity,
        "project_id": number(values.get('project_id'), 'Projeto'),
        "step_id": number(values.get('step_id'), 'Etapa'),
        "objective_id": number(values.get('objective_id'), 'Objetivo'),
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
        where.append("x.topic_id IS NULL")
    elif f.get("topic_id"):
        where.append("x.topic_id=?")
        args.append(f["topic_id"])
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
    joins = "FROM session_days d JOIN study_sessions x ON x.id=d.session_id"
    if labels or f["course_id"]:
        joins += " LEFT JOIN subjects s ON s.id=x.subject_id"
    if labels:
        joins += " LEFT JOIN courses c ON c.id=COALESCE(s.course_id,x.project_course_id)"
    return joins + " WHERE " + " AND ".join(where), args


def totals(conn, f):
    clause, args = selection(f)
    return dict(
        conn.execute(
            """SELECT COALESCE(SUM(d.effective_seconds),0) effective_seconds,
        COALESCE(SUM(d.break_seconds),0) break_seconds,COALESCE(SUM(d.rest_seconds),0) rest_seconds,COUNT(DISTINCT x.id) sessions """
            + clause,
            args,
        ).fetchone()
    )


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
        x.correction_version,x.allocation_mode,c.name course_name,
        selected.effective_seconds,selected.break_seconds,selected.rest_seconds,selected.first_day,selected.last_day,
        x.effective_seconds total_effective_seconds,x.break_seconds total_break_seconds,x.rest_seconds total_rest_seconds
        FROM selected JOIN study_sessions x ON x.id=selected.id
        LEFT JOIN subjects s ON s.id=x.subject_id LEFT JOIN courses c ON c.id=COALESCE(s.course_id,x.project_course_id)
        ORDER BY selected.last_day DESC,COALESCE(x.started_at,x.local_date) DESC,x.id DESC""",
        args,
    )


def report(conn, values):
    f = filters(values)
    period = totals(conn, f)
    today = date.fromisoformat(f["today"])
    active = active_focus(conn, f)
    active_item = active["timer"] if live_matches(active, f) else None
    active_days = active["days"] if active_item else {}
    _add_live_total(period, active_days, f["start"], f["end"])
    summary = {"period": period}
    for label, start in [
        ("today", today),
        ("week", today - timedelta(days=today.weekday())),
        ("month", today.replace(day=1)),
    ]:
        summary[label] = totals(conn, {**f, "start": start.isoformat(), "end": today.isoformat()})
        _add_live_total(summary[label], active_days, start.isoformat(), today.isoformat())
    clause, args = selection(f)
    existing = {
        r["date"]: dict(r)
        for r in conn.execute(
            "SELECT d.local_date date,SUM(d.effective_seconds) effective_seconds "
            + clause
            + " GROUP BY d.local_date",
            args,
        )
    }
    start = date.fromisoformat(f["start"])
    end = date.fromisoformat(f["end"])
    by_day = []
    for offset in range((end - start).days + 1):
        key = (start + timedelta(days=offset)).isoformat()
        live_seconds = active_days.get(key, 0)
        by_day.append({**existing.get(key, {"date": key, "effective_seconds": 0}),
                       "effective_seconds": existing.get(key, {}).get("effective_seconds", 0) + live_seconds,
                       "active_seconds": live_seconds})
    clause, args = selection(f, labels=True)
    by_subject = [
        dict(r)
        for r in conn.execute(
            """SELECT x.subject_id,COALESCE(s.name,'Estudo avulso') name,
        c.name course_name,SUM(d.effective_seconds) effective_seconds
        """
            + clause
            + " AND x.project_id IS NULL GROUP BY x.subject_id ORDER BY effective_seconds DESC,name COLLATE NOCASE,x.subject_id",
            args,
        )
    ]
    by_course = [
        dict(r)
        for r in conn.execute(
            "SELECT c.id course_id,COALESCE(c.name,'Estudo avulso') name,SUM(d.effective_seconds) effective_seconds "
            + clause
            + " GROUP BY c.id ORDER BY effective_seconds DESC,name",
            args,
        )
    ]
    by_topic = [
        dict(r)
        for r in conn.execute(
            "SELECT x.topic_id,x.subject_id,COALESCE(x.topic_name,'Sem tópico informado') name,s.name subject_name,c.name course_name,SUM(d.effective_seconds) effective_seconds "
            + clause
            + " AND x.project_id IS NULL GROUP BY x.topic_id,x.topic_name,x.subject_id ORDER BY effective_seconds DESC,name",
            args,
        )
    ]
    by_project = [dict(r) for r in conn.execute(
        "SELECT x.project_id,COALESCE(p.name,x.project_name) name,SUM(d.effective_seconds) effective_seconds "
        + clause.replace(' WHERE ', ' LEFT JOIN projects p ON p.id=x.project_id WHERE ', 1)
        + " AND x.project_id IS NOT NULL GROUP BY x.project_id ORDER BY effective_seconds DESC,name", args)]
    by_step = [dict(r) for r in conn.execute(
        "SELECT x.project_id,x.step_id,COALESCE(st.name,x.step_name,'Sem etapa informada') name,p.name subject_name,SUM(d.effective_seconds) effective_seconds "
        + clause.replace(' WHERE ', ' LEFT JOIN projects p ON p.id=x.project_id LEFT JOIN project_steps st ON st.id=x.step_id WHERE ', 1) + " AND x.project_id IS NOT NULL GROUP BY x.project_id,x.step_id ORDER BY effective_seconds DESC,name", args)]
    by_activity = [dict(r) for r in conn.execute(
        "SELECT x.project_id,x.subject_id,CASE WHEN x.project_id IS NOT NULL THEN 'Projeto · ' || COALESCE(p.name,x.project_name) WHEN x.subject_id IS NOT NULL THEN 'Disciplina · ' || s.name ELSE 'Estudo avulso' END name,CASE WHEN COUNT(DISTINCT COALESCE(c.id,0))=1 THEN MAX(c.name) ELSE 'Vínculos de curso diferentes' END course_name,SUM(d.effective_seconds) effective_seconds "
        + clause.replace(' WHERE ', ' LEFT JOIN projects p ON p.id=x.project_id WHERE ', 1) + " GROUP BY x.project_id,x.subject_id ORDER BY effective_seconds DESC,name", args)]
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
    pages = max(1, (period["sessions"] + f["page_size"] - 1) // f["page_size"])
    f["page"] = min(f["page"], pages)
    sql, args = history_query(f)
    rows = [
        dict(r)
        for r in conn.execute(
            sql + " LIMIT ? OFFSET ?", [*args, f["page_size"], (f["page"] - 1) * f["page_size"]]
        )
    ]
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
            "Atividade", "Projeto", "Etapa",
        ]
    )
    for row in conn.execute(sql, args):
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
            ]
        )
    return "\ufeff" + output.getvalue()
