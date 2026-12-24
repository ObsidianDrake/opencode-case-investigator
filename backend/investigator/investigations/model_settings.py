import json

from flask import abort

from ..database import db
from ..runtime import runtime


def current_model():
    row = db().execute("SELECT model FROM model_settings").fetchone()
    return row["model"] if row else runtime().default_model


def model_choices():
    """Read the default and its allowlist in the same SQLite snapshot."""
    row = db().execute("SELECT model, options FROM model_settings").fetchone()
    default = row["model"] if row else runtime().default_model
    if row and row["options"]:
        return default, json.loads(row["options"]), True
    # Existing installations offer their sole configured model until edited.
    return default, [{"id": default, "description": ""}] if default else [], False


def choose_model(requested):
    default, options, configured = model_choices()
    if requested is None:
        # Legacy clients without a saved list use the current default on each turn.
        return default if configured else None
    if not any(item["id"] == requested for item in options):
        abort(400, "所選模型已停用，請重新選擇。")
    return requested
