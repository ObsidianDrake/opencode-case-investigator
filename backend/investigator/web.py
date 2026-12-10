import logging
import sys
import time
from pathlib import Path

from flask import Blueprint, g, jsonify, redirect, request, send_from_directory, url_for
from markupsafe import escape
from werkzeug.exceptions import HTTPException

from .workspace.evidence import WorkspaceError

logger = logging.getLogger(__name__)
bp = Blueprint("web", __name__)
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "frontend" / "dist"


@bp.after_app_request
def private_response(response):
    route_name = request.url_rule.rule if request.url_rule else "<unmatched>"
    diagnostic = ""
    if response.status_code >= 500 and hasattr(g, "case_stage"):
        diagnostic = " site=%s stage=%s reason=%s" % (g.case_site, g.case_stage, g.get("log_reason") or "unknown")
    logger.log(logging.ERROR if response.status_code >= 500 else logging.INFO,
               "HTTP %s %s status=%d elapsed=%.3fs%s", request.method, route_name,
               response.status_code, time.monotonic() - g.started, diagnostic)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'"
    return response


@bp.app_errorhandler(WorkspaceError)
@bp.app_errorhandler(HTTPException)
def error(err):
    g.log_reason = getattr(err, "log_reason", None)
    return jsonify(error=err.description), err.code


@bp.route("/")
def home():
    if request.args.get("view") == "settings":
        return redirect(url_for("web.settings_section", section="program-catalog"))
    return send_from_directory(ASSETS, "index.html")


@bp.get("/monitor")
def legacy_monitor():
    return redirect(url_for("web.settings_section", section="monitor"))


@bp.get("/setting", strict_slashes=False)
def settings_page():
    return redirect(url_for("web.settings_section", section="program-catalog"))


@bp.get('/setting/<any("program-catalog","model-agent",skills,monitor):section>')
def settings_section(section):
    html = (ASSETS / "index.html").read_text(encoding="utf-8")
    base = escape(url_for("web.home"))
    return html.replace("<head>", f'<head><base href="{base}">', 1)


@bp.route("/assets/<name>")
def asset(name):
    return send_from_directory(ASSETS / "assets", name)
