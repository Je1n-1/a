"""Relógio persistido: transições serializadas, recuperação e conclusão única."""

from datetime import datetime, timedelta
from . import catalog, topics, projects
from .domain import DomainError, LOCAL_ZONE, clean, get, now
from .objective_context import resolve as resolve_objective_context
from .sessions import instant, rebuild_days

RECOVERY_SECONDS = 8 * 3600


def snapshot(conn, ident, current=None):
    timer = get(conn, "timers", ident)
    current = current or now()
    totals = {"focus": 0, "break": 0, "rest": 0}
    opened = None
    clock_error = False
    for row in conn.execute("SELECT * FROM timer_intervals WHERE timer_id=? ORDER BY id", (ident,)):
        seconds = int(
            (
                datetime.fromisoformat(row["ended_at"] or current)
                - datetime.fromisoformat(row["started_at"])
            ).total_seconds()
        )
        clock_error = clock_error or seconds < 0
        if row["ended_at"] is None:
            opened = dict(row)
        totals["rest" if row["is_rest"] else row["kind"]] += max(0, seconds)
    timer.update(
        effective_seconds=totals["focus"],
        break_seconds=totals["break"],
        rest_seconds=totals["rest"],
        total_seconds=sum(totals.values()),
        server_now=current,
    )
    subject = conn.execute(
        "SELECT s.name,c.name course_name FROM subjects s JOIN courses c ON c.id=s.course_id WHERE s.id=?",
        (timer["subject_id"],),
    ).fetchone()
    timer["course_name"] = subject["course_name"] if subject else None
    topic_rows = conn.execute(
        "SELECT topic_id,topic_name,position FROM timer_topic_links WHERE timer_id=? ORDER BY position,topic_id",
        (ident,),
    ).fetchall()
    if not topic_rows and timer["topic_id"] is not None:
        topic_rows = [{"topic_id": timer["topic_id"], "topic_name": timer["topic_name"], "position": 0}]
    timer["topic_ids"] = [row["topic_id"] for row in topic_rows]
    timer["topics"] = [dict(row) for row in topic_rows]
    if timer["project_course_id"] is not None:
        timer["course_name"] = get(conn, "courses", timer["project_course_id"])["name"]
    session = conn.execute("SELECT id FROM study_sessions WHERE timer_id=?", (ident,)).fetchone()
    timer["session_id"] = session["id"] if session else None
    timer["objective_task_keys"] = [row[0] for row in conn.execute(
        "SELECT task_key FROM timer_task_links WHERE timer_id=? ORDER BY task_key", (ident,)
    )]
    if not timer["objective_task_keys"] and timer["objective_task_key"]:
        timer["objective_task_keys"] = [timer["objective_task_key"]]
    confirmation = conn.execute(
        "SELECT confirmed_at FROM timer_recoveries WHERE timer_id=? ORDER BY id DESC LIMIT 1",
        (ident,),
    ).fetchone()
    reference = confirmation["confirmed_at"] if confirmation else timer["started_at"]
    timer["recovery_required"] = (
        timer["status"] in ("running", "paused")
        and (instant(current, "Agora") - instant(reference, "Confirmação")).total_seconds()
        >= RECOVERY_SECONDS
    )
    timer["recovery_limit_seconds"] = RECOVERY_SECONDS
    timer["open_interval"] = opened
    timer["rest_active"] = bool(opened and opened["is_rest"])
    timer["clock_error"] = clock_error
    return timer


def active(conn):
    row = conn.execute("SELECT id FROM timers WHERE status IN ('running','paused')").fetchone()
    return snapshot(conn, row["id"]) if row else None


def start(conn, values):
    token = clean(values.get("operation_key"), "Identificador da operação", 80, required=True)
    subject_id = values.get("subject_id")
    if subject_id is not None and (isinstance(subject_id, bool) or not isinstance(subject_id, int)):
        raise DomainError("Selecione uma disciplina válida.")
    objective_id, objective_title, stage_key, stage_title, task_key, task_title, extra_tasks = _resolve_objective(conn, values)
    new_name = clean(values.get("new_topic_name"), "Nome do tópico")
    requested_topic_ids = values.get("topic_ids")
    if requested_topic_ids is not None:
        if (not isinstance(requested_topic_ids, list) or len(requested_topic_ids) > 300
                or any(type(item) is not int or item < 1 for item in requested_topic_ids)
                or len(set(requested_topic_ids)) != len(requested_topic_ids)):
            raise DomainError("Escolha uma lista válida de tópicos.")
        if values.get("topic_id") is not None and requested_topic_ids and values["topic_id"] != requested_topic_ids[0]:
            raise DomainError("O tópico principal precisa ser o primeiro da seleção.")
    previous = conn.execute("SELECT * FROM timers WHERE operation_key=?", (token,)).fetchone()
    if previous:
        stored_keys = [row[0] for row in conn.execute(
            "SELECT task_key FROM timer_task_links WHERE timer_id=? ORDER BY task_key", (previous["id"],)
        )]
        if not stored_keys and previous["objective_task_key"]:
            stored_keys = [previous["objective_task_key"]]
        requested_keys = sorted(([task_key] if task_key else []) + [item["task_key"] for item in extra_tasks])
        same_topic = (
            catalog.key(previous["topic_name"] or "") == catalog.key(new_name)
            if new_name
            else previous["topic_id"] == ((requested_topic_ids or [None])[0] if requested_topic_ids is not None else values.get("topic_id"))
        )
        old_topics = [r[0] for r in conn.execute(
            "SELECT topic_id FROM timer_topic_links WHERE timer_id=? ORDER BY position,topic_id", (previous["id"],)
        )]
        if requested_topic_ids is not None and old_topics != requested_topic_ids:
            raise DomainError("Identificador já utilizado em outra seleção de tópicos.", 409)
        same_kind = previous["session_kind"] == values.get("session_kind", previous["session_kind"])
        if (previous["subject_id"] != subject_id or not same_topic or not same_kind
                or previous["project_id"] != values.get("project_id")
                or previous["step_id"] != values.get("step_id")
                or previous["objective_id"] != objective_id
                or previous["objective_stage_key"] != stage_key
                or previous["objective_task_key"] != task_key):
            raise DomainError(
                "Identificador já utilizado em outro estudo. Confira a sessão atual.", 409
            )
        if sorted(stored_keys) != requested_keys:
            raise DomainError("Identificador já utilizado em outra seleção de afazeres.", 409)
        return snapshot(conn, previous["id"])
    if active(conn):
        raise DomainError(
            "Já existe um relógio em andamento. Abra Hoje para continuar ou finalizar.", 409
        )
    if subject_id is not None:
        subject = get(conn, "subjects", subject_id)
        catalog.active_course(conn, subject["course_id"])
        if subject["archived_at"]:
            raise DomainError("Restaure a disciplina antes de estudar.", 409)
        title = subject["name"]
    else:
        title = clean(values.get("title") or "Estudo avulso", "Nome do estudo", required=True)
    project = projects.link(conn, values)
    if project["project_id"] is not None:
        title = project["project_name"]
    topic_values = dict(values)
    if requested_topic_ids:
        topic_values["topic_id"] = requested_topic_ids[0]
        topic_values.pop("new_topic_name", None)
    topic = topics.link(conn, subject_id, topic_values, allow_create=True)
    selected_topics = []
    if requested_topic_ids is not None:
        if requested_topic_ids and subject_id is None:
            raise DomainError("Tópicos só podem ser vinculados ao estudo de uma disciplina.")
        for topic_id in requested_topic_ids:
            selected = get(conn, "topics", topic_id)
            if selected["subject_id"] != subject_id:
                raise DomainError("Todos os tópicos devem pertencer à disciplina selecionada.")
            selected_topics.append(selected)
    elif topic["topic_id"] is not None:
        selected_topics = [get(conn, "topics", topic["topic_id"])]
    stamp = now()
    ident = conn.execute(
        "INSERT INTO timers(subject_id,title,status,started_at,operation_key,topic_id,topic_name,session_kind,objective_id,objective_title,objective_stage_key,objective_stage_title,objective_task_key,objective_task_title) VALUES (?,?,'running',?,?,?,?,?,?,?,?,?,?,?)",
        (
            subject_id,
            title,
            stamp,
            token,
            topic["topic_id"],
            topic["topic_name"],
            topic["session_kind"],
            objective_id,
            objective_title,
            stage_key,
            stage_title,
            task_key,
            task_title,
        ),
    ).lastrowid
    if selected_topics:
        conn.executemany(
            "INSERT INTO timer_topic_links(timer_id,topic_id,topic_name,position) VALUES (?,?,?,?)",
            [(ident, row["id"], row["name"], index) for index, row in enumerate(selected_topics)],
        )
    all_tasks = ([{"task_key": task_key, "task_title": task_title}] if task_key else []) + extra_tasks
    if all_tasks and objective_id and stage_key:
        conn.executemany(
            "INSERT INTO timer_task_links(timer_id,objective_id,stage_key,task_key,task_title) VALUES (?,?,?,?,?)",
            [(ident, objective_id, stage_key, item["task_key"], item["task_title"]) for item in all_tasks],
        )
    conn.execute(
        "INSERT INTO timer_intervals(timer_id,kind,started_at) VALUES (?,'focus',?)", (ident, stamp)
    )
    projects.attach(conn, "timers", ident, project)
    return snapshot(conn, ident)


def check_version(timer, values):
    if type(values.get("version")) is not int or values["version"] != timer["version"]:
        raise DomainError(
            "O relógio mudou em outra aba. O estado foi atualizado; confira e tente novamente.", 409
        )


def _resolve_objective(conn, values):
    """Validate and snapshot an optional objective/stage/task label."""
    return resolve_objective_context(conn, values)


def recover(conn, ident, values):
    token = clean(values.get("operation_key"), "Identificador da operação", 80, required=True)
    previous = conn.execute(
        "SELECT timer_id FROM timer_recoveries WHERE operation_key=?", (token,)
    ).fetchone()
    if previous:
        if previous["timer_id"] != ident:
            raise DomainError("Identificador já usado em outro relógio.", 409)
        return snapshot(conn, ident)
    stamp = now()
    timer = snapshot(conn, ident, stamp)
    check_version(timer, values)
    if timer["status"] not in ("running", "paused"):
        raise DomainError("Este relógio já foi encerrado.", 409)
    if timer["clock_error"]:
        raise DomainError(
            "O horário do computador voltou no tempo. Corrija-o antes de recuperar o relógio.", 409
        )
    choice = values.get("choice")
    if choice not in ("full", "cutoff"):
        raise DomainError("Escolha manter o período ou informar quando parou.")
    interval = timer["open_interval"]
    if not interval:
        raise DomainError("Não há intervalo aberto para recuperar.", 409)
    cutoff = None
    if choice == "cutoff":
        if timer["status"] != "running":
            raise DomainError("O estudo já está pausado. Confirme o período registrado.", 409)
        accepted = instant(values.get("cutoff_at"), "Quando parei")
        if not instant(interval["started_at"], "Início") <= accepted <= instant(stamp, "Agora"):
            raise DomainError("O horário deve ficar entre a última retomada e agora.")
        cutoff = accepted.isoformat()
        conn.execute("UPDATE timer_intervals SET ended_at=? WHERE id=?", (cutoff, interval["id"]))
        conn.execute(
            "INSERT INTO timer_intervals(timer_id,kind,started_at) VALUES (?,'break',?)",
            (ident, cutoff),
        )
    elif timer["status"] == "running":
        conn.execute("UPDATE timer_intervals SET ended_at=? WHERE id=?", (stamp, interval["id"]))
        conn.execute(
            "INSERT INTO timer_intervals(timer_id,kind,started_at) VALUES (?,'break',?)",
            (ident, stamp),
        )
    # Toda revisão deixa o relógio pausado, para o usuário retomar conscientemente.
    conn.execute("UPDATE timers SET status='paused',version=version+1 WHERE id=?", (ident,))
    accepted = snapshot(conn, ident, stamp)["effective_seconds"]
    conn.execute(
        """INSERT INTO timer_recoveries
        (timer_id,operation_key,choice,cutoff_at,previous_effective_seconds,accepted_effective_seconds,confirmed_at)
        VALUES (?,?,?,?,?,?,?)""",
        (ident, token, choice, cutoff, timer["effective_seconds"], accepted, stamp),
    )
    return snapshot(conn, ident, stamp)


def transition(conn, ident, action, values, *, _at=None):
    if action in ("break-plan", "break-clear"):
        return planned_break(conn, ident, action, values)
    if action == "recover":
        return recover(conn, ident, values)
    timer = get(conn, "timers", ident)
    if action not in ("pause", "resume", "finish", "cancel"):
        raise DomainError("Ação inválida.", 404)
    if (timer["status"] == "completed" and action == "finish") or (
        timer["status"] == "cancelled" and action == "cancel"
    ):
        return snapshot(conn, ident)
    check_version(timer, values)
    if timer["status"] not in ("running", "paused"):
        raise DomainError("Este relógio já foi encerrado.", 409)
    next_status = {
        "pause": "paused",
        "resume": "running",
        "finish": "completed",
        "cancel": "cancelled",
    }[action]
    rest_to_pause = action == "pause" and conn.execute(
        "SELECT 1 FROM timer_intervals WHERE timer_id=? AND ended_at IS NULL AND is_rest=1",
        (ident,),
    ).fetchone()
    if timer["status"] == next_status and not rest_to_pause:
        return snapshot(conn, ident)
    stamp = _at or now()
    state = snapshot(conn, ident, stamp)
    if action in ("resume", "finish") and state["recovery_required"]:
        raise DomainError(
            "Esta sessão ficou aberta por 8 horas ou mais. Revise o período antes de retomar ou finalizar.",
            409,
        )
    interval = conn.execute(
        "SELECT * FROM timer_intervals WHERE timer_id=? AND ended_at IS NULL", (ident,)
    ).fetchone()
    if (
        not interval
        or instant(stamp, "Agora") < instant(interval["started_at"], "Início")
        or state["clock_error"]
    ):
        raise DomainError(
            "O horário do sistema mudou. Confira o relógio do computador antes de continuar.", 409
        )
    if action == "finish" and state["effective_seconds"] < 1:
        raise DomainError("Estude por pelo menos um segundo antes de finalizar.")
    note = clean(values.get("note"), "O que estudei", 5000) if action == "finish" else ""
    conn.execute("UPDATE timer_intervals SET ended_at=? WHERE id=?", (stamp, interval["id"]))
    ended = stamp if action in ("finish", "cancel") else None
    conn.execute(
        "UPDATE timers SET status=?,ended_at=?,break_until=NULL,version=version+1 WHERE id=?",
        (next_status, ended, ident),
    )
    if action in ("pause", "resume"):
        conn.execute(
            "INSERT INTO timer_intervals(timer_id,kind,started_at) VALUES (?,?,?)",
            (ident, "break" if action == "pause" else "focus", stamp),
        )
    if action == "finish":
        totals = snapshot(conn, ident, stamp)
        local_date = (
            datetime.fromisoformat(timer["started_at"]).astimezone(LOCAL_ZONE).date().isoformat()
        )
        session_id = conn.execute(
            """INSERT INTO study_sessions(timer_id,subject_id,title,source,started_at,ended_at,
            local_date,effective_seconds,break_seconds,note,created_at,objective_id,objective_title,
            objective_stage_key,objective_stage_title,objective_task_key,objective_task_title)
            VALUES (?,?,?,'timer',?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ident,
                timer["subject_id"],
                timer["title"],
                timer["started_at"],
                stamp,
                local_date,
                totals["effective_seconds"],
                totals["break_seconds"],
                note,
                stamp,
                timer["objective_id"],
                timer["objective_title"],
                timer["objective_stage_key"],
                timer["objective_stage_title"],
                timer["objective_task_key"],
                timer["objective_task_title"],
            ),
        ).lastrowid
        conn.execute(
            "UPDATE study_sessions SET topic_id=?,topic_name=?,session_kind=?,rest_seconds=? WHERE id=?",
            (timer["topic_id"], timer["topic_name"], timer["session_kind"], totals["rest_seconds"], session_id),
        )
        timer_topics = conn.execute(
            "SELECT topic_id,topic_name,position FROM timer_topic_links WHERE timer_id=? ORDER BY position,topic_id",
            (ident,),
        ).fetchall()
        if not timer_topics and timer["topic_id"] is not None:
            timer_topics = [{"topic_id": timer["topic_id"], "topic_name": timer["topic_name"], "position": 0}]
        if timer_topics:
            conn.executemany(
                "INSERT INTO session_topic_links(session_id,topic_id,topic_name,position) VALUES (?,?,?,?)",
                [(session_id, row["topic_id"], row["topic_name"], row["position"]) for row in timer_topics],
            )
        projects.attach(conn, "study_sessions", session_id, timer)
        task_links = conn.execute(
            "SELECT objective_id,stage_key,task_key,task_title FROM timer_task_links WHERE timer_id=?",
            (ident,),
        ).fetchall()
        if task_links:
            conn.executemany(
                "INSERT INTO session_task_links(session_id,objective_id,stage_key,task_key,task_title) VALUES (?,?,?,?,?)",
                [(session_id, row["objective_id"], row["stage_key"], row["task_key"], row["task_title"])
                 for row in task_links],
            )
        results = values.get("topic_results")
        if results is not None:
            if not isinstance(results, list):
                raise DomainError("Informe os resultados dos tópicos em uma lista.")
            allowed_topics = {row["topic_id"] for row in timer_topics}
            seen = set()
            for result in results:
                if not isinstance(result, dict) or type(result.get("topic_id")) is not int or result["topic_id"] not in allowed_topics or result["topic_id"] in seen:
                    raise DomainError("O resultado contém um tópico que não pertence a esta sessão.")
                seen.add(result["topic_id"])
                update = {field: result[field] for field in ("version", "completed", "needs_review") if field in result}
                if "version" not in update or not ({"completed", "needs_review"} & update.keys()):
                    raise DomainError("Marque conclusão ou revisão explicitamente para salvar uma alteração.")
                topics.update(conn, result["topic_id"], update)
        elif values.get("topic_result") is not None:
            if timer["topic_id"] is None or not isinstance(values["topic_result"], dict):
                raise DomainError("Escolha um tópico para registrar sua conclusão ou revisão.")
            topics.update(conn, timer["topic_id"], values["topic_result"])
        rebuild_days(conn, session_id)
        if values.get("time_split") is not None:
            from .time_split import apply as apply_time_split
            apply_time_split(conn, session_id, values["time_split"])
        task_updates = values.get("task_updates")
        if isinstance(task_updates, list) and task_updates and timer.get("objective_id"):
            from .objectives import batch_update_from_session
            linked = conn.execute(
                "SELECT task_key FROM timer_task_links WHERE timer_id=? AND objective_id=?",
                (ident, timer["objective_id"]),
            ).fetchall()
            allowed_keys = {row["task_key"] for row in linked}
            if not allowed_keys and timer.get("objective_task_key"):
                allowed_keys.add(timer["objective_task_key"])
            placeholders = ",".join("?" for _ in allowed_keys)
            allowed_ids = set()
            if placeholders:
                allowed_ids = {row[0] for row in conn.execute(
                    f"SELECT id FROM objective_tasks WHERE objective_id=? AND task_key IN ({placeholders})",
                    [timer["objective_id"], *allowed_keys],
                )}
            selected_updates = [update for update in task_updates
                                if isinstance(update, dict) and type(update.get("task_id")) is int
                                and update["task_id"] in allowed_ids]
            batch_update_from_session(conn, timer["objective_id"], selected_updates)
    return snapshot(conn, ident, stamp)


def planned_break(conn, ident, action, values):
    """O prazo apenas avisa; descanso e pausa curta têm contadores separados."""
    stamp = now()
    state = snapshot(conn, ident, stamp)
    check_version(state, values)
    if state["status"] not in ("running", "paused"):
        raise DomainError("Este relógio já foi encerrado.", 409)
    if action == "break-clear":
        conn.execute(
            "UPDATE timers SET break_until=NULL,version=version+1 WHERE id=?", (ident,)
        )
        return snapshot(conn, ident, stamp)
    if state["clock_error"] or state["recovery_required"]:
        raise DomainError("Revise o período do relógio antes de programar um intervalo.", 409)
    current = instant(stamp, "Agora")
    if "minutes" in values and "return_at" in values:
        raise DomainError("Escolha a duração ou o horário de retorno.")
    if "minutes" in values:
        minutes = values["minutes"]
        if type(minutes) is not int or not 1 <= minutes <= 1440:
            raise DomainError("Informe uma duração de 1 a 1.440 minutos.")
        deadline = current + timedelta(minutes=minutes)
    else:
        deadline = instant(values.get("return_at"), "Horário de retorno")
        if not current < deadline <= current + timedelta(days=1):
            raise DomainError("Escolha um retorno futuro, dentro das próximas 24 horas.")
    if state["status"] == "running":
        # A transição existente fecha foco e abre pausa na mesma transação.
        transition(conn, ident, "pause", values, _at=stamp)
        conn.execute("UPDATE timer_intervals SET is_rest=1 WHERE timer_id=? AND ended_at IS NULL", (ident,))
    elif not state["rest_active"]:
        # Preserva a pausa curta anterior. O descanso programado começa agora.
        conn.execute("UPDATE timer_intervals SET ended_at=? WHERE timer_id=? AND ended_at IS NULL", (stamp, ident))
        conn.execute("INSERT INTO timer_intervals(timer_id,kind,started_at,is_rest) VALUES (?,'break',?,1)", (ident, stamp))
    conn.execute(
        "UPDATE timers SET break_until=?,version=version+1 WHERE id=?",
        (deadline.isoformat(), ident),
    )
    return snapshot(conn, ident, stamp)


def recent(conn):
    return [
        dict(row)
        for row in conn.execute("""SELECT x.*,c.name course_name FROM study_sessions x
        LEFT JOIN subjects s ON s.id=x.subject_id LEFT JOIN courses c ON c.id=COALESCE(s.course_id,x.project_course_id)
        ORDER BY x.id DESC LIMIT 5""")
    ]
