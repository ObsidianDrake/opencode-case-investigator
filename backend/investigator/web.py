import logging
import sys
import time
from pathlib import Path

from flask import Blueprint, abort, g, jsonify, request, send_from_directory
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
    return send_from_directory(ASSETS, "index.html")


@bp.get("/monitor")
def monitor_page():
    if not g.user["admin"]:
        abort(403)
    return home()


@bp.route("/assets/<name>")
def asset(name):
    return send_from_directory(ASSETS / "assets", name)
