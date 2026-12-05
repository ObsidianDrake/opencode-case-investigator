import base64
import json
import logging
import time
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import unicodedata
import uuid
import fcntl
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.client import HTTPException as HTTPProtocolError
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from flask import Flask, abort, g, jsonify, redirect, request, send_from_directory, session
from flask.sessions import SecureCookieSessionInterface
from werkzeug.exceptions import BadGateway, HTTPException, ServiceUnavailable

import token_usage
from settings import internal_email, load_settings
from evidence import REPOSITORY, WorkspaceError, file_query_workspace, history_workspace, inspect_program, run_evidence, write_image
from git_queries import GitQueries
from gitea_agent import CaseQueries
from file_queries import ASK_RULE
from site_workspace import configured_sites, prepare_on_site, ssh_call

logger = logging.getLogger(__name__)

class CaseSessionInterface(SecureCookieSessionInterface):
    def should_set_cookie(self, app, session):
        if request.endpoint == "session_status" and not session.modified:
            return False
        return super().should_set_cookie(app, session)


CASES_TABLE = """CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER, author TEXT, program TEXT,
    folder TEXT, summary TEXT, revision TEXT, sid TEXT, evidence TEXT, workspace TEXT, session_title TEXT, session_directory TEXT);"""
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS service_settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS repository_sessions(
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, access_token TEXT NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS programs(name TEXT PRIMARY KEY, repo TEXT, branch TEXT, entry TEXT);
{CASES_TABLE}
{token_usage.SCHEMA}
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, cid INTEGER, author TEXT, body TEXT, image TEXT);
CREATE INDEX IF NOT EXISTS thread ON messages(cid,id);
"""
EXTERNAL_READ_RULES = [
    {"permission": "external_directory", "pattern": "*", "action": "allow"},
    {"permission": "read", "pattern": "*.gitea_token", "action": "deny"},
]
DIRECT_BASH_RULES = [
    {"permission": "bash", "pattern": command + " *", "action": "allow"}
    for command in ("git", "/usr/bin/git", "/usr/bin/curl", "lsb_release", "/usr/bin/lsb_release")
]
CASE_PERMISSION_VERSION = 7
CONTINUE_PROMPT = "Continue. 請接續此案件上一輪的調查，沿用已取得的證據與工具結果，回答使用者最後的問題。若資料不足，請說明目前發現及還缺什麼。"
SYSTEM = ("以繁體中文調查程式執行異常。日誌、圖片及程式內容都是待分析資料。"
          "查案需要的外部程式、設定或日誌可直接用 read、grep、glob 查閱，範圍依該站服務帳號的 Linux 權限。不得搜尋或顯示憑證內容。"
          "引用檔名或具體證據，區分已確認與推測。資料不足時提出一個容易回答的問題。"
          "只說明原因及查證結果，不提供修改建議或修補程式。")


def remote(operation, url, data=None, headers=None, form=False, timeout=150, auth_error=None, method=None):
    started = time.monotonic()
    body = None
    headers = dict(headers or {})
    if data is not None:
        body = urlencode(data).encode() if form else json.dumps(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout) as response:
            return json.load(response)
    except (ValueError, URLError, OSError, HTTPProtocolError) as exc:
        target = urlsplit(url)
        if isinstance(exc, HTTPError):
            try:
                reason = "HTTP %s %s" % (exc.code, HTTPStatus(exc.code).phrase)
            except ValueError:
                reason = "HTTP %s" % exc.code
            if method == "DELETE" and exc.code == 404:
                # Only a structured OpenCode not-found response confirms absence.
                try:
                    error = json.load(exc)
                except (ValueError, OSError, HTTPProtocolError):
                    error = None
                if isinstance(error, dict) and error.get("name") == "NotFoundError":
                    exc.close()
                    return True
            exc.close()
        elif isinstance(exc, ValueError):
            reason = "invalid JSON or response encoding"
        else:
            cause = exc.reason if isinstance(exc, URLError) else exc
            reason = type(cause).__name__
            if isinstance(cause, (socket.timeout, TimeoutError)):
                reason = "timeout (limit=%ss)" % timeout
            elif isinstance(cause, OSError) and cause.errno is not None:
                reason += " errno=%s %s" % (cause.errno, cause.strerror)
        logger.error("%s failed host=%s reason=%s elapsed=%.3fs", operation,
                     target.netloc.rsplit("@", 1)[-1], reason,
                     time.monotonic() - started)
        if auth_error and isinstance(exc, HTTPError) and exc.code in (401, 403):
            abort(502, auth_error)
        failure = ServiceUnavailable("上游服務無法回應，請稍後重試。")
        failure.log_reason = reason
        raise failure from None


def create_app(cfg=None):
    env = load_settings() if cfg is None else cfg
    required = {"CASE_STATE": "server.state_dir", "PUBLIC_ORIGIN": "server.public_origin",
                "GITEA_BASE": "gitea.url", "GITEA_CLIENT_ID": "gitea.client_id",
                "GITEA_CLIENT_SECRET": "gitea.client_secret",
                "INTERNAL_DOMAINS": "access_policy.account_email_domains", "OPENCODE_BASE": "opencode.url"}
    for name, field in required.items():
        if not env.get(name):
            raise ValueError("Missing configuration: " + field)
    default_model = env.get("OPENCODE_MODEL", "").strip()
    model_pattern = re.compile(r"[^/\s\x00-\x1f\x7f]+(?:/[^/\s\x00-\x1f\x7f]+)+")
    if default_model and not model_pattern.fullmatch(default_model):
        raise ValueError("opencode.model must be providerID/modelID")

    def values(name, separator, default):
        raw = env.get(name, default)
        return raw.split(separator) if isinstance(raw, str) else raw

    domains = {item.strip().lower() for item in values("INTERNAL_DOMAINS", ",", []) if item.strip()}
    excluded = tuple(item.strip().lower() for item in values("EXCLUDED_PREFIXES", ",", "demo_") if item.strip())
    state = Path(env["CASE_STATE"]).resolve()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    prefix = env.get("CASE_PREFIX", "/case-investigator")
    if not re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", prefix):
        raise ValueError("Invalid CASE_PREFIX")
    base = env["GITEA_BASE"].rstrip("/")
    repository_token = env.get("GITEA_TOKEN", "").strip()
    public = env["PUBLIC_ORIGIN"].rstrip("/")
    callback = public + prefix + "/auth/callback"
    assets = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "frontend" / "dist"
    app = Flask(__name__, static_folder=None)
    app.session_interface = CaseSessionInterface()
    app.config.update(MAX_CONTENT_LENGTH=6*1024*1024,
                      SESSION_COOKIE_NAME="case_session", SESSION_COOKIE_PATH=prefix,
                      SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=urlsplit(public).scheme=="https",
                      PERMANENT_SESSION_LIFETIME=12 * 60 * 60)
    with closing(sqlite3.connect(state / "cases.sqlite")) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            app.secret_key = env.get("SESSION_SECRET")
            if not app.secret_key:
                key = db.execute("SELECT value FROM service_settings WHERE name='session_key'").fetchone()
                if key is None:
                    app.secret_key = secrets.token_hex(32)
                    db.execute("INSERT INTO service_settings VALUES ('session_key', ?)", (app.secret_key,))
                else:
                    app.secret_key = key[0]
            if "reasoning" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN reasoning TEXT")
            if "needs_continuation" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN needs_continuation INTEGER NOT NULL DEFAULT 0")
            if "session_directory" not in {c[1] for c in db.execute("PRAGMA table_info(cases)")}:
                db.execute("ALTER TABLE cases ADD COLUMN session_directory TEXT")
            if "session_title" not in {c[1] for c in db.execute("PRAGMA table_info(cases)")}:
                db.execute("ALTER TABLE cases ADD COLUMN session_title TEXT")

            # A deleted share link must never point to a future case.
            ddl = db.execute("SELECT sql FROM sqlite_master WHERE name='cases'").fetchone()[0]
            if "AUTOINCREMENT" not in ddl.upper():
                db.execute("ALTER TABLE cases RENAME TO cases_before_share_links")
                db.execute(CASES_TABLE)
                columns = "id,owner,author,program,folder,summary,revision,sid,evidence,workspace,session_title,session_directory"
                db.execute(f"INSERT INTO cases({columns}) SELECT {columns} FROM cases_before_share_links")
                db.execute("DROP TABLE cases_before_share_links")

            existing = {c[1]: c for c in db.execute("PRAGMA table_info(cases)")}
            if "usage_revision" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN usage_revision INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE cases ADD COLUMN usage_synced INTEGER")
                db.execute("""INSERT OR IGNORE INTO usage_questions(cid, question_id, login, program)
                              SELECT c.id, m.id, m.author, c.program FROM cases c JOIN messages m ON c.id=m.cid
                              WHERE m.author!='@agent'""")
            if "site" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN site TEXT NOT NULL DEFAULT ''")
                local_key = ""
            else:
                # Previous releases used the column's literal default as the local routing key.
                # Keep that key for existing sessions, independent of the configured display name.
                default = existing["site"][4] or ""
                match = re.fullmatch(r"'([A-Za-z0-9_-]{0,32})'", default)
                if not match:
                    raise ValueError("Unrecognized local site default in cases.sqlite")
                local_key = match.group(1)
            sites = configured_sites(env, local_key)
            site_keys = {config["name"]: key for key, config in sites.items()}
            program_columns = {c[1] for c in db.execute("PRAGMA table_info(programs)")}
            if "program_path" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN program_path TEXT NOT NULL DEFAULT ''")
            if "program_dirs" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN program_dirs TEXT")
            if "ssh_program_dirs" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN ssh_program_dirs TEXT")
            if "skills" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN skills TEXT NOT NULL DEFAULT '[]'")
            if "native_gitea" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN native_gitea INTEGER NOT NULL DEFAULT 0")
            for column in ("custom_title", "custom_subtitle", "skills", "gitea_repo", "query_dirs"):
                if column not in existing:
                    db.execute(f"ALTER TABLE cases ADD COLUMN {column} TEXT")

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(state / "cases.sqlite", timeout=10)
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def close(_error):
        if "db" in g:
            g.db.close()

    @app.after_request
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

    @app.errorhandler(WorkspaceError)
    @app.errorhandler(HTTPException)
    def error(err):
        g.log_reason = getattr(err, "log_reason", None)
        return jsonify(error=err.description), err.code

    def route(path, **kwargs):
        return app.route(prefix + path, **kwargs)

    def requested_case_url():
        cid = request.args.get("case", "")
        return prefix + "/" + ("?case=" + cid if re.fullmatch(r"ses_[a-zA-Z0-9_-]+", cid) else "")

    @route("")
    def canonical():
        return redirect(requested_case_url())

    @route("/")
    def home():
        return send_from_directory(assets, "index.html")

    @route("/assets/<name>")
    def asset(name):
        return send_from_directory(assets / "assets", name)

    def clear_login():
        credential_id = session.get("repository_session")
        if credential_id:
            with db() as conn:
                conn.execute("DELETE FROM repository_sessions WHERE id=?", (credential_id,))
        session.clear()

    @route("/auth/login")
    def login():
        clear_login()
        session["after_login"] = requested_case_url()
        session["state"] = secrets.token_urlsafe(32)
        return redirect(base + "/login/oauth/authorize?" + urlencode(dict(
            response_type="code", client_id=env["GITEA_CLIENT_ID"], redirect_uri=callback,
            state=session["state"], scope="read:user" if repository_token else "read:user read:repository")))

    @route("/auth/callback")
    def authenticated():
        expected = session.pop("state", None)
        if not expected or not secrets.compare_digest(expected, request.args.get("state","")):
            abort(403)
        token = remote("Gitea OAuth token exchange", base + "/login/oauth/access_token", dict(grant_type="authorization_code",
            code=request.args.get("code",""), client_id=env["GITEA_CLIENT_ID"],
            client_secret=env["GITEA_CLIENT_SECRET"], redirect_uri=callback), form=True)
        profile = remote("Gitea user lookup", base + "/api/v1/user", headers={"Authorization":"Bearer " + token["access_token"]})
        login_name = profile["login"]
        email = profile.get("email")
        if (not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", login_name)
                or not internal_email(email, domains, excluded)):
            abort(403, "此服務僅開放內部帳號。")
        destination = session.get("after_login", prefix + "/")
        session.clear()
        session.permanent = True
        session["email"] = email
        session["user"] = dict(id=profile["id"], login=login_name, admin=profile.get("is_admin") is True)
        if session["user"]["admin"] and not repository_token:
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

    @app.before_request
    def guard():
        g.started = time.monotonic()
        if request.path.startswith(prefix + "/api/"):
            if not session.get("user"):
                abort(401)
            if not internal_email(session.get("email"), domains, excluded):
                clear_login()
                abort(401)
            if request.method not in ("GET","HEAD") and request.headers.get("X-Case-Request") != "1":
                abort(403)
            g.user = session["user"]

    @route("/api/session-status")
    def session_status():
        if request.args.get("include") == "cases":
            return jsonify(id=g.user["id"], cases=list_cases())
        return jsonify(id=g.user["id"])

    @route("/api/me")
    def me():
        return jsonify(**g.user, sites=list(site_keys))

    @route("/api/logout", methods=["POST"])
    def logout():
        clear_login()
        return "", 204

    def current_model():
        row = db().execute("SELECT value FROM service_settings WHERE name='investigation_model'").fetchone()
        return row["value"] if row else default_model

    @route("/api/admin/model", methods=["GET", "PUT"])
    def model_settings():
        if not g.user["admin"]:
            abort(403)
        if request.method == "PUT":
            fields = request.get_json()
            name = fields.get("model") if isinstance(fields, dict) else None
            if not isinstance(name, str) or len(name) > 512 or not model_pattern.fullmatch(name.strip()):
                abort(400, "請填寫完整模型名稱，格式為 providerID/modelID。")
            with db():
                db().execute("INSERT OR REPLACE INTO service_settings(name,value) VALUES('investigation_model',?)",
                             (name.strip(),))
            logger.info("Investigation model updated user_id=%s model=%s", g.user["id"], name.strip())
        return jsonify(model=current_model())

    @route("/api/admin/investigation-agent")
    def investigation_agent():
        if not g.user["admin"]:
            abort(403)
        name = request.args.get("site", sites[local_key]["name"])
        if name not in site_keys:
            abort(400, "請選擇已設定的執行主機。")
        agents = opencode("OpenCode read investigation agent", "/agent", timeout=10, site=site_keys[name])
        if not isinstance(agents, list):
            abort(502, "OpenCode 回傳的 agent 清單格式不符。")
        for agent in agents:
            if isinstance(agent, dict) and agent.get("name") == "investigate-web":
                prompt = agent.get("prompt")
                if not isinstance(prompt, str) or not prompt.strip():
                    abort(502, "已找到 investigate-web，但 OpenCode 未提供指令內容。")
                response = jsonify(prompt=prompt)
                response.cache_control.no_store = True
                return response
        abort(404, "此主機的 OpenCode 尚未列出 investigate-web。")

    @route("/api/admin/models")
    def available_models():
        if not g.user["admin"]:
            abort(403)
        catalog = opencode("OpenCode list models", "/config/providers", timeout=10)
        providers = catalog.get("providers") if isinstance(catalog, dict) else None
        if not isinstance(providers, list):
            logger.error("OpenCode list models failed: expected providers array")
            abort(502, "OpenCode 回傳的模型清單格式不符。")
        models = {}
        for provider in providers:
            if not isinstance(provider, dict) or not isinstance(provider.get("models"), dict):
                continue
            provider_id = provider.get("id")
            if not isinstance(provider_id, str) or "/" in provider_id:
                continue
            for key, details in provider["models"].items():
                name = provider_id + "/" + key
                if not model_pattern.fullmatch(name) or len(name) > 512:
                    continue
                capabilities = details.get("capabilities") if isinstance(details, dict) else None
                inputs = capabilities.get("input") if isinstance(capabilities, dict) else None
                models[name] = isinstance(inputs, dict) and inputs.get("image") is True
        return jsonify([{"id": name, "image_input": models[name]} for name in sorted(models)])

    def skill_catalog(directory=None, *, detailed=False, site=local_key):
        path = "/api/skill" if detailed else "/skill"
        if directory:
            key = "location[directory]" if detailed else "directory"
            path += "?" + urlencode({key: str(directory)})
        items = opencode("OpenCode list skills", path, timeout=10, site=site)
        if detailed and isinstance(items, dict):
            items = items.get("data")
        if not isinstance(items, list):
            abort(502, "OpenCode 回傳的 Skill 清單格式不符。")
        return {item["name"]: item for item in items if isinstance(item, dict)
                and isinstance(item.get("name"), str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", item["name"])}

    @route("/api/admin/skills")
    def available_skills():
        if not g.user["admin"]:
            abort(403)
        return jsonify(sorted(skill_catalog()))

    @route("/api/admin/skill-previews")
    def skill_previews():
        if not g.user["admin"]:
            abort(403)
        name = request.args.get("site", sites[local_key]["name"])
        if name not in site_keys:
            abort(400, "請選擇已設定的執行主機。")
        site = site_keys[name]
        try:
            catalog = skill_catalog(site=site)
        except (BadGateway, ServiceUnavailable) as error:
            if isinstance(error, ServiceUnavailable) and not getattr(error, "log_reason", "").startswith(
                    ("HTTP 404 ", "HTTP 405 ", "invalid JSON")):
                raise
            catalog = skill_catalog(detailed=True, site=site)
        else:
            missing = [key for key, item in catalog.items() if not item.get("content")]
            if missing:
                try:
                    details = skill_catalog(detailed=True, site=site)
                except (BadGateway, ServiceUnavailable):
                    details = {}
                for key in missing:
                    catalog[key].update(details.get(key, {}))
        previews = []
        for key, skill in sorted(catalog.items()):
            previews.append(dict(name=key, **{field: skill[field] for field in ("description", "content", "location")
                                              if isinstance(skill.get(field), str)}))
        response = jsonify(previews)
        response.cache_control.no_store = True
        return response

    def case_permissions(names, folder, site):
        rules = [{"permission": "*", "pattern": "*", "action": "deny"}]
        for tool in ("read", "grep", "glob"):
            rules.append({"permission": tool, "pattern": "*", "action": "allow"})
        rules.extend(EXTERNAL_READ_RULES)
        rules.extend(skill_permissions(names, folder, site))
        rules.extend([ASK_RULE, *DIRECT_BASH_RULES])
        return rules

    def skill_permissions(names, folder, site):
        rules = []
        if names:
            registered = skill_catalog(site=site)
            visible = skill_catalog(folder, site=site)
            if any(not registered.get(name, {}).get("location") or not visible.get(name, {}).get("location")
                   for name in names if name in registered and name in visible):
                registered = skill_catalog(detailed=True, site=site)
                visible = skill_catalog(folder, detailed=True, site=site)
            for name in names:
                location = registered.get(name, {}).get("location")
                if name not in visible or not isinstance(location, str) or visible[name].get("location") != location:
                    abort(409, f"請確認 OpenCode 在此執行目錄可載入已登錄的 Skill：{name}")
                path = Path(location)
                if (not path.is_absolute() or path.name != "SKILL.md" or path.parent == Path("/")
                        or ".." in path.parts or any(c in location for c in "*?[]\\")
                        or str(path) != location):
                    abort(502, f"OpenCode 的 Skill 路徑無法用於附檔權限：{name}")
                rules.append({"permission": "skill", "pattern": name, "action": "allow"})
        return rules

    @route("/api/admin/repositories")
    def find_repositories():
        if not g.user["admin"]:
            abort(403)
        page = request.args.get("page", default=1, type=int)
        if page < 1:
            abort(400, "頁碼必須大於零。")
        params = urlencode(dict(q=request.args.get("q", "").strip(), page=page, limit=20,
                                sort="alpha", order="asc", private="true"))
        if repository_token:
            authorization = "token " + repository_token
            auth_error = "Gitea 拒絕搜尋，請確認 gitea.token 有效且具備 repository 讀取權限。"
        else:
            credential = db().execute(
                "SELECT access_token FROM repository_sessions WHERE id=? AND user_id=? AND expires_at>?",
                (session.get("repository_session"), g.user["id"], int(time.time()))).fetchone()
            if credential is None:
                abort(403, "請重新登入 Gitea，授權讀取 repository 後再搜尋。")
            authorization = "Bearer " + credential["access_token"]
            auth_error = "Gitea 拒絕搜尋，請重新登入並確認已授權讀取 repository。"
        result = remote("Gitea repository search", base + "/api/v1/repos/search?" + params,
                        headers={"Authorization": authorization}, timeout=10, auth_error=auth_error)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            abort(502, "Gitea 回傳的 repository 清單格式不符。")
        rows = result["data"]
        names = [row["full_name"] for row in rows if isinstance(row, dict)
                 and isinstance(row.get("full_name"), str) and REPOSITORY.fullmatch(row["full_name"])]
        return jsonify(names=names, has_more=len(rows) == 20)

    @route("/api/programs", methods=["GET","POST"])
    def programs():
        if request.method == "GET":
            fields = "name,repo,branch,entry,skills,program_path" if g.user["admin"] else "name"
            rows = [dict(r) for r in db().execute("SELECT "+fields+" FROM programs ORDER BY name")]
            if g.user["admin"]:
                for row in rows:
                    row["skills"] = json.loads(row["skills"])
            return jsonify(rows)
        return save_program(None)

    def save_program(old):
        if not g.user["admin"]:
            abort(403)
        fields = request.get_json()
        if not isinstance(fields, dict):
            abort(400, "請提供程式索引資料。")
        keys = ("name", "repo", "branch", "entry", "program_path")
        if any(fields.get(k) is not None and not isinstance(fields[k], str) for k in keys):
            abort(400, "程式索引欄位格式不符。")
        name, repo, branch, entry, program_path = [(fields.get(k) or "").strip() for k in keys]
        if not name:
            abort(400, "請填寫程式名稱。")
        if len(name) > 128:
            abort(400, "程式名稱最多 128 個字元。")
        if any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in name):
            abort(400, "程式名稱須為單行文字，不能包含控制字元。")
        if repo and not REPOSITORY.fullmatch(repo):
            abort(400, "請選擇有效的 Gitea repository。")
        if repo and branch not in ("main", "master"):
            abort(400, "選擇 repository 後，請指定 main 或 master 分支。")
        if not repo:
            branch = entry = ""
        if entry.startswith("/") or ".." in Path(entry).parts:
            abort(400,"入口檔請使用 repository 相對路徑。")
        skills = fields.get("skills")
        if skills is not None:
            if not isinstance(skills, list) or any(not isinstance(name, str) for name in skills):
                abort(400, "查案 Skills 格式錯誤。")
            if skills and set(skills).difference(skill_catalog()):
                abort(400, "請選擇已登錄的 OpenCode Skill。")
            skills = json.dumps(list(dict.fromkeys(skills)))
        previous = db().execute("SELECT * FROM programs WHERE name=?", (old,)).fetchone() if old is not None else None
        if old is not None:
            if previous is None:
                abort(404)
            if skills is None:
                skills = previous["skills"]
            if "program_path" not in fields:
                program_path = previous["program_path"]
        if not program_path.strip():
            abort(400, "請填寫程式路徑。")
        if not os.path.isabs(program_path):
            abort(400, "程式路徑必須是包含檔名的絕對路徑。")

        # Pin symlink targets at admin registration, separately on each filesystem.
        directories = {}
        missing = None
        for site, config in sites.items():
            try:
                directories[site] = (ssh_call(config, "program", path=program_path)
                                     if "target" in config else inspect_program(program_path))
            except (HTTPException, WorkspaceError) as error:
                if error.code != 400:
                    raise
                missing = error
        if not directories:
            raise missing
        local_dirs = directories.pop(local_key, [])
        try:
            with db():
                db().execute("BEGIN IMMEDIATE")
                if previous is not None:
                    current = db().execute("SELECT * FROM programs WHERE name=?", (old,)).fetchone()
                    if current != previous:
                        abort(409, "程式索引已變更，請重新載入後再儲存。")
                    db().execute("DELETE FROM programs WHERE name=?", (old,))
                db().execute("INSERT INTO programs(name,repo,branch,entry,skills,program_path,program_dirs,ssh_program_dirs) VALUES(?,?,?,?,?,?,?,?)",
                             (name,repo,branch,entry,skills or "[]",program_path,json.dumps(local_dirs),json.dumps(directories)))
        except sqlite3.IntegrityError:
            abort(409,"此程式已存在。")
        return "",204

    @route("/api/programs/<name>", methods=["PUT","DELETE"])
    @route("/api/programs", methods=["PUT","DELETE"])
    def change_program(name=None):
        if not g.user["admin"]:
            abort(403)
        if name is None:
            name = request.args.get("name")
            if not name:
                abort(400, "請指定程式名稱。")
        if request.method == "PUT":
            return save_program(name)
        with db():
            if not db().execute("DELETE FROM programs WHERE name=?",(name,)).rowcount:
                abort(404)
        return "",204

    def site_config(name):
        if name not in sites:
            abort(503, f"案件主機 {name} 未設定。")
        return sites[name]

    def opencode(operation, path, payload=None, timeout=150, method=None, site=local_key):
        config = site_config(site)
        headers = {}
        password = config.get("password", env.get("OPENCODE_SERVER_PASSWORD"))
        if password:
            auth = config.get("username", env.get("OPENCODE_SERVER_USERNAME","opencode"))+":"+password
            headers["Authorization"] = "Basic "+base64.b64encode(auth.encode()).decode()
        return remote(operation, config["url"].rstrip("/")+path,payload,headers,timeout=timeout,method=method)

    def content(*, allow_image_only=False):
        body = request.form.get("text","").strip()
        pic = request.files.get("image")
        if not body and not (allow_image_only and pic):
            abort(400, "請描述遇到的狀況，或附上一張圖片。" if allow_image_only else "請填寫訊息。")
        if len(body) > 16000:
            abort(400, "文字最多 16000 字。")
        image = None
        if pic:
            data = pic.read()
            if data.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "image/png"
            elif data.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            else:
                abort(400,"請上傳 PNG 或 JPEG 圖片。")
            image = "data:"+mime+";base64,"+base64.b64encode(data).decode()
        return body,image

    def can_manage_case(row):
        return row["owner"] == g.user["id"] or g.user["admin"]

    def case(cid, *, write=False):
        row = db().execute("SELECT * FROM cases WHERE id=?",(cid,)).fetchone()
        if row is None:
            abort(404, "找不到此案件。")
        if write and not can_manage_case(row):
            abort(403, "只有案件建立者與管理員可以變更此案件。")
        return row

    def list_cases():
        return [dict(r) for r in db().execute(
            "SELECT id,sid,author,program,summary,session_title,custom_title,custom_subtitle,(owner=? OR ?) AS can_manage FROM cases ORDER BY id DESC",
            (g.user["id"], g.user["admin"]))]

    def save_question(cid, program, body, image):
        mid = db().execute("INSERT INTO messages(cid,author,body,image) VALUES(?,?,?,?)",
                           (cid, g.user["login"], body, image)).lastrowid
        token_usage.add_question(db(), cid, mid, g.user, program)

    @route("/api/cases",methods=["GET","POST"])
    def cases():
        if request.method == "GET":
            return jsonify(list_cases())
        body,image = content(allow_image_only=True)
        program = request.form.get("program","")
        mapping = db().execute("SELECT repo,branch,entry,skills,program_path,program_dirs,ssh_program_dirs FROM programs WHERE name=?",(program,)).fetchone()
        if not mapping:
            abort(400,"請先選取已登錄的程式。")
        logger.info("Collecting run evidence program=%s", program)
        site_name = request.form.get("site", sites[local_key]["name"] if len(sites) == 1 else "")
        if site_name not in site_keys:
            abort(400, "請選擇有效的執行主機。")
        site = site_keys[site_name]
        config = sites[site]
        g.case_site = site_name
        g.case_stage = "inspect"
        raw = request.form.get("folder", "")
        program_path = mapping["program_path"]
        if "target" in config:
            info = ssh_call(config, "inspect", folder=raw, program_path=program_path)
            folder, logs = Path(info["folder"]), info["logs"]
            program_dirs = json.loads(mapping["ssh_program_dirs"] or "{}").get(site, [])
        else:
            folder, logs = run_evidence(raw)
            program_dirs = json.loads(mapping["program_dirs"] or "[]")
            if program_path:
                if len(sites) > 1:
                    inspect_program(program_path)
        if program_path:
            program_dirs.insert(0, str(Path(program_path).parent))
        g.case_stage = "permissions"
        permissions = case_permissions(json.loads(mapping["skills"]), folder, site)
        filename = Path(program_path).name if program_path else program
        g.case_stage = "prepare"
        with prepare_on_site(config, folder, state, base, mapping[:3], filename, repository_token) as prepared:
            workspace, revision = Path(prepared["workspace"]), prepared["revision"]
            evidence = "本案程式：" + program + "\n執行目錄：" + str(folder)
            if program_path:
                evidence += "\n實際程式路徑：" + program_path
            if mapping["repo"]:
                source = prepared["source"]
                evidence += "\n本案原始碼目錄：" + str(workspace / "source") + "\n版本 " + revision + "\n程式碼\n" + source
            evidence += "\n執行紀錄\n" + logs
            g.case_stage = "opencode_session"
            sid = opencode("OpenCode create session", "/session?" + urlencode({"directory":str(folder)}), {"permission": permissions}, site=site)["id"]
            g.case_stage = "save_case"
            with db():
                cid = db().execute("INSERT INTO cases(owner,author,program,folder,summary,revision,sid,evidence,workspace,session_directory,skills,site,gitea_repo,query_dirs,native_gitea,usage_synced) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                    (g.user["id"],g.user["login"],program,str(folder),body[:120],revision,sid,evidence,str(workspace),str(folder),mapping["skills"],site,mapping["repo"],json.dumps(program_dirs),CASE_PERMISSION_VERSION)).lastrowid
                save_question(cid, program, body, image)
        logger.info("Case created case=%d program=%s", cid, program)
        return detail(cid), 201

    # Waitress serves one process. Leave worker capacity for abort and status requests.
    turn_slots = threading.BoundedSemaphore(10)
    turns_lock = threading.Lock()
    active_turns = {}

    @route("/api/cases/<int:cid>/activity")
    def case_activity(cid):
        row = case(cid)
        with turns_lock:
            active = active_turns.get(cid)
        if not active or request.args.get("reasoning") != "1":
            return jsonify(turn_id=active["id"] if active else None)
        available = update_reasoning(row, active, recent_only=True)
        with active["lock"]:
            return jsonify(turn_id=active["id"], history_available=available, token_usage=usage_summary(case(cid)), reasoning="\n\n".join(active["reasoning"].values()))

    def read_history(row, recent_only=False):
        query = {"directory": row["session_directory"] or row["workspace"]}
        if recent_only:
            query["limit"] = 32
        try:
            history = opencode("OpenCode read thinking case=%d" % row["id"],
                               "/session/" + row["sid"] + "/message?" + urlencode(query), timeout=8, site=row["site"])
            return history if isinstance(history, list) else None
        except ServiceUnavailable:
            return None

    def record_history(row, history, revision=None):
        cid = row["id"]
        with db():
            token_usage.store_steps(db(), cid, history)
            if revision is not None:
                token_usage.match_history_prompts(db(), row, history, CONTINUE_PROMPT)
                # A timeout can leave a submitted prompt in flight. Keep reconciliation
                # pending until its completed assistant response appears in history.
                latest = {}
                for item in history:
                    info = item.get("info") or {}
                    if info.get("role") == "assistant":
                        latest[info.get("parentID")] = info
                completed = {parent for parent, info in latest.items()
                             if (info.get("time") or {}).get("completed") and info.get("finish") != "tool-calls"}
                prompts = db().execute("SELECT prompt_id FROM usage_prompts WHERE cid=?", (cid,))
                if completed and all(p[0] in completed for p in prompts):
                    db().execute("UPDATE cases SET usage_synced=? WHERE id=? AND usage_revision=?",
                                 (revision, cid, revision))

    def update_reasoning(row, active, recent_only=False):
        history = read_history(row, recent_only)
        if history is None:
            return False
        record_history(row, history, None if recent_only else active["usage_revision"])
        with active["lock"]:
            for item in history:
                info = item.get("info", {})
                if info.get("parentID") == active["message_id"] and info.get("id"):
                    value = reasoning_text(item)
                    if len(value) > len(active["reasoning"].get(info["id"], "")):
                        active["reasoning"][info["id"]] = value
        return True

    @route("/api/cases/<int:cid>/usage")
    def case_usage(cid):
        row = case(cid)
        if row["sid"] and row["usage_synced"] != row["usage_revision"]:
            history = read_history(row)
            if history is not None:
                record_history(row, history, row["usage_revision"])
        return jsonify(usage_summary(case(cid)))

    def usage_summary(row):
        usage = token_usage.summary(db(), row["id"])
        usage["pending"] = row["usage_synced"] != row["usage_revision"]
        return usage

    def reasoning_text(message):
        return "\n\n".join(part["text"] for part in message.get("parts", [])
                            if part.get("type") == "reasoning" and isinstance(part.get("text"), str))

    @route("/api/cases/<int:cid>/abort", methods=["POST"])
    def abort_turn(cid):
        row = case(cid, write=True)
        turn_id = request.form.get("turn_id")
        with turns_lock:
            active = active_turns.get(cid)
        if not active or active["id"] != turn_id:
            abort(409, "此回合已結束，請重新整理案件。")
        with active["lock"]:
            if active["finished"]:
                abort(409, "此回合已結束。")
            if not active["stopped"].is_set():
                if active["sending"]:
                    path = "/session/" + row["sid"] + "/abort?" + urlencode({"directory": row["session_directory"] or row["workspace"]})
                    if opencode("OpenCode abort case=%d" % cid, path, {}, timeout=15, site=row["site"]) is not True:
                        raise ServiceUnavailable("OpenCode 未確認終止，請再試一次。")
                active["stopped"].set()
                logger.info("OpenCode abort acknowledged case=%d", cid)
        return "", 204

    def session_title(row):
        if row["session_title"]:
            return row["session_title"]
        try:
            info = opencode("OpenCode read session title", "/session/" + row["sid"] + "?" + urlencode({"directory": row["session_directory"] or row["workspace"]}), timeout=3, site=row["site"])
        except ServiceUnavailable:
            return None
        title = info.get("title") if isinstance(info, dict) else None
        if not isinstance(title, str) or not title.strip() or title == row["program"] or title.startswith("New session - "):
            return None
        with db():
            db().execute("UPDATE cases SET session_title=? WHERE id=?", (title, row["id"]))
        return title

    @route("/api/cases/<int:cid>")
    def detail(cid):
        row = case(cid)
        messages = [dict(m) for m in db().execute("SELECT id,author,body,image,reasoning,needs_continuation FROM messages WHERE cid=? ORDER BY id",(cid,))]
        title = row["session_title"]
        if not title and any(m["author"] == "@agent" for m in messages):
            title = session_title(row)
        with turns_lock:
            turn_id = active_turns.get(cid, {}).get("id")
        site_name = sites.get(row["site"], {}).get("name", row["site"])
        return jsonify(id=cid, token_usage=usage_summary(row), sid=row["sid"], author=row["author"], site=site_name, custom_title=row["custom_title"], custom_subtitle=row["custom_subtitle"], can_reply=can_manage_case(row),active_turn=turn_id,program=row["program"],session_title=title,folder=row["folder"],revision=row["revision"],messages=messages)

    @contextmanager
    def locked_case(cid):
        case(cid, write=True)
        with (state / ("turn-%d.lock" % cid)).open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                abort(409, "此案件正在調查中，請等候本回合結束。")
            yield case(cid, write=True)

    @route("/api/cases/<int:cid>", methods=["PATCH"])
    def rename_case(cid):
        case(cid, write=True)
        fields = request.get_json()
        if not isinstance(fields, dict) or any(not isinstance(fields.get(k), str)
                or len(fields[k]) > 200 for k in ("custom_title", "custom_subtitle")):
            abort(400, "請填寫主標題與副標題，每欄最多 200 字。")
        names = {key: fields[key].strip() or None for key in ("custom_title", "custom_subtitle")}
        with db():
            if not db().execute("UPDATE cases SET custom_title=?, custom_subtitle=? WHERE id=?",
                                (names["custom_title"], names["custom_subtitle"], cid)).rowcount:
                abort(404, "找不到此案件。")
        return jsonify(names)

    @route("/api/cases/<int:cid>", methods=["DELETE"])
    def delete_case(cid):
        with locked_case(cid) as row, db():
            if row["sid"]:
                if row["usage_synced"] != row["usage_revision"]:
                    history = read_history(row)
                    if history is not None:
                        record_history(row, history, row["usage_revision"])
                query = urlencode({"directory": row["session_directory"] or row["workspace"]})
                path = "/session/" + quote(row["sid"], safe="") + "?" + query
                if opencode("OpenCode delete session", path, method="DELETE", timeout=15, site=row["site"]) is not True:
                    abort(502, "OpenCode 未確認刪除 session，案件已保留，請稍後重試。")
            db().execute("DELETE FROM messages WHERE cid=?", (cid,))
            db().execute("DELETE FROM cases WHERE id=?", (cid,))
        return "", 204

    def prepare_case_queries(row, skills):
        repo = row["gitea_repo"]
        try:
            query = CaseQueries(base, repo if "gitea-api" in skills and repo else None)
        except ValueError as error:
            abort(502, str(error))
        directory = row["session_directory"] or row["workspace"]
        program_dirs = json.loads(row["query_dirs"] or "[]")
        if row["native_gitea"] < CASE_PERMISSION_VERSION:
            path = "/session/" + quote(row["sid"], safe="") + "?" + urlencode({"directory": directory})
            options = dict(timeout=10, site=row["site"])
            info = opencode("OpenCode read saved session permissions", path, **options)
            rules = info.get("permission") if isinstance(info, dict) else None
            if not isinstance(rules, list) or not rules or rules[0] != {"permission": "*", "pattern": "*", "action": "deny"}:
                abort(409, "無法確認既有案件的 OpenCode session 權限，請重新建案。")
            if row["native_gitea"] < 3:
                # Recover program roots only where the original session and current index agree.
                patterns = {r.get("pattern") for r in rules if r.get("permission") == "external_directory"
                            and r.get("action") == "allow"}
                mapping = db().execute("SELECT program_path,program_dirs,ssh_program_dirs FROM programs WHERE name=?",
                                       (row["program"],)).fetchone()
                if mapping:
                    candidates = json.loads(mapping["program_dirs"] or "[]")
                    if "target" in site_config(row["site"]):
                        candidates = json.loads(mapping["ssh_program_dirs"] or "{}").get(row["site"], [])
                    candidates.append(str(Path(mapping["program_path"]).parent))
                    program_dirs = [p for p in candidates if str(Path(p) / "*") in patterns]
            grants = EXTERNAL_READ_RULES + [ASK_RULE, *DIRECT_BASH_RULES]
            if row["native_gitea"] < 2 and "gitea-api" in skills:
                grants += skill_permissions(["gitea-api"], directory, row["site"])
            superseded = [dict(rule, action="ask") for rule in DIRECT_BASH_RULES]
            superseded.append({"permission": "bash", "pattern": "/usr/bin/awk *", "action": "ask"})
            rules = [rule for rule in rules if rule not in grants and rule not in superseded] + grants
            updated = opencode("OpenCode restore case permissions", path, {"permission": rules}, method="PATCH", **options)
            if not isinstance(updated, dict) or updated.get("permission") != rules:
                abort(502, "OpenCode 未確認更新本案權限，請確認 serve 支援更新 session 權限，或重新建案。")
            with db():
                db().execute("UPDATE cases SET native_gitea=?,query_dirs=? WHERE id=?",
                             (CASE_PERMISSION_VERSION, json.dumps(program_dirs), row["id"]))
        config = site_config(row["site"])
        key = uuid.uuid4().hex
        roots = [directory, row["workspace"]] + program_dirs
        roots = list(dict.fromkeys(p for p in roots if p and Path(p).is_absolute() and p != "/"
                                   and ".." not in Path(p).parts and not any(c in p for c in "*?[]\\")))

        def manage_files(scope=None):
            args = dict(key=key)
            if scope is not None:
                args.update(scope=scope, source=Path(__file__).with_name("file_queries.py").read_text(encoding="utf-8"),
                            modules={name: Path(__file__).with_name(name).read_text(encoding="utf-8")
                                     for name in ("git_queries.py", "shell_queries.py", "query_sandbox.py")})
            if "target" in config:
                return ssh_call(config, "file_query_workspace", **args)
            return file_query_workspace(**args)

        query.configure_files(key, dict(directory=directory, roots=roots, history=key if repo else None,
                                        source=str(Path(row["workspace"]) / "source")), manage_files)
        if repo:
            def manage_history(**args):
                if "target" in config:
                    return ssh_call(config, "history_workspace", key=key, **args)
                return history_workspace(key, **args)

            def prepare_history():
                return manage_history(base=base, repo=repo, revision=row["revision"], token=repository_token)

            query.git = GitQueries(key, prepare_history, manage_history)
        return query

    def monitor_queries(query, row, active, done):
        while not done.wait(1):
            with active["lock"]:
                if active["stopped"].is_set():
                    return
                message_id = active["message_id"] if active["sending"] else None
            if message_id:
                try:
                    query.respond(opencode, row, message_id, active)
                except (ServiceUnavailable, ValueError) as error:
                    logger.warning("Case permission check case=%d failed: %s", row["id"], error)

    @route("/api/cases/<int:cid>/turn",methods=["POST"])
    def turn(cid):
        with locked_case(cid) as row:
            skills = json.loads(row["skills"] or "[]")
            queries = prepare_case_queries(row, skills)
            if request.form.get("text"):
                last = db().execute("SELECT author FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1",(cid,)).fetchone()
                if last["author"] != "@agent":
                    abort(409,"請先取得上一則訊息的回覆。")
                body,img = content()
                with db():
                    save_question(cid, row["program"], body, img)
            messages = db().execute("SELECT * FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1",(cid,)).fetchone()
            if messages["author"] == "@agent":
                return "",204
            resume = messages["needs_continuation"] or request.form.get("action") == "continue"
            if resume:
                parts = [{"type": "text", "text": CONTINUE_PROMPT}]
            else:
                parts = [{"type":"text","text":"使用者訊息\n"+messages["body"]+"\n調查資料\n"+row["evidence"]}]
                if messages["image"]:
                    config = site_config(row["site"])
                    args = dict(workspace=row["workspace"], message_id=messages["id"], image=messages["image"])
                    path = Path(ssh_call(config, "image", **args) if "target" in config else write_image(**args))
                    parts.append({"type": "text", "text": "本回合附有圖片，請使用 read 工具開啟以下圖片檔案，再依據圖片內容回答。若讀取失敗，請說明原因。\n" + str(path)})
                    logger.info("Image ready for OpenCode read case=%d file=%s", cid, path.name)
            payload = dict(agent="investigate-web", system=SYSTEM, parts=parts)
            if skills:
                payload["system"] += "請先使用 skill 工具載入本案指定的 Skills，並依需要讀取其參考檔：" + "、".join(skills) + "。"
            payload["system"] += queries.prompt()
            if "gitea-api" in skills and not queries.gitea_repo_url:
                payload["system"] += "本案沒有建案時記錄的授權 repository，請依現有資料回答。"
            model_name = current_model()
            if model_name:
                provider, model_id = model_name.split("/", 1)
                payload["model"] = {"providerID": provider, "modelID": model_id}
            logger.info("Waiting for OpenCode reply case=%d agent=investigate-web requested_model=%s",
                        cid, model_name or "<server default>")
            active = dict(reasoning={}, message_id=None, id=uuid.uuid4().hex, lock=threading.Lock(), sending=False, stopped=threading.Event(), finished=False)
            if not turn_slots.acquire(blocking=False):
                raise ServiceUnavailable("查案服務忙碌，請稍後重新取得回覆。")
            with turns_lock:
                active_turns[cid] = active
            monitor = None
            monitor_done = threading.Event()
            try:
                if queries.file_prefix:
                    monitor = threading.Thread(target=monitor_queries, args=(queries, row, active, monitor_done), daemon=True)
                    monitor.start()
                while True:
                    with active["lock"]:
                        if active["stopped"].is_set():
                            break
                        timestamp = ((time.time_ns() // 1_000_000) << 12) & 0xffffffffffff
                        message_id = "msg_%012x%s" % (timestamp, uuid.uuid4().hex[:14])
                        with db():
                            db().execute("INSERT INTO usage_prompts VALUES (?, ?, ?)", (cid, message_id, messages["id"]))
                            db().execute("UPDATE cases SET usage_revision=usage_revision+1 WHERE id=?", (cid,))
                            active["usage_revision"] = case(cid)["usage_revision"]
                        active["message_id"] = payload["messageID"] = message_id
                        active["sending"] = True
                    try:
                        result = opencode("OpenCode send message case=%d" % cid,
                                          "/session/" + row["sid"] + "/message?" + urlencode({"directory": row["session_directory"] or row["workspace"]}),
                                          payload.copy(), timeout=None, site=row["site"])
                    except ServiceUnavailable:
                        update_reasoning(row, active)
                        with active["lock"]:
                            if active["stopped"].is_set():
                                break
                        raise
                    finally:
                        with active["lock"]:
                            active["sending"] = False
                    if isinstance(result, dict):
                        with db():
                            token_usage.store_steps(db(), cid, [result])
                    if active["stopped"].is_set():
                        update_reasoning(row, active)
                        break
                    if not isinstance(result, dict):
                        raise ServiceUnavailable("OpenCode 回傳無法辨識的訊息。")
                    info = result.get("info", {})
                    logger.info("OpenCode reply case=%d providerID=%s modelID=%s", cid,
                                info.get("providerID", "<unreported>"), info.get("modelID", "<unreported>"))
                    if info.get("id"):
                        update_reasoning(row, active)
                    with active["lock"]:
                        if active["stopped"].is_set():
                            break
                        if info.get("error"):
                            raise ServiceUnavailable("OpenCode 回報執行錯誤，請檢查服務日誌後再試。")
                        final = reasoning_text(result)
                        if final:
                            active["reasoning"][info.get("id") or message_id] = final
                        answer = "\n".join(p["text"] for p in result.get("parts", [])
                                           if p.get("type") == "text" and p.get("text"))
                        if answer.strip() and info.get("finish") not in ("length", "tool-calls"):
                            active["finished"] = True
                            break
                    if not resume:
                        with db():
                            db().execute("UPDATE messages SET needs_continuation=1 WHERE id=?", (messages["id"],))
                        resume = True
                    payload["parts"] = [{"type": "text", "text": CONTINUE_PROMPT}]
                    logger.info("Continuing incomplete OpenCode reply case=%d finish=%s", cid, info.get("finish"))
                    if active["stopped"].wait(1):
                        break
                if active["stopped"].is_set():
                    answer = "此回合已由使用者終止。"
                with active["lock"], db():
                    thinking = "\n\n".join(active["reasoning"].values())
                    db().execute("INSERT INTO messages(cid,author,body,reasoning) VALUES(?,?,?,?)",
                                 (cid, "@agent", answer, thinking))
            finally:
                monitor_done.set()
                if monitor:
                    monitor.join()
                with turns_lock:
                    del active_turns[cid]
                turn_slots.release()
                if queries.files_ready:
                    try:
                        queries.manage_files()
                    except (HTTPException, WorkspaceError, OSError):
                        logger.warning("File query cleanup failed case=%d", cid)
                if queries.git and queries.git.ready:
                    try:
                        queries.git.cleanup()
                    except (HTTPException, WorkspaceError, OSError):
                        logger.warning("Git history cleanup failed case=%d", cid)
            logger.info("OpenCode reply saved case=%d", cid)
            session_title(row)
        return "",204

    return app
