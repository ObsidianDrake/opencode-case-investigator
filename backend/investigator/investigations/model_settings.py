import json

from flask import abort

from ..database import db
from ..runtime import runtime


def current_model(site):
    row = db().execute("SELECT model FROM site_models WHERE site=?", (site,)).fetchone()
    return row["model"] if row else runtime().default_model


def model_choices(site):
    """Read the default and its allowlist in the same SQLite snapshot."""
    row = db().execute("SELECT model, options FROM site_models WHERE site=?", (site,)).fetchone()
    default = row["model"] if row else runtime().default_model
    if row and row["options"]:
        return default, json.loads(row["options"]), True
    # Existing installations offer their sole configured model until edited.
    return default, [{"id": default, "description": ""}] if default else [], False


def choose_model(site, requested):
    default, options, configured = model_choices(site)
    if requested is None:
        # Legacy clients and sessions used the site's current model on each turn.
        return default if configured else None
    if not any(item["id"] == requested for item in options):
        abort(400, "此主機已不提供所選模型，請重新選擇。")
    return requested
