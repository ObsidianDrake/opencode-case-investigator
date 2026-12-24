import logging
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from werkzeug.exceptions import HTTPException, ServiceUnavailable

from . import token_usage
from .queries import monitor_queries
from .case_store import case
from ..database import db
from .history import reasoning_text, update_reasoning
from .model_settings import current_model
from .policy import CONTINUE_PROMPT, SYSTEM
from ..runtime import runtime
from ..workspace.evidence import WorkspaceError, write_image
from ..workspace.site_workspace import ssh_call, workspace_root

logger = logging.getLogger(__name__)


def build_prompt(row, message, skills, queries, resume):
    if resume:
        parts = [{"type": "text", "text": CONTINUE_PROMPT}]
    else:
        parts = [{"type":"text","text":"使用者訊息\n"+message["body"]+"\n調查資料\n"+row["evidence"]}]
        images = db().execute(
            "SELECT position, image FROM message_images WHERE message_id=? ORDER BY position", (message["id"],))
        if message["image"]:
            images = [(0, message["image"])]
        for position, image in images:
            config = runtime().site_config(row["site"])
            args = dict(workspace_root=workspace_root(config), workspace=row["workspace"],
                        message_id=message["id"], position=position, image=image)
            path = Path(ssh_call(config, "image", **args) if "target" in config else write_image(**args))
            instruction = f"本次提問的第 {position or 1} 張圖片，請使用 read 工具開啟，依此順序對照使用者所指的圖片。若讀取失敗，請說明原因。"
            parts.append({"type": "text", "text": instruction + "\n" + str(path)})
            logger.info("Image ready for OpenCode read case=%d file=%s", row["id"], path.name)
    payload = dict(agent="investigate-web", system=SYSTEM, parts=parts)
    payload["system"] += "\n本回合唯一可寫的查案暫存目錄：" + row["workspace"] + "。測試及產物均放在此處，run root 僅供讀取。"
    if row["gitea_repo"]:
        payload["system"] += "\n本案原始碼目錄：" + str(Path(row["workspace"]) / "source") + "，版本 " + row["revision"]
    if skills:
        payload["system"] += "請先使用 skill 工具載入本案指定的 Skills，並依需要讀取其參考檔：" + "、".join(skills) + "。"
    payload["system"] += queries.prompt()
    if "gitea-api" in skills and not queries.gitea_repo_url:
        payload["system"] += "本案沒有建案時記錄的授權 repository，請依現有資料回答。"
    model_name = row["selected_model"] or current_model(row["site"])
    if model_name:
        provider, model_id = model_name.split("/", 1)
        payload["model"] = {"providerID": provider, "modelID": model_id}
    logger.info("Waiting for OpenCode reply case=%d agent=investigate-web requested_model=%s",
                row["id"], model_name or "<server default>")
    return payload


def send_until_complete(row, question_id, payload, active, resume):
    cid = row["id"]
    model = token_usage.model_name(payload.get("model", {}))
    while True:
        with active["lock"]:
            if active["stopped"].is_set():
                break
            timestamp = ((time.time_ns() // 1_000_000) << 12) & 0xffffffffffff
            message_id = "msg_%012x%s" % (timestamp, uuid.uuid4().hex[:14])
            with db():
                db().execute("""INSERT INTO usage_prompts(cid,prompt_id,question_id,model)
                                VALUES (?, ?, ?, ?)""", (cid, message_id, question_id, model))
                db().execute("UPDATE cases SET usage_revision=usage_revision+1 WHERE id=?", (cid,))
                active["usage_revision"] = case(cid)["usage_revision"]
            active["message_id"] = payload["messageID"] = message_id
            active["dispatch"] = (message_id, time.monotonic())
            active["sending"] = True
        try:
            started = time.monotonic_ns()
            result = runtime().opencode("OpenCode send message case=%d" % cid,
                              "/session/" + row["sid"] + "/message?" + urlencode({"directory": row["session_directory"] or row["workspace"]}),
                              payload.copy(), timeout=None, site=row["site"])
            elapsed_ms = (time.monotonic_ns() - started) // 1_000_000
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
                if not active["stopped"].is_set() and not result.get("info", {}).get("error") and isinstance(result.get("parts"), list):
                    db().execute("UPDATE usage_prompts SET elapsed_ms=? WHERE cid=? AND prompt_id=?",
                                 (elapsed_ms, cid, message_id))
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
                db().execute("UPDATE messages SET needs_continuation=1 WHERE id=?", (question_id,))
            resume = True
        payload["parts"] = [{"type": "text", "text": CONTINUE_PROMPT}]
        logger.info("Continuing incomplete OpenCode reply case=%d finish=%s", cid, info.get("finish"))
        if active["stopped"].wait(1):
            break
    if active["stopped"].is_set():
        answer = "此回合已由使用者終止。"
    save_reply(cid, active, answer)


def save_reply(cid, active, answer):
    with active["lock"], db():
        thinking = "\n\n".join(active["reasoning"].values())
        db().execute("""INSERT INTO messages(cid,author,body,reasoning,answered_at)
                        VALUES(?,?,?,?,strftime('%s','now'))""",
                     (cid, "@agent", answer, thinking))


def investigate(row, message, skills, queries, resume, active):
    cid = row["id"]
    payload = build_prompt(row, message, skills, queries, resume)
    monitor = None
    monitor_done = threading.Event()
    try:
        if queries.file_prefix:
            monitor = threading.Thread(target=monitor_queries, args=(runtime().opencode, queries, row, active, monitor_done), daemon=True)
            monitor.start()
        send_until_complete(row, message["id"], payload, active, resume)
    finally:
        monitor_done.set()
        if monitor:
            monitor.join()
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
