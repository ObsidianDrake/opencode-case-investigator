import json
import logging
from pathlib import Path
from urllib.parse import quote, urlencode

from flask import Blueprint, abort, g, jsonify, request

from ..investigations.case_store import (can_manage_case, case, content, list_cases, locked_case,
                                         original_question, save_question)
from ..database import db
from ..investigations.history import read_history, record_history, session_title, usage_summary
from ..investigations.model_settings import choose_model
from ..investigations.policy import CASE_PERMISSION_VERSION, case_permissions
from ..runtime import runtime
from ..investigations.turn_registry import turns
from ..workspace.evidence import inspect_program, run_evidence
from ..workspace.site_workspace import prepare_on_site, ssh_call

logger = logging.getLogger(__name__)
bp = Blueprint("cases", __name__)


@bp.route("/api/cases", methods=["GET", "POST"])
def cases():
    service = runtime()
    if request.method == "GET":
        return jsonify(list_cases())
    body, images = content(allow_image_only=True)
    program = request.form.get("program", "")
    site_name = request.form.get("site", service.sites[service.local_key]["name"] if len(service.sites) == 1 else "")
    if site_name not in service.site_keys:
        abort(400, "請選擇有效的執行主機。")
    site = service.site_keys[site_name]
    selected_model = choose_model(site, request.form.get("model"))
    return create_case(program, site, request.form.get("folder", ""), body, images, selected_model)


@bp.route("/api/cases/<int:cid>/reinvestigate", methods=["GET", "POST"])
def reinvestigate(cid):
    source = case(cid, write=True)
    site = source["site"]
    host = runtime().site_config(site)
    body, images, previous = original_question(source)
    if request.method == "GET":
        response = jsonify(program=source["program"], site=host["name"], folder=source["folder"],
                           text=body, images=images, model=previous)
        response.cache_control.no_store = True
        return response

    requested = request.form.get("model")
    if not requested or requested == previous:
        abort(400, "請選擇與原案不同的模型。")
    selected = choose_model(site, requested)
    # Only the choice comes from the browser. Re-read the original input and use
    # normal workspace, permission, session and usage setup for the new owner.
    return create_case(source["program"], site, source["folder"], body, images, selected, source)


def create_case(program, site, raw, body, images, selected_model, source_case=None):
    service = runtime()
    mapping = db().execute(
        """SELECT repo, branch, entry, skills, program_path, program_dirs, ssh_program_dirs
           FROM programs WHERE name=?""", (program,),
    ).fetchone()
    if not mapping:
        if source_case:
            abort(409, "原案的程式已不在程式索引中，請聯絡管理員。")
        abort(400, "請先選取已登錄的程式。")
    logger.info("Collecting run evidence program=%s", program)
    config = service.sites[site]
    g.case_site = config["name"]
    g.case_stage = "inspect"
    program_path = mapping["program_path"]
    if "target" in config:
        info = ssh_call(config, "inspect", folder=raw, program_path=program_path)
        folder, logs = Path(info["folder"]), info["logs"]
        program_dirs = json.loads(mapping["ssh_program_dirs"] or "{}").get(site, [])
    else:
        folder, logs = run_evidence(raw)
        program_dirs = json.loads(mapping["program_dirs"] or "[]")
        if program_path and len(service.sites) > 1:
            inspect_program(program_path)
    if program_path:
        program_dirs.insert(0, str(Path(program_path).parent))
    g.case_stage = "permissions"
    permissions = case_permissions(json.loads(mapping["skills"]), folder, site)
    filename = Path(program_path).name if program_path else program
    g.case_stage = "prepare"
    with prepare_on_site(config, service.state, service.base, mapping[:3], filename, service.repository_token) as prepared:
        workspace, revision = Path(prepared["workspace"]), prepared["revision"]
        evidence = "本案程式：" + program + "\n執行目錄：" + str(folder)
        if program_path:
            evidence += "\n實際程式路徑：" + program_path
        if mapping["repo"]:
            source = prepared["source"]
            evidence += "\n本案原始碼目錄：" + str(workspace / "source") + "\n版本 " + revision + "\n程式碼\n" + source
        evidence += "\n執行紀錄\n" + logs
        g.case_stage = "opencode_session"
        sid = service.opencode(
            "OpenCode create session", "/session?" + urlencode({"directory": str(folder)}),
            {"permission": permissions}, site=site,
        )["id"]
        g.case_stage = "save_case"
        with db() as conn:
            if source_case:
                conn.execute("BEGIN IMMEDIATE")
                if not sid or conn.execute("SELECT 1 FROM cases WHERE sid=?", (sid,)).fetchone():
                    abort(502, "OpenCode 未提供新的工作階段，原案已保留。")
            cid = conn.execute(
                """INSERT INTO cases(owner, author, program, folder, summary, revision, sid, evidence,
                                     workspace, session_directory, skills, site, gitea_repo, query_dirs,
                                     native_gitea, usage_synced, source_branch, source_entry, selected_model,
                                     parent_case_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,(SELECT id FROM cases WHERE id=?))""",
                (g.user["id"], g.user["login"], program, str(folder), body[:120], revision, sid, evidence,
                 str(workspace), str(folder), mapping["skills"], site, mapping["repo"], json.dumps(program_dirs),
                 CASE_PERMISSION_VERSION, mapping["branch"], mapping["entry"], selected_model,
                 source_case["id"] if source_case else None),
            ).lastrowid
            save_question(cid, program, body, images)
    logger.info("Case created case=%d program=%s", cid, program)
    return detail(cid), 201


@bp.route("/api/cases/<int:cid>")
def detail(cid):
    row = case(cid)
    registry = turns()
    with registry.lock:
        # Start the SQLite read snapshot while the turn identity is stable.
        active = registry.active.get(cid)
        records = db().execute(
            """SELECT m.id, m.author, m.body, m.image, i.image AS attachment, m.reasoning, m.needs_continuation,
                      COALESCE(m.answered_at, q.asked_at) AS created_at
               FROM messages m LEFT JOIN usage_questions q ON q.cid=m.cid AND q.question_id=m.id
               LEFT JOIN message_images i ON i.message_id=m.id
               WHERE m.cid=? ORDER BY m.id, i.position""", (cid,),
        )
    messages = []
    for record in records:
        if not messages or messages[-1]["id"] != record["id"]:
            message = dict(record)
            message.pop("attachment")
            messages.append(message)
        if record["attachment"]:
            message.setdefault("images", []).append(record["attachment"])
    # Preserve the original single-image response without sending the data twice.
    for message in messages:
        if len(message.get("images", [])) == 1:
            message["image"] = message.pop("images")[0]
    can_rate = row["owner"] == g.user["id"]
    rating = db().execute("SELECT outcome FROM case_feedback WHERE cid=?", (cid,)).fetchone()
    title = row["session_title"]
    if not title and any(m["author"] == "@agent" for m in messages):
        title = session_title(row)
    turn_id = active["id"] if active else None
    site_name = runtime().sites.get(row["site"], {}).get("name", row["site"])
    return jsonify(
        id=cid, sid=row["sid"], author=row["author"], program=row["program"], site=site_name, model=row["selected_model"],
        parent_case_id=row["parent_case_id"], folder=row["folder"], revision=row["revision"], session_title=title,
        custom_title=row["custom_title"], custom_subtitle=row["custom_subtitle"],
        can_reply=can_manage_case(row), active_turn=turn_id, token_usage=usage_summary(row),
        messages=messages, can_rate=can_rate, feedback=rating["outcome"] if rating else None,
    )


@bp.route("/api/cases/<int:cid>/feedback-reminder", methods=["PUT"])
def set_feedback_reminder(cid):
    if case(cid)["owner"] != g.user["id"]:
        abort(403, "只有案件建立者可以變更回饋提醒。")
    fields = request.get_json()
    if not isinstance(fields, dict) or not isinstance(fields.get("muted"), bool):
        abort(400, "請指定是否停止提醒。")
    with db() as conn:
        conn.execute("UPDATE cases SET feedback_muted=? WHERE id=?", (fields["muted"], cid))
    return "", 204


@bp.route("/api/cases/<int:cid>/feedback", methods=["PUT"])
def save_feedback(cid):
    with locked_case(cid) as row, db():
        if row["owner"] != g.user["id"]:
            abort(403, "只有案件建立者可以填寫成效回饋。")
        fields = request.get_json()
        if not isinstance(fields, dict) or "outcome" not in fields or fields["outcome"] not in (
                None, "resolved", "partial", "unresolved"):
            abort(400, "請選擇有效的回饋。")
        latest = db().execute("SELECT author FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        if not latest or latest["author"] != "@agent":
            abort(409, "請等候查案回覆後再填寫回饋。")
        outcome = fields["outcome"]
        if outcome is None:
            db().execute("DELETE FROM case_feedback WHERE cid=?", (cid,))
        else:
            db().execute("""INSERT INTO case_feedback(cid,user_id,outcome,updated_at) VALUES(?,?,?,strftime('%s','now'))
                            ON CONFLICT(cid) DO UPDATE SET outcome=excluded.outcome, updated_at=excluded.updated_at""",
                         (cid, g.user["id"], outcome))
    return jsonify(feedback=outcome)


@bp.route("/api/cases/<int:cid>", methods=["PATCH"])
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


@bp.route("/api/cases/<int:cid>", methods=["DELETE"])
def delete_case(cid):
    with locked_case(cid) as row, db():
        if row["sid"]:
            if row["usage_synced"] != row["usage_revision"]:
                history = read_history(row)
                if history is not None:
                    record_history(row, history, row["usage_revision"])
            query = urlencode({"directory": row["session_directory"] or row["workspace"]})
            path = "/session/" + quote(row["sid"], safe="") + "?" + query
            if runtime().opencode("OpenCode delete session", path, method="DELETE", timeout=15, site=row["site"]) is not True:
                abort(502, "OpenCode 未確認刪除 session，案件已保留，請稍後重試。")
        db().execute("DELETE FROM message_images WHERE message_id IN (SELECT id FROM messages WHERE cid=?)", (cid,))
        db().execute("DELETE FROM messages WHERE cid=?", (cid,))
        db().execute("UPDATE cases SET parent_case_id=NULL WHERE parent_case_id=?", (cid,))
        db().execute("DELETE FROM cases WHERE id=?", (cid,))
    return "", 204
