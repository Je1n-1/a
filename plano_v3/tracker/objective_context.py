"""Validate and snapshot an optional objective stage/task session label."""
from .domain import DomainError


def resolve(conn, values):
    objective_id = values.get("objective_id")
    if objective_id is None:
        if any(values.get(field) is not None for field in (
            "objective_stage_key", "objective_task_key", "objective_task_keys"
        )):
            raise DomainError("Selecione um objetivo para vincular a etapa ou o afazer.")
        return None, None, None, None, None, None, []
    if type(objective_id) is not int:
        raise DomainError("objective_id deve ser um inteiro.")
    objective = conn.execute(
        "SELECT id,title,archived_at FROM objectives WHERE id=?", (objective_id,)
    ).fetchone()
    if not objective:
        raise DomainError("Objetivo não encontrado.", 404)
    if objective["archived_at"]:
        raise DomainError("Restaure o objetivo antes de usá-lo como contexto.")

    stage_key = values.get("objective_stage_key")
    raw_keys = values.get("objective_task_keys")
    if raw_keys is None:
        single = values.get("objective_task_key")
        raw_keys = [single] if single else []
    if not isinstance(raw_keys, list):
        raise DomainError("objective_task_keys deve ser uma lista.")
    if len(raw_keys) > 200:
        raise DomainError("Selecione no máximo 200 afazeres por sessão.")
    if any(not isinstance(key, str) or not key or len(key) > 80 for key in raw_keys):
        raise DomainError("Chave de afazer inválida.")
    if len(raw_keys) != len(set(raw_keys)):
        raise DomainError("Não repita o mesmo afazer na seleção.")

    stage = None
    if stage_key is not None:
        if not isinstance(stage_key, str) or not stage_key or len(stage_key) > 80:
            raise DomainError("Escolha uma etapa válida do objetivo.")
        stage = conn.execute(
            "SELECT stage_key,title FROM objective_stages WHERE objective_id=? AND stage_key=?",
            (objective_id, stage_key),
        ).fetchone()
        if not stage:
            raise DomainError("A etapa não pertence ao objetivo selecionado.")

    task_rows = []
    for task_key in raw_keys:
        if stage is None:
            raise DomainError("Escolha uma etapa antes de selecionar afazeres.")
        task = conn.execute(
            """SELECT t.task_key,t.title FROM objective_tasks t
            JOIN objective_stages s ON s.id=t.stage_id
            WHERE t.objective_id=? AND t.task_key=? AND s.stage_key=?""",
            (objective_id, task_key, stage_key),
        ).fetchone()
        if not task:
            raise DomainError(f"O afazer '{task_key}' não pertence à etapa selecionada.")
        task_rows.append({"task_key": task["task_key"], "task_title": task["title"]})
    first = task_rows[0] if task_rows else None
    return (
        objective["id"], objective["title"],
        stage["stage_key"] if stage else None, stage["title"] if stage else None,
        first["task_key"] if first else None, first["task_title"] if first else None,
        task_rows[1:],
    )
