import json
import logging
from pathlib import Path
from urllib.parse import urlencode

from flask import Blueprint, abort, jsonify, request
from werkzeug.exceptions import ServiceUnavailable

from ..investigations.queries import prepare_case_queries
from ..investigations.case_store import case, content, locked_case, save_question
from ..database import db
from ..investigations.history import read_history, record_history, session_title, update_reasoning, usage_summary
from ..investigations.runner import investigate, save_reply
from ..runtime import runtime
from ..workspace.evidence import prepare_turn, run_folder_error, write_image
from ..workspace.site_workspace import ssh_call, workspace_root
from ..investigations.turn_registry import turns

logger = logging.getLogger(__name__)
bp = Blueprint("turns", __name__)


def check_run_folder(row):
    # Snapshot-era cases may have only the original session directory.
    folder = row["folder"] or row["session_directory"] or row["workspace"]
    try:
        site = runtime().site_config(row["site"])
        if "target" in site:
            reason = ssh_call(site, "run_folder_error", folder=folder)
        else:
            reason = run_folder_error(folder)
    except ServiceUnavailable:
        reason = "暫時無法連線至案件主機確認執行目錄，請稍後再試或聯絡管理員。"
    if reason:
        return jsonify(code="run_folder_unavailable", error=reason), 422
    return None


@bp.get("/api/cases/<int:cid>/run-folder")
def run_folder_status(cid):
    return check_run_folder(case(cid, write=True)) or ("", 204)


@bp.route("/api/cases/<int:cid>/activity")
def case_activity(cid):
    row = case(cid)
    active = turns().get(cid)
    status = {}
    if active and request.args.get("reasoning") == "1":
        available = not active["message_id"] or update_reasoning(row, active, recent_only=True)
        with active["lock"]:
            status = dict(stopping=active["stopped"].is_set(), finished=active["finished"],
                          history_available=available, token_usage=usage_summary(case(cid)),
                          reasoning="\n\n".join(active["reasoning"].values()))
    # Reading upstream history can outlive the turn that requested it.
    current = turns().get(cid)
    last, feedback = db().execute(
        """SELECT MAX(id), (SELECT outcome FROM case_feedback WHERE cid=?)
           FROM messages WHERE cid=?""", (cid, cid)).fetchone()
    return jsonify(turn_id=current["id"] if current else None, last_message_id=last, feedback=feedback,
                   **(status if current is active else {}))


@bp.route("/api/cases/<int:cid>/usage")
def case_usage(cid):
    row = case(cid)
    if row["sid"] and row["usage_synced"] != row["usage_revision"]:
        history = read_history(row)
        if history is not None:
            record_history(row, history, row["usage_revision"])
    return jsonify(usage_summary(case(cid)))


@bp.route("/api/cases/<int:cid>/abort", methods=["POST"])
def abort_turn(cid):
    row = case(cid, write=True)
    turn_id = request.form.get("turn_id")
    active = turns().get(cid)
    if not active or active["id"] != turn_id:
        abort(409, "此回合已結束。")
    with active["lock"]:
        if active["finished"]:
            abort(409, "此回合已結束。")
        if not active["stopped"].is_set():
            if active["sending"]:
                path = "/session/" + row["sid"] + "/abort?" + urlencode({"directory": row["session_directory"] or row["workspace"]})
                if runtime().opencode("OpenCode abort case=%d" % cid, path, {}, timeout=15, site=row["site"]) is not True:
                    raise ServiceUnavailable("OpenCode 未確認終止，請再試一次。")
            active["stopped"].set()
            logger.info("OpenCode abort acknowledged case=%d", cid)
    return "", 204


def turn_workspace(row, message):
    service = runtime()
    site = service.site_config(row["site"])
    repo = row["gitea_repo"]
    branch, entry = row["source_branch"], row["source_entry"]
    if repo and not branch:
        mapping = db().execute("SELECT branch, entry FROM programs WHERE name=? AND repo=?",
                               (row["program"], repo)).fetchone()
        if not mapping:
            raise ServiceUnavailable("找不到此舊案件的 repository 分支設定。")
        branch, entry = mapping
    image_ids = [tuple(r) for r in db().execute(
        """SELECT m.id, COALESCE(i.position, 0) FROM messages m
           LEFT JOIN message_images i ON i.message_id=m.id
           WHERE m.cid=? AND m.id<? AND (m.image IS NOT NULL OR i.position IS NOT NULL)
           ORDER BY m.id, i.position""", (row["id"], message["id"]))]
    program_path = row["evidence"].partition("\n實際程式路徑：")[2].split("\n", 1)[0]
    root = workspace_root(site)
    args = dict(workspace_root=root, workspace=row["workspace"], base=service.base,
                mapping=[repo, branch, entry], filename=Path(program_path).name or row["program"], token=service.repository_token,
                revision=message["source_revision"], image_ids=image_ids)
    prepared = (ssh_call(site, "turn_workspace", **args) if "target" in site
                else prepare_turn(state=service.state, **args))
    path = prepared["workspace"]
    current = dict(row)
    current["session_directory"] = row["session_directory"] or row["workspace"]
    current["workspace"] = path
    current["evidence"] += "\n本回合測試與暫存目錄：" + path + "。請勿寫入 run root。"
    if repo:
        current["revision"] = prepared["revision"]
        prefix, _, rest = row["evidence"].partition("\n本案原始碼目錄：")
        _, logs, tail = rest.partition("\n執行紀錄\n")
        current["evidence"] = (prefix + "\n本回合測試與暫存目錄：" + path +
                               "\n本案原始碼目錄：" + str(Path(path) / "source") +
                               "\n版本 " + prepared["revision"] + "\n程式碼\n" + prepared["source"] + logs + tail)
    with db():
        db().execute("UPDATE cases SET workspace=?,session_directory=? WHERE id=?",
                     (path, current["session_directory"], row["id"]))
        if repo:
            db().execute("UPDATE messages SET source_revision=? WHERE id=?", (current["revision"], message["id"]))
    for mid, position in prepared["missing_images"]:
        image = db().execute(
            """SELECT COALESCE(i.image, m.image) FROM messages m
               LEFT JOIN message_images i ON i.message_id=m.id AND i.position=?
               WHERE m.cid=? AND m.id=?""", (position, row["id"], mid)).fetchone()[0]
        args = dict(workspace_root=root, workspace=path, message_id=mid, position=position, image=image)
        if "target" in site:
            ssh_call(site, "image", **args)
        else:
            write_image(**args)
    if image_ids:
        current["evidence"] += "\n歷次附件目錄：" + str(Path(path) / "attachments")
    return current


@bp.route("/api/cases/<int:cid>/turn",methods=["POST"])
def turn(cid):
    with locked_case(cid) as row:
        message = db().execute("SELECT * FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        followup = bool(request.form.get("text"))
        if followup:
            if message["author"] != "@agent":
                abort(409, "請先取得上一則訊息的回覆。")
            body, images = content()
        elif message["author"] == "@agent":
            return "", 204

        blocked = check_run_folder(row)
        if blocked:
            return blocked

        with turns().track(cid) as active:
            if followup:
                with db():
                    save_question(cid, row["program"], body, images)
                message = db().execute("SELECT * FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
            skills = json.loads(row["skills"] or "[]")
            resume = message["needs_continuation"] or request.form.get("action") == "continue"
            try:
                row = turn_workspace(row, message)
                if not active["stopped"].is_set():
                    queries = prepare_case_queries(row, skills)
            except Exception:
                if not active["stopped"].is_set():
                    raise
                logger.info("Preparation interrupted for stopped turn case=%d", cid, exc_info=True)
            if active["stopped"].is_set():
                save_reply(cid, active, "此回合已由使用者終止。")
            else:
                investigate(row, message, skills, queries, resume, active)
            session_title(row)
    return "", 204
