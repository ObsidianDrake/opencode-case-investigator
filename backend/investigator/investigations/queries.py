import json
import logging
import uuid
from pathlib import Path
from urllib.parse import quote, urlencode

from flask import abort
from werkzeug.exceptions import ServiceUnavailable

from ..database import db
from .policy import CASE_PERMISSION_VERSION, DIRECT_BASH_RULES, EXTERNAL_READ_RULES, skill_permissions
from ..runtime import runtime
from ..workspace import file_queries
from ..workspace.evidence import file_query_workspace, history_workspace
from ..workspace.file_queries import ASK_RULE
from ..workspace.git_queries import GitQueries
from ..workspace.gitea_agent import CaseQueries
from ..workspace.site_workspace import ssh_call

logger = logging.getLogger(__name__)


def prepare_case_queries(row, skills):
    service = runtime()
    repo = row["gitea_repo"]
    try:
        query = CaseQueries(service.base, repo if "gitea-api" in skills and repo else None)
    except ValueError as error:
        abort(502, str(error))
    directory = row["session_directory"] or row["workspace"]
    program_dirs = json.loads(row["query_dirs"] or "[]")
    if row["native_gitea"] < CASE_PERMISSION_VERSION:
        path = "/session/" + quote(row["sid"], safe="") + "?" + urlencode({"directory": directory})
        options = dict(timeout=10, site=row["site"])
        info = service.opencode("OpenCode read saved session permissions", path, **options)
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
                if "target" in service.site_config(row["site"]):
                    candidates = json.loads(mapping["ssh_program_dirs"] or "{}").get(row["site"], [])
                candidates.append(str(Path(mapping["program_path"]).parent))
                program_dirs = [p for p in candidates if str(Path(p) / "*") in patterns]
        grants = EXTERNAL_READ_RULES + [ASK_RULE, *DIRECT_BASH_RULES]
        if row["native_gitea"] < 2 and "gitea-api" in skills:
            grants += skill_permissions(["gitea-api"], directory, row["site"])
        superseded = [dict(rule, action="ask") for rule in DIRECT_BASH_RULES]
        superseded.append({"permission": "bash", "pattern": "/usr/bin/awk *", "action": "ask"})
        rules = [rule for rule in rules if rule not in grants and rule not in superseded] + grants
        updated = service.opencode("OpenCode restore case permissions", path, {"permission": rules}, method="PATCH", **options)
        if not isinstance(updated, dict) or updated.get("permission") != rules:
            abort(502, "OpenCode 未確認更新本案權限，請確認 serve 支援更新 session 權限，或重新建案。")
        with db():
            db().execute("UPDATE cases SET native_gitea=?,query_dirs=? WHERE id=?",
                         (CASE_PERMISSION_VERSION, json.dumps(program_dirs), row["id"]))
    config = service.site_config(row["site"])
    key = uuid.uuid4().hex
    roots = [directory, row["workspace"]] + program_dirs
    roots = list(dict.fromkeys(p for p in roots if p and Path(p).is_absolute() and p != "/"
                               and ".." not in Path(p).parts and not any(c in p for c in "*?[]\\")))

    def manage_files(scope=None):
        args = dict(key=key)
        if scope is not None:
            args.update(scope=scope, source=Path(file_queries.__file__).with_name("file_queries.py").read_text(encoding="utf-8"),
                        modules={name: Path(file_queries.__file__).with_name(name).read_text(encoding="utf-8")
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
            return manage_history(base=service.base, repo=repo, revision=row["revision"], token=service.repository_token)

        query.git = GitQueries(key, prepare_history, manage_history)
    return query


def monitor_queries(opencode, query, row, active, done):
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
