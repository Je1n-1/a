"""Plano V3 local: execute --init-db explicitamente antes de servir."""

import argparse
import json
import os
from pathlib import Path
from flask import Flask, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from tracker import db
from tracker.security import protect_request, protect_response
from tracker.http import api
from tracker.storage_http import api as storage_api
from tracker.objectives_http import api as objectives_api
from tracker.drive_sync import AutoSync
from tracker.drive_http import api as drive_api
from tracker.onboarding_http import api as onboarding_api
from tracker import onboarding as _onboarding

ROOT = Path(__file__).resolve().parent


def create_app(database_path=None, *, onboarding_config_path=None, onboarding_enabled=None):
    selected = database_path or os.environ.get("PLANO_V3_DATABASE_PATH")
    if not selected:
        raise RuntimeError(
            "Defina PLANO_V3_DATABASE_PATH ou passe --database com um caminho absoluto V3."
        )
    path = Path(selected).expanduser()
    if not path.is_absolute():
        raise RuntimeError("O caminho do banco V3 deve ser absoluto.")
    path = path.resolve()
    if not path.is_file():
        raise RuntimeError(
            f"Banco V3 não encontrado: {path}. Inicialize explicitamente com --init-db."
        )
    report = db.diagnostics(path)
    app = Flask(__name__)
    app.config.update(DATABASE_PATH=path, MAX_CONTENT_LENGTH=65 * 1024 * 1024)
    onboarding_path = Path(
        onboarding_config_path
        or os.environ.get("PLANO_V3_CONFIG_PATH")
        or ROOT / "config.local.json"
    ).expanduser().resolve()
    if onboarding_enabled is None:
        try:
            saved_config = json.loads(onboarding_path.read_text(encoding="utf-8-sig"))
            configured_db = Path(saved_config["database_path"]).expanduser().resolve()
            onboarding_enabled = configured_db == path
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            # Isolated factory apps (including tests) do not redirect or write
            # the user's config.local.json.
            onboarding_enabled = False
    app.config.update(
        ONBOARDING_CONFIG_PATH=onboarding_path,
        ONBOARDING_ENABLED=bool(onboarding_enabled),
    )
    _onboarding.set_config_path(onboarding_path)
    # The factory exposes the service to API routes, but background work is
    # started only by the production entry point (not by isolated test apps).
    app.config["DRIVE_SYNC"] = AutoSync(path, interval_minutes=15)
    app.register_blueprint(api)
    app.register_blueprint(storage_api)
    app.register_blueprint(objectives_api)
    app.register_blueprint(drive_api)
    app.register_blueprint(onboarding_api)
    app.after_request(protect_response)

    @app.before_request
    def local_requests():
        rejection = protect_request()
        if rejection is not None:
            return rejection
        if (
            request.endpoint != "storage.recover"
            and (request.content_length or 0) > 6 * 1024 * 1024
        ):
            raise RequestEntityTooLarge()
        if app.config["ONBOARDING_ENABLED"] and not _onboarding.is_done(onboarding_path):
            allowed = request.path.startswith(
                (
                    "/onboarding",
                    "/static",
                    "/api/onboarding",
                    "/api/drive",
                    "/api/diagnostics",
                )
            )
            if not allowed:
                return redirect("/onboarding")

    @app.context_processor
    def assets():
        def asset(name):
            return url_for("static", filename=name, v=(ROOT / "static" / name).stat().st_mtime_ns)

        return {"asset": asset}

    @app.get("/")
    @app.get("/focus")
    def today():
        return render_template(
            "today.html",
            page="today",
            title="Hoje",
            user_name=_onboarding.get_user_name(onboarding_path),
        )

    @app.get("/subjects")
    def subjects():
        return render_template("subjects.html", page="subjects", title="Disciplinas")

    @app.get("/projects")
    def projects():
        return redirect("/objectives", code=301)

    @app.get("/analytics")
    def analytics():
        return render_template("analytics.html", page="analytics", title="Análises")

    @app.get('/objectives')
    def objectives():
        return render_template('objectives.html', page='objectives', title='Plano')

    @app.get("/settings/drive")
    def settings_drive():
        return render_template("settings.html", page="settings", title="Google Drive")

    @app.get("/onboarding")
    @app.get("/onboarding/<int:step>")
    def onboarding_page(step: int = 1):
        if not app.config["ONBOARDING_ENABLED"] or _onboarding.is_done(onboarding_path):
            return redirect("/")
        step = max(1, min(step, 4))
        return render_template(
            "onboarding.html",
            page="onboarding",
            title="Bem-vindo",
            step=step,
            total=4,
            user_name=_onboarding.get_user_name(onboarding_path),
        )

    @app.errorhandler(413)
    def too_large(_):
        limit = 64 if request.endpoint == "storage.recover" else 5
        return jsonify(error=f"O envio excede o limite. Use um arquivo de até {limit} MB."), 413

    app.logger.info("Plano V3: schema=%s integrity=%s", report["schema"], report["integrity"])
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Plano V3 — registro de estudos local")
    parser.add_argument("--database", default=os.environ.get("PLANO_V3_DATABASE_PATH"))
    parser.add_argument(
        "--init-db", action="store_true", help="Inicializar/migrar explicitamente e sair"
    )
    parser.add_argument("--port", type=int, default=5054)
    args = parser.parse_args()
    if not args.database or not Path(args.database).is_absolute():
        parser.error("Informe --database com caminho absoluto, ou PLANO_V3_DATABASE_PATH.")
    if args.init_db:
        print("Migrations:", db.initialize(args.database))
        print("Banco:", Path(args.database).resolve())
    else:
        application = create_app(args.database)
        drive_sync = application.config["DRIVE_SYNC"]
        drive_sync.start()
        try:
            application.run(
                host="127.0.0.1", port=args.port, debug=False, use_reloader=False
            )
        finally:
            drive_sync.stop()
