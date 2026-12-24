"""Admin reporting over saved question metadata, without fetching conversations."""
from datetime import date, datetime, time, timedelta, timezone

from time import monotonic

from flask import Blueprint, abort, g, jsonify, request

from ..database import db
from ..investigations.model_settings import current_model
from ..investigations.turn_registry import turns
from ..runtime import runtime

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


def site_name(key):
    return runtime().sites.get(key, {}).get("name", key)


@bp.get("/api/admin/monitor/live")
def live():
    """One process owns the turn registry. Never fetch a session or its text here."""
    if not g.user["admin"]:
        abort(403)
    models = {key: current_model(key) for key in runtime().sites}
    sites = [dict(name=site_name(key), model=model) for key, model in models.items()]
    active = []
    for cid, started, dispatch in turns().snapshot():
        row = db().execute("SELECT sid, site, program, author, selected_model FROM cases WHERE id=?", (cid,)).fetchone()
        if not row:
            continue
        model = row["selected_model"] or models.get(row["site"], "")
        rate = None
        login = row["author"]
        if dispatch:
            prompt, sent = dispatch
            # Use this dispatch, even if an admin changed the site's model
            # mid-turn. Do not attribute another dispatch's output to it.
            run = db().execute("""
                SELECT q.login, COALESCE(s.model,p.model,'') AS model,
                       SUM(s.output_tokens) AS output, COUNT(s.assistant_id) AS steps,
                       COUNT(s.output_tokens) AS known, MAX(s.rowid) AS latest
                FROM usage_prompts p
                JOIN usage_questions q ON q.cid=p.cid AND q.question_id=p.question_id
                LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
                WHERE p.cid=? AND p.prompt_id=? GROUP BY 2 ORDER BY latest DESC LIMIT 1
            """, (cid, prompt)).fetchone()
            if run:
                model, login = run["model"], run["login"]
                if run["known"] and run["known"] == run["steps"]:
                    rate = round(run["output"] / max(0.001, monotonic() - sent), 2)
        active.append(dict(cid=cid, sid=row["sid"], program=row["program"], login=login,
                           site=site_name(row["site"]), model=model, rate=rate,
                           preparing=not dispatch, elapsed_ms=int((monotonic()-started)*1000)))
    return jsonify(sites=sites, active=active, updated=int(datetime.now(TAIPEI).timestamp()))


@bp.get("/api/admin/monitor/annual")
def annual():
    if not g.user["admin"]:
        abort(403)
    now = datetime.now(TAIPEI)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=364)
    rows = db().execute("""
        SELECT date(q.asked_at,'unixepoch','+8 hours') AS day, q.site,
               COALESCE(s.model,p.model,'') AS model, COUNT(DISTINCT q.cid) AS cases,
               SUM(s.total_tokens) AS tokens
        FROM usage_questions q
        LEFT JOIN usage_prompts p ON p.cid=q.cid AND p.question_id=q.question_id
        LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
        WHERE q.asked_at BETWEEN ? AND ?
        GROUP BY 1,2,3 ORDER BY 1 DESC
    """, (int(start.timestamp()), int(now.timestamp())))
    return jsonify(start=start.date().isoformat(), rows=[dict(r, site=site_name(r["site"])) for r in rows])


@bp.get("/api/admin/monitor")
def report():
    if not g.user["admin"]:
        abort(403)
    now = datetime.now(TAIPEI)
    start, end, step = window(request.args, now)
    first = int(start.timestamp())
    until = int(end.timestamp()) + int(end == now)
    conn = db()
    # Collapse assistant steps before counting calls, then automatic
    # continuations before counting questions. A mixed-model call has no
    # unambiguous per-model duration, so don't count its time twice.
    rows = conn.execute("""
        WITH runs AS (
            SELECT q.question_id, q.cid, q.user_id, q.login, q.program, q.asked_at, q.site,
                   COALESCE(s.model,p.model,'') AS model,
                   CASE WHEN COUNT(*) OVER (PARTITION BY q.cid,q.question_id,p.prompt_id)=1
                        THEN p.elapsed_ms END AS elapsed_ms,
                   SUM(s.total_tokens) AS tokens,
                   (COUNT(s.total_tokens)=0 OR COUNT(s.assistant_id)>COUNT(s.total_tokens)
                    OR MIN(s.completed)=0 OR c.usage_synced IS NOT c.usage_revision) AS partial
            FROM usage_questions q
            LEFT JOIN usage_prompts p ON p.cid=q.cid AND p.question_id=q.question_id
            LEFT JOIN usage_steps s ON s.cid=p.cid AND s.prompt_id=p.prompt_id
            LEFT JOIN cases c ON c.id=q.cid
            WHERE q.asked_at>=? AND q.asked_at<?
            GROUP BY q.cid,q.question_id,p.prompt_id,COALESCE(s.model,p.model,'')
        ), questions AS (
            SELECT question_id,cid,user_id,login,program,asked_at,site,model,
                   GROUP_CONCAT(elapsed_ms) AS durations,SUM(tokens) AS tokens,MAX(partial) AS partial
            FROM runs GROUP BY cid,question_id,model
        )
        SELECT (q.asked_at-?)/? AS bucket, q.cid, q.user_id, q.login, q.program, q.model, q.site,
               c.sid, c.id IS NULL AS deleted, COALESCE(c.custom_title,c.program,q.program) AS title, f.outcome,
               GROUP_CONCAT(DISTINCT strftime('%w', q.asked_at, 'unixepoch', '+8 hours')) AS weekdays,
               COUNT(*) AS questions, SUM(q.tokens) AS tokens, MAX(q.partial) AS partial, GROUP_CONCAT(q.durations) AS durations
        FROM questions q
        LEFT JOIN cases c ON c.id=q.cid LEFT JOIN case_feedback f ON f.cid=q.cid
        GROUP BY bucket,q.cid,q.user_id,q.login,q.program,q.model,q.site
        ORDER BY bucket,q.cid
    """, (first, until, first, step)).fetchall()
    undated = dict(conn.execute("""
        SELECT COALESCE(s.model,p.model,''), COALESCE(SUM(s.total_tokens),0) FROM usage_steps s
        LEFT JOIN usage_prompts p ON p.cid=s.cid AND p.prompt_id=s.prompt_id
        LEFT JOIN usage_questions q ON q.cid=p.cid AND q.question_id=p.question_id
        WHERE q.asked_at IS NULL GROUP BY 1
    """))
    samples = [dict(row, site=site_name(row["site"])) for row in rows]
    for sample in samples:
        sample["weekdays"] = [int(day) for day in sample["weekdays"].split(",")]
        durations = sample.pop("durations")
        sample["durations_ms"] = [int(ms) for ms in durations.split(",")] if durations else []
    return jsonify(start=first, end=until, step=step, updated=int(now.timestamp()),
                   undated_tokens=sum(undated.values()), undated_by_model=undated, rows=samples)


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
