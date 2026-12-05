import json
import os
import sqlite3
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlencode

from flask import Blueprint, abort, g, jsonify, request, session
from werkzeug.exceptions import HTTPException

from .. import upstream
from ..database import db
from ..investigations.policy import skill_catalog
from ..runtime import runtime
from ..workspace.evidence import REPOSITORY, WorkspaceError, inspect_program
from ..workspace.site_workspace import ssh_call

bp = Blueprint("programs", __name__)


@bp.route("/api/admin/repositories")
def find_repositories():
    service = runtime()
    if not g.user["admin"]:
        abort(403)
    page = request.args.get("page", default=1, type=int)
    if page < 1:
        abort(400, "頁碼必須大於零。")
    params = urlencode(dict(q=request.args.get("q", "").strip(), page=page, limit=20,
                            sort="alpha", order="asc", private="true"))
    if service.repository_token:
        authorization = "token " + service.repository_token
        auth_error = "Gitea 拒絕搜尋，請確認 gitea.token 有效且具備 repository 讀取權限。"
    else:
        credential = db().execute(
            "SELECT access_token FROM repository_sessions WHERE id=? AND user_id=? AND expires_at>?",
            (session.get("repository_session"), g.user["id"], int(time.time()))).fetchone()
        if credential is None:
            abort(403, "請重新登入 Gitea，授權讀取 repository 後再搜尋。")
        authorization = "Bearer " + credential["access_token"]
        auth_error = "Gitea 拒絕搜尋，請重新登入並確認已授權讀取 repository。"
    result = upstream.remote("Gitea repository search", service.base + "/api/v1/repos/search?" + params,
                    headers={"Authorization": authorization}, timeout=10, auth_error=auth_error)
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        abort(502, "Gitea 回傳的 repository 清單格式不符。")
    rows = result["data"]
    names = [row["full_name"] for row in rows if isinstance(row, dict)
             and isinstance(row.get("full_name"), str) and REPOSITORY.fullmatch(row["full_name"])]
    return jsonify(names=names, has_more=len(rows) == 20)


@bp.route("/api/programs", methods=["GET","POST"])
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
    for site, config in runtime().sites.items():
        try:
            directories[site] = (ssh_call(config, "program", path=program_path)
                                 if "target" in config else inspect_program(program_path))
        except (HTTPException, WorkspaceError) as error:
            if error.code != 400:
                raise
            missing = error
    if not directories:
        raise missing
    local_dirs = directories.pop(runtime().local_key, [])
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


@bp.route("/api/programs/<name>", methods=["PUT","DELETE"])
@bp.route("/api/programs", methods=["PUT","DELETE"])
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
