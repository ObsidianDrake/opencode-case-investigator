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
        if not start <= end <= now.date():
            abort(400, "起始日期不可晚於結束日期，結束日不可晚於今天。")
        until = now if end == now.date() else datetime.combine(end + timedelta(days=1), time.min, TAIPEI)
        days = (end - start).days + 1
        # Bound the number of chart points for multi-year histories.
        step = 3600 if days == 1 else 86400 * ((days + 365) // 366)
        return datetime.combine(start, time.min, TAIPEI), until, step
    abort(400, "不支援的監測區間。")


@bp.get("/api/admin/monitor/dates")
def available_dates():
    if not g.user["admin"]:
        abort(403)
    now = datetime.now(TAIPEI)
    first = db().execute("""
        SELECT MIN(asked_at) FROM usage_questions WHERE asked_at <= ?
    """, (int(now.timestamp()),)).fetchone()[0]
    start = datetime.fromtimestamp(first, TAIPEI).date().isoformat() if first is not None else None
    return jsonify({"from": start, "to": now.date().isoformat()})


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
                   (SELECT GROUP_CONCAT(run.elapsed_ms) FROM usage_prompts run
                    WHERE run.cid=q.cid AND run.question_id=q.question_id) AS durations,
                   SUM(s.total_tokens) AS tokens,
                   (COUNT(s.total_tokens)=0 OR COUNT(s.assistant_id) > COUNT(s.total_tokens)
                    OR COUNT(p.prompt_id)>COUNT(s.assistant_id) OR MIN(s.completed)=0 OR c.usage_synced IS NOT c.usage_revision) AS partial
            FROM usage_questions q
            LEFT JOIN usage_prompts p ON p.cid=q.cid AND p.question_id=q.question_id
            LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
            LEFT JOIN cases c ON c.id=q.cid
            WHERE q.asked_at>=? AND q.asked_at<?
            GROUP BY q.cid,q.question_id
        )
        SELECT (q.asked_at-?)/? AS bucket, q.cid, q.user_id, q.login, q.program,
               c.sid, c.id IS NULL AS deleted, COALESCE(c.custom_title,c.program,q.program) AS title, f.outcome,
               GROUP_CONCAT(DISTINCT strftime('%w', q.asked_at, 'unixepoch', '+8 hours')) AS weekdays,
               COUNT(*) AS questions, SUM(q.tokens) AS tokens, MAX(q.partial) AS partial, GROUP_CONCAT(q.durations) AS durations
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
    samples = [dict(row) for row in rows]
    for sample in samples:
        sample["weekdays"] = [int(day) for day in sample["weekdays"].split(",")]
        durations = sample.pop("durations")
        sample["durations_ms"] = [int(ms) for ms in durations.split(",")] if durations else []
    return jsonify(start=first, end=until, step=step, updated=int(now.timestamp()),
                   undated_tokens=undated, rows=samples)

@bp.delete("/api/admin/monitor/cases/<int:cid>/usage")
def delete_archived_usage(cid):
    if not g.user["admin"]:
        abort(403)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM cases WHERE id=?", (cid,)).fetchone():
            abort(409, "案件仍存在，無法刪除用量紀錄。")
        conn.execute("DELETE FROM usage_steps WHERE cid=?", (cid,))
        conn.execute("DELETE FROM usage_prompts WHERE cid=?", (cid,))
        conn.execute("DELETE FROM usage_questions WHERE cid=?", (cid,))
    return "", 204
