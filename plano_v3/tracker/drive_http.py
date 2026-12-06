"""Rotas locais para consultar e controlar a sincronização com Google Drive."""

from flask import Blueprint, current_app, jsonify

from .drive_sync import _load_creds, backup_info, is_authorized, revoke

api = Blueprint("drive", __name__, url_prefix="/api/drive")


@api.get("/status")
def status():
    sync = current_app.config.get("DRIVE_SYNC")
    sync_status = sync.status if sync else {
        "authorized": is_authorized(),
        "last_ok": None,
        "last_error": None,
        "interval_m": 15,
    }
    authorized = sync_status["authorized"]
    try:
        drive_file = backup_info() if authorized else None
        drive_error = None
    except Exception:
        current_app.logger.exception("Falha ao consultar metadados do Google Drive")
        drive_file = None
        drive_error = "Não foi possível consultar o Drive agora. Tente novamente mais tarde."
    return jsonify(
        authorized=authorized,
        last_ok=sync_status["last_ok"],
        last_error=sync_status["last_error"],
        interval_m=sync_status["interval_m"],
        drive_file=drive_file,
        drive_error=drive_error,
    )


@api.post("/authorize")
def authorize():
    """Executa OAuth explícito e inicia a sincronização periódica."""
    try:
        _load_creds(interactive=True)
        sync = current_app.config.get("DRIVE_SYNC")
        if sync:
            sync.start()
        return jsonify(ok=True, authorized=True)
    except Exception as error:
        current_app.logger.exception("Falha ao conectar uma conta Google ao Plano")
        message = str(error).strip() or "Não foi possível conectar ao Google Drive."
        return jsonify(ok=False, error=message), 503


@api.post("/sync")
def sync_now():
    """Executa um backup imediato no Drive."""
    if not is_authorized():
        return jsonify(ok=False, error="Conecte o Google Drive antes de sincronizar."), 403

    sync = current_app.config.get("DRIVE_SYNC")
    if sync is None:
        return jsonify(ok=False, error="O serviço de sincronização não está disponível."), 503

    try:
        result = sync.sync_now()
        return jsonify(ok=True, result=result)
    except Exception as error:
        current_app.logger.exception("Falha ao sincronizar o banco com Google Drive")
        message = str(error).strip() or "Não foi possível enviar o backup ao Google Drive."
        return jsonify(ok=False, error=message), 502


@api.post("/revoke")
def revoke_access():
    """Desconecta neste computador removendo o token local."""
    sync = current_app.config.get("DRIVE_SYNC")
    if sync:
        sync.stop()
    revoke()
    return jsonify(ok=True, authorized=False)
