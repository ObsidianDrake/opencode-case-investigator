import base64
import fcntl
from contextlib import contextmanager

from flask import abort, g, request

from . import token_usage
from .turn_registry import turns
from ..database import db
from ..runtime import runtime


def content(*, allow_image_only=False):
    body = request.form.get("text","").strip()
    pictures = request.files.getlist("image")
    if not body and not (allow_image_only and pictures):
        abort(400, "請描述遇到的狀況，或附上圖片。" if allow_image_only else "請填寫訊息。")
    if len(body) > 16000:
        abort(400, "文字最多 16000 字。")
    images = []
    for position, pic in enumerate(pictures, 1):
        data = pic.read()
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        else:
            abort(400, f"第 {position} 張圖片格式錯誤，請上傳 PNG 或 JPEG 圖片。")
        images.append("data:" + mime + ";base64," + base64.b64encode(data).decode())
    return body, images


def can_manage_case(row):
    return row["owner"] == g.user["id"] or g.user["admin"]


def case(cid, *, write=False):
    row = db().execute("SELECT * FROM cases WHERE id=?",(cid,)).fetchone()
    if row is None:
        abort(404, "找不到此案件。")
    if write and not can_manage_case(row):
        abort(403, "只有案件建立者與管理員可以變更此案件。")
    return row


def original_question(row):
    """Read only the opening question. Legacy cases can have one inline image."""
    first = db().execute("""SELECT id, body, image FROM messages
                            WHERE cid=? AND author!='@agent' ORDER BY id LIMIT 1""", (row["id"],)).fetchone()
    if not first:
        abort(409, "原案沒有可供重新調查的提問。")
    images = [first["image"]] if first["image"] else [
        item["image"] for item in db().execute(
            "SELECT image FROM message_images WHERE message_id=? ORDER BY position", (first["id"],))]
    if not first["body"] and not images:
        abort(409, "原案沒有可供重新調查的文字或圖片。")
    model = row["selected_model"]
    if not model:
        # Older sessions could change models between turns. Never guess from today's site default.
        recorded = db().execute("""
            SELECT COALESCE(p.model,s.model) AS model FROM usage_prompts p
            LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
            WHERE p.cid=? AND p.question_id=? ORDER BY p.rowid, s.rowid LIMIT 1
        """, (row["id"], first["id"])).fetchone()
        model = recorded["model"] if recorded else None
    return first["body"] or "", images, model


def list_cases():
    return [dict(r) for r in db().execute(
        """SELECT c.id, c.sid, c.author, c.program, c.summary, c.session_title, c.custom_title, c.custom_subtitle,
                  c.selected_model AS model, c.parent_case_id, (c.owner=? OR ?) AS can_manage, f.outcome AS feedback
           FROM cases c LEFT JOIN case_feedback f ON f.cid=c.id ORDER BY c.id DESC""",
        (g.user["id"], g.user["admin"]))]


def feedback_reminders():
    rows = db().execute(
        """SELECT c.id, (SELECT asked_at FROM usage_questions WHERE cid=c.id
                         ORDER BY question_id LIMIT 1) AS asked_at
           FROM cases c
           WHERE c.owner=? AND c.feedback_muted=0
             AND NOT EXISTS (SELECT 1 FROM case_feedback WHERE cid=c.id)
             AND (SELECT author FROM messages WHERE cid=c.id ORDER BY id DESC LIMIT 1)='@agent'
           ORDER BY c.id DESC""", (g.user["id"],))
    registry = turns()
    return [dict(row) for row in rows if not registry.get(row["id"])]


def save_question(cid, program, body, images):
    mid = db().execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)",
                       (cid, g.user["login"], body)).lastrowid
    db().executemany("INSERT INTO message_images(message_id,position,image) VALUES(?,?,?)",
                     ((mid, position, image) for position, image in enumerate(images, 1)))
    token_usage.add_question(db(), cid, mid, g.user, program)


@contextmanager
def locked_case(cid):
    case(cid, write=True)
    with (runtime().state / ("turn-%d.lock" % cid)).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            abort(409, "此案件正在調查中，請等候本回合結束。")
        yield case(cid, write=True)
