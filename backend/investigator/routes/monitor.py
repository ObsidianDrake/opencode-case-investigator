"""Admin reporting over saved question metadata, without fetching conversations."""
from datetime import date, datetime, time, timedelta, timezone

from flask import Blueprint, abort, g, jsonify, request

from ..database import db

bp = Blueprint("monitor", __name__)
TAIPEI = timezone(timedelta(hours=8))


def window(args, now):
    period = args.get("period", "24h")
    if period == "24h":
        # Twenty-four hourly buckets, including the current partial hour.
        return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23), now, 3600
    if period in ("7d", "30d"):
        start = now.date() - timedelta(days=int(period[:-1]) - 1)
        return datetime.combine(start, time.min, TAIPEI), now, 86400
    if period == "custom":
        try:
            start = date.fromisoformat(args.get("from", ""))
            end = date.fromisoformat(args.get("to", ""))
        except ValueError:
            abort(400, "請選擇有效的起訖日期。")
        if not start <= end <= now.date() or (end - start).days >= 366:
            abort(400, "請選擇一年內的區間，結束日不可晚於今天。")
        until = now if end == now.date() else datetime.combine(end + timedelta(days=1), time.min, TAIPEI)
        return datetime.combine(start, time.min, TAIPEI), until, 3600 if start == end else 86400
    abort(400, "不支援的監測區間。")


@bp.get("/api/admin/monitor")
def report():
    if not g.user["admin"]:
        abort(403)
    now = datetime.now(TAIPEI)
    start, end, step = window(request.args, now)
    first = int(start.timestamp())
    until = int(end.timestamp()) + int(end == now)
    conn = db()
    # Roll up assistant steps per question before counting questions or users.
    rows = conn.execute("""
        WITH questions AS (
            SELECT q.question_id, q.cid, q.user_id, q.login, q.program, q.asked_at,
                   SUM(s.total_tokens) AS tokens,
                   (COUNT(s.total_tokens)=0 OR COUNT(s.assistant_id) > COUNT(s.total_tokens)
                    OR MIN(s.completed)=0 OR c.usage_synced IS NOT c.usage_revision) AS partial
            FROM usage_questions q
            LEFT JOIN usage_prompts p ON p.cid=q.cid AND p.question_id=q.question_id
            LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
            LEFT JOIN cases c ON c.id=q.cid
            WHERE q.asked_at>=? AND q.asked_at<?
            GROUP BY q.cid,q.question_id
        )
        SELECT (q.asked_at-?)/? AS bucket, q.cid, q.user_id, q.login, q.program,
               c.sid, COALESCE(c.custom_title,c.program,q.program) AS title, f.outcome,
               COUNT(*) AS questions, SUM(q.tokens) AS tokens, MAX(q.partial) AS partial
        FROM questions q
        LEFT JOIN cases c ON c.id=q.cid LEFT JOIN case_feedback f ON f.cid=q.cid
        GROUP BY bucket,q.cid,q.user_id,q.login,q.program
        ORDER BY bucket,q.cid
    """, (first, until, first, step)).fetchall()
    undated = conn.execute("""
        SELECT COALESCE(SUM(s.total_tokens),0) FROM usage_steps s
        LEFT JOIN usage_prompts p ON p.cid=s.cid AND p.prompt_id=s.prompt_id
        LEFT JOIN usage_questions q ON q.cid=p.cid AND q.question_id=p.question_id
        WHERE q.asked_at IS NULL
    """).fetchone()[0]
    return jsonify(start=first, end=until, step=step, updated=int(now.timestamp()),
                   undated_tokens=undated, rows=[dict(row) for row in rows])
