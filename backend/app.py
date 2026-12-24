from urllib.parse import urlsplit

from flask import Flask

from investigator import web
from investigator.database import init_database
from investigator.routes import admin, auth, cases, monitor, programs, turns
from investigator.runtime import Runtime
from investigator.settings import load_settings
from investigator.investigations.model_probes import ModelProbes
from investigator.investigations.turn_registry import TurnRegistry


def create_app(cfg=None):
    config = Runtime(load_settings() if cfg is None else cfg)
    app = Flask(__name__, static_folder=None)
    app.extensions["investigator"] = config
    app.extensions["turns"] = TurnRegistry()
    app.extensions["model_probes"] = ModelProbes(config.env.get("MODEL_PROBES", {}))
    app.session_interface = auth.CaseSessionInterface()
    app.config.update(
        MAX_CONTENT_LENGTH=6 * 1024 * 1024,
        SESSION_COOKIE_NAME="case_session",
        SESSION_COOKIE_PATH=config.prefix,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=urlsplit(config.public).scheme == "https",
        PERMANENT_SESSION_LIFETIME=12 * 60 * 60,
    )
    init_database(app, config)
    for blueprint in (web.bp, auth.bp, admin.bp, monitor.bp, programs.bp, cases.bp, turns.bp):
        app.register_blueprint(blueprint, url_prefix=config.prefix)
    return app
