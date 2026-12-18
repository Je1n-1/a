"""Proportional time slices for tasks and topics within an existing study session."""

from __future__ import annotations

import math

from .domain import DomainError, get


KINDS = {"task", "topic"}


def _item_identity(item):
    if not isinstance(item, dict):
        raise DomainError("Cada item da divisão deve ser um objeto.")
    kind, key = item.get("kind"), item.get("key")
    if not isinstance(kind, str) or kind not in KINDS:
        raise DomainError("O tipo do item deve ser task ou topic.")
    if kind == "task":
        if not isinstance(key, str) or not key or len(key) > 80:
            raise DomainError("Informe uma chave de afazer válida.")
        return kind, key
    if type(key) is not int or key < 1:
        raise DomainError("Informe um ID de tópico válido.")
    return kind, key


def normalize(total_seconds, items):
    """Convert per-item minute weights into exact integer seconds by largest remainder."""
    if type(total_seconds) is not int or total_seconds < 0:
        raise DomainError("O tempo total da sessão deve ser um inteiro não negativo.")
    if not isinstance(items, list) or not items:
        raise DomainError("Informe pelo menos um item para dividir o tempo.")

    prepared, seen = [], set()
    for item in items:
        kind, key = _item_identity(item)
        identity = (kind, key)
        if identity in seen:
            raise DomainError("Não repita itens na divisão do tempo.")
        seen.add(identity)
        minutes = item.get("minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
            raise DomainError("Informe os minutos de cada item como número.")
        if minutes < 0 or minutes > 1440 or not math.isfinite(minutes):
            raise DomainError("Os minutos de cada item devem ficar entre 0 e 1.440.")
        prepared.append({"kind": kind, "key": key, "minutes": float(minutes)})

    total_weight = sum(item["minutes"] for item in prepared)
    if total_weight <= 0:
        raise DomainError("Informe pelo menos um item com mais de zero minuto.")
    quotas = [total_seconds * item["minutes"] / total_weight for item in prepared]
    allocated = [math.floor(quota) for quota in quotas]
    remainder = total_seconds - sum(allocated)
    order = sorted(range(len(quotas)), key=lambda index: (-(quotas[index] - allocated[index]), index))
    for index in order[:remainder]:
        allocated[index] += 1
    return [
        {"kind": item["kind"], "key": item["key"], "allocated_seconds": allocated[index]}
        for index, item in enumerate(prepared)
    ]


def _session_items(conn, session):
    tasks = conn.execute(
        "SELECT task_key AS item_key FROM session_task_links WHERE session_id=? ORDER BY rowid",
        (session["id"],),
    ).fetchall()
    if not tasks and session.get("objective_id") and session.get("objective_task_key"):
        conn.execute(
            """INSERT INTO session_task_links(session_id,objective_id,stage_key,task_key,task_title)
            VALUES (?,?,?,?,?)""",
            (session["id"], session["objective_id"], session["objective_stage_key"],
             session["objective_task_key"], session["objective_task_title"] or "Afazer"),
        )
        tasks = [{"item_key": session["objective_task_key"]}]

    topics = conn.execute(
        "SELECT topic_id AS item_key FROM session_topic_links WHERE session_id=? ORDER BY position,topic_id",
        (session["id"],),
    ).fetchall()
    if not topics and session.get("topic_id") is not None:
        topics = [{"item_key": session["topic_id"]}]
    return {
        "task": {row["item_key"] for row in tasks},
        "topic": {row["item_key"] for row in topics},
    }


def _ensure_topic_snapshot(conn, session):
    if session.get("topic_id") is None:
        return
    conn.execute(
        """INSERT OR IGNORE INTO session_topic_links(session_id,topic_id,topic_name,position)
        VALUES (?,?,?,0)""",
        (session["id"], session["topic_id"], session.get("topic_name") or "Tópico"),
    )


def apply(conn, session_id, split):
    """Apply equal or manual proportions, validating submitted items against session links."""
    session = get(conn, "study_sessions", session_id)
    if not isinstance(split, dict) or split.get("mode") not in ("equal", "manual"):
        raise DomainError("Escolha divisão igual ou manual.")
    items = split.get("items")
    if not isinstance(items, list) or not items:
        raise DomainError("Informe os itens vinculados à sessão.")

    submitted, groups = set(), {kind: [] for kind in KINDS}
    for item in items:
        identity = _item_identity(item)
        if identity in submitted:
            raise DomainError("Não repita itens na divisão do tempo.")
        submitted.add(identity)
        groups[identity[0]].append(item)

    expected = _session_items(conn, session)
    planned = {}
    for kind, group in groups.items():
        if not group:
            continue
        keys = { _item_identity(item)[1] for item in group }
        if keys != expected[kind]:
            raise DomainError("Os itens enviados devem corresponder aos itens desta sessão.")
        if split["mode"] == "manual":
            planned[kind] = normalize(session["effective_seconds"], group)
        else:
            planned[kind] = [
                {"kind": kind, "key": key, "allocated_seconds": None}
                for key in sorted(keys, key=str)
            ]

    changed = False
    for kind, allocation in planned.items():
        table, key_column = (("session_task_links", "task_key") if kind == "task"
                             else ("session_topic_links", "topic_id"))
        if kind == "topic":
            _ensure_topic_snapshot(conn, session)
        existing = conn.execute(
            f"SELECT {key_column} AS item_key,allocated_seconds FROM {table} WHERE session_id=?",
            (session_id,),
        ).fetchall()
        current = {row["item_key"]: row["allocated_seconds"] for row in existing}
        desired = {item["key"]: item["allocated_seconds"] for item in allocation}
        if current != desired:
            for key, seconds in desired.items():
                conn.execute(
                    f"UPDATE {table} SET allocated_seconds=? WHERE session_id=? AND {key_column}=?",
                    (seconds, session_id, key),
                )
            changed = True
    if changed:
        conn.execute(
            "UPDATE study_sessions SET time_split_version=time_split_version+1 WHERE id=?",
            (session_id,),
        )
    return session_detail(conn, session_id)


def session_detail(conn, session_id):
    from .sessions import detail

    return detail(conn, session_id)
