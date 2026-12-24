import re
import secrets
import time
from urllib.parse import urlencode

from flask import Blueprint, abort, g, jsonify, redirect, request, session
from flask.sessions import SecureCookieSessionInterface

from .. import upstream
from ..investigations.case_store import feedback_reminders, list_cases
from ..database import db
from ..runtime import runtime
from ..settings import internal_email

bp = Blueprint("auth", __name__)


class CaseSessionInterface(SecureCookieSessionInterface):
    def should_set_cookie(self, app, session):
        if request.endpoint in ("auth.session_status", "admin.offered_models") and not session.modified:
            return False
        return super().should_set_cookie(app, session)


def requested_case_url():
    cid = request.args.get("case", "")
    return runtime().prefix + "/" + ("?case=" + cid if re.fullmatch(r"ses_[a-zA-Z0-9_-]+", cid) else "")


@bp.route("")
def canonical():
    return redirect(requested_case_url())


def clear_login():
    credential_id = session.get("repository_session")
    if credential_id:
        with db() as conn:
            conn.execute("DELETE FROM repository_sessions WHERE id=?", (credential_id,))
    session.clear()


@bp.route("/auth/login")
def login():
    service = runtime()
    clear_login()
    session["after_login"] = requested_case_url()
    session["state"] = secrets.token_urlsafe(32)
    return redirect(service.base + "/login/oauth/authorize?" + urlencode(dict(
        response_type="code", client_id=service.env["GITEA_CLIENT_ID"], redirect_uri=service.callback,
        state=session["state"], scope="read:user" if service.repository_token else "read:user read:repository")))


@bp.route("/auth/callback")
def authenticated():
    service = runtime()
    expected = session.pop("state", None)
    if not expected or not secrets.compare_digest(expected, request.args.get("state","")):
        abort(403)
    token = upstream.remote("Gitea OAuth token exchange", service.base + "/login/oauth/access_token", dict(grant_type="authorization_code",
        code=request.args.get("code",""), client_id=service.env["GITEA_CLIENT_ID"],
        client_secret=service.env["GITEA_CLIENT_SECRET"], redirect_uri=service.callback), form=True)
    profile = upstream.remote("Gitea user lookup", service.base + "/api/v1/user", headers={"Authorization":"Bearer " + token["access_token"]})
    login_name = profile["login"]
    email = profile.get("email")
    if (not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", login_name)
            or not internal_email(email, service.domains, service.excluded)):
        abort(403, "此服務僅開放內部帳號。")
    destination = session.get("after_login", service.prefix + "/")
    session.clear()
    session.permanent = True
    session["email"] = email
    session["invite_feedback"] = True
    session["user"] = dict(id=profile["id"], login=login_name, admin=profile.get("is_admin") is True)
    if session["user"]["admin"] and not service.repository_token:
        now = int(time.time())
        lifetime = 60 * 60  # Maximum retention of a repository OAuth credential.
        expires_at = now + min(lifetime, int(token.get("expires_in", lifetime)))
        credential_id = secrets.token_urlsafe(32)
        with db() as conn:
            conn.execute("DELETE FROM repository_sessions WHERE expires_at <= ?", (now,))
            conn.execute("INSERT INTO repository_sessions(id, user_id, access_token, expires_at) VALUES (?, ?, ?, ?)",
                         (credential_id, profile["id"], token["access_token"], expires_at))
        session["repository_session"] = credential_id
    return redirect(destination)


@bp.before_app_request
def guard():
    service = runtime()
    g.started = time.monotonic()
    admin_page = request.endpoint in ("web.settings_page", "web.settings_section", "web.legacy_monitor")
    if request.path.startswith(service.prefix + "/api/") or admin_page:
        if session.get("user") and not internal_email(session.get("email"), service.domains, service.excluded):
            clear_login()
        if not session.get("user"):
            if admin_page:
                return redirect(service.prefix + "/")
            abort(401)
        if admin_page and not session["user"]["admin"]:
            abort(403)
        if request.method not in ("GET","HEAD") and request.headers.get("X-Case-Request") != "1":
            abort(403)
        g.user = session["user"]


@bp.route("/api/session-status")
def session_status():
    if request.args.get("include") == "cases":
        return jsonify(id=g.user["id"], cases=list_cases())
    return jsonify(id=g.user["id"])


@bp.route("/api/me")
def me():
    account = dict(**g.user, sites=list(runtime().site_keys))
    if request.args.get("include") == "feedback-reminders" and session.pop("invite_feedback", False):
        account["reminders"] = feedback_reminders()
    return jsonify(account)


@bp.route("/api/logout", methods=["POST"])
def logout():
    clear_login()
    return "", 204
