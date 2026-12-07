"""Rotas locais para salvar o nome e concluir o onboarding."""

from flask import Blueprint, current_app, jsonify, request

from . import onboarding

api = Blueprint("onboarding", __name__, url_prefix="/api/onboarding")


def _config_path():
    return current_app.config["ONBOARDING_CONFIG_PATH"]


@api.get("/status")
def status():
    enabled = current_app.config["ONBOARDING_ENABLED"]
    path = _config_path()
    return jsonify(
        done=not enabled or onboarding.is_done(path),
        user_name=onboarding.get_user_name(path),
    )


@api.post("/save-name")
def save_name():
    if not current_app.config["ONBOARDING_ENABLED"]:
        return jsonify(ok=False, error="O onboarding não está ativo neste app."), 404
    data = request.get_json(silent=True) or {}
    user_name = str(data.get("user_name", "")).strip()
    if not user_name:
        return jsonify(ok=False, error="Informe seu nome para continuar."), 400
    if len(user_name) > 80:
        return jsonify(ok=False, error="Nome muito longo (máximo 80 caracteres)."), 400
    try:
        onboarding.save_user_name(user_name, _config_path())
    except (OSError, ValueError, RuntimeError) as error:
        current_app.logger.exception("Não foi possível salvar o nome do onboarding")
        return jsonify(ok=False, error=str(error)), 500
    return jsonify(ok=True)


@api.post("/complete")
def complete():
    if not current_app.config["ONBOARDING_ENABLED"]:
        return jsonify(ok=False, error="O onboarding não está ativo neste app."), 404
    data = request.get_json(silent=True) or {}
    user_name = str(data.get("user_name", "")).strip()
    if len(user_name) > 80:
        return jsonify(ok=False, error="Nome muito longo (máximo 80 caracteres)."), 400
    try:
        onboarding.complete(user_name, _config_path())
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    except (OSError, RuntimeError) as error:
        current_app.logger.exception("Não foi possível concluir o onboarding")
        return jsonify(ok=False, error=str(error)), 500
    return jsonify(ok=True, redirect="/")
