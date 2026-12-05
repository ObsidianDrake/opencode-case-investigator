from urllib.parse import urlencode

from werkzeug.exceptions import ServiceUnavailable

from . import token_usage
from ..database import db
from .policy import CONTINUE_PROMPT
from ..runtime import runtime


def read_history(row, recent_only=False):
    query = {"directory": row["session_directory"] or row["workspace"]}
    if recent_only:
        query["limit"] = 32
    try:
        history = runtime().opencode("OpenCode read thinking case=%d" % row["id"],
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


def usage_summary(row):
    usage = token_usage.summary(db(), row["id"])
    usage["pending"] = row["usage_synced"] != row["usage_revision"]
    return usage


def reasoning_text(message):
    return "\n\n".join(part["text"] for part in message.get("parts", [])
                        if part.get("type") == "reasoning" and isinstance(part.get("text"), str))


def session_title(row):
    if row["session_title"]:
        return row["session_title"]
    try:
        info = runtime().opencode("OpenCode read session title", "/session/" + row["sid"] + "?" + urlencode({"directory": row["session_directory"] or row["workspace"]}), timeout=3, site=row["site"])
    except ServiceUnavailable:
        return None
    title = info.get("title") if isinstance(info, dict) else None
    if not isinstance(title, str) or not title.strip() or title == row["program"] or title.startswith("New session - "):
        return None
    with db():
        db().execute("UPDATE cases SET session_title=? WHERE id=?", (title, row["id"]))
    return title
