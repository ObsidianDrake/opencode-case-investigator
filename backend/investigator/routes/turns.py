import json
import logging
from urllib.parse import urlencode

from flask import Blueprint, abort, jsonify, request
from werkzeug.exceptions import ServiceUnavailable

from ..investigations.queries import prepare_case_queries
from ..investigations.case_store import case, content, locked_case, save_question
from ..database import db
from ..investigations.history import read_history, record_history, session_title, update_reasoning, usage_summary
from ..investigations.runner import investigate
from ..runtime import runtime
from ..investigations.turn_registry import turns

logger = logging.getLogger(__name__)
bp = Blueprint("turns", __name__)


@bp.route("/api/cases/<int:cid>/activity")
def case_activity(cid):
    row = case(cid)
    active = turns().get(cid)
    if not active or request.args.get("reasoning") != "1":
        return jsonify(turn_id=active["id"] if active else None)
    available = update_reasoning(row, active, recent_only=True)
    with active["lock"]:
        return jsonify(turn_id=active["id"], history_available=available, token_usage=usage_summary(case(cid)), reasoning="\n\n".join(active["reasoning"].values()))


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
        abort(409, "此回合已結束，請重新整理案件。")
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


@bp.route("/api/cases/<int:cid>/turn",methods=["POST"])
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
        message = db().execute("SELECT * FROM messages WHERE cid=? ORDER BY id DESC LIMIT 1",(cid,)).fetchone()
        if message["author"] == "@agent":
            return "",204
        resume = message["needs_continuation"] or request.form.get("action") == "continue"
        investigate(row, message, skills, queries, resume)
        session_title(row)
    return "", 204
