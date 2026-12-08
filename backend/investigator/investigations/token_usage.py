"""Usage metadata outlives deleted conversations. No prompt or answer text is retained here."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_questions (
    cid INTEGER NOT NULL, question_id INTEGER NOT NULL, user_id INTEGER, login TEXT NOT NULL,
    program TEXT, asked_at INTEGER, PRIMARY KEY (cid, question_id));
CREATE TABLE IF NOT EXISTS usage_prompts (
    cid INTEGER NOT NULL, prompt_id TEXT NOT NULL, question_id INTEGER NOT NULL, elapsed_ms INTEGER,
    PRIMARY KEY (cid, prompt_id));
CREATE TABLE IF NOT EXISTS usage_steps (
    cid INTEGER NOT NULL, assistant_id TEXT NOT NULL, prompt_id TEXT, total_tokens INTEGER, completed INTEGER NOT NULL,
    PRIMARY KEY (cid, assistant_id));
CREATE INDEX IF NOT EXISTS usage_question_time ON usage_questions(asked_at);
CREATE INDEX IF NOT EXISTS usage_prompt_question ON usage_prompts(cid, question_id);
CREATE INDEX IF NOT EXISTS usage_step_prompt ON usage_steps(cid, prompt_id);
"""


def add_question(db, cid, question_id, user, program):
    db.execute("""INSERT INTO usage_questions(cid, question_id, user_id, login, program, asked_at)
                  VALUES (?, ?, ?, ?, ?, strftime('%s','now'))""",
               (cid, question_id, user["id"], user["login"], program))


def token_total(tokens):
    if not isinstance(tokens, dict):
        return None
    def count(value):
        return type(value) is int and 0 <= value < 2**63
    if count(tokens.get("total")):
        return tokens["total"]
    cache = tokens.get("cache") or {}
    if not isinstance(cache, dict):
        return None
    values = [tokens.get("input"), tokens.get("output"), tokens.get("reasoning", 0),
              cache.get("read", 0), cache.get("write", 0)]
    if all(map(count, values)) and count(sum(values)):
        return sum(values)
    return None


def store_steps(db, cid, history):
    rows = []
    for item in history:
        info = item.get("info") or {}
        if info.get("role") != "assistant" or not info.get("id"):
            continue
        complete = bool((info.get("time") or {}).get("completed"))
        rows.append((cid, info["id"], info.get("parentID"), token_total(info.get("tokens")), complete))
    db.executemany("""INSERT INTO usage_steps(cid, assistant_id, prompt_id, total_tokens, completed)
                      VALUES (?, ?, ?, ?, ?)
                      ON CONFLICT(cid, assistant_id) DO UPDATE SET
                      total_tokens=excluded.total_tokens, completed=excluded.completed
                      WHERE excluded.total_tokens IS NOT NULL
                      AND (usage_steps.total_tokens IS NULL OR excluded.completed > usage_steps.completed
                           OR (excluded.completed = usage_steps.completed AND excluded.total_tokens > usage_steps.total_tokens))""", rows)


def match_history_prompts(db, case, history, continuation):
    """Match old prompts by exact stored payload. Leave ambiguous matches unattributed."""
    cid = case["id"]
    known = dict(db.execute("SELECT prompt_id, question_id FROM usage_prompts WHERE cid=?", (cid,)))
    users = [item for item in history if (item.get("info") or {}).get("role") == "user"]
    if all(item["info"].get("id") in known for item in users):
        return
    questions = db.execute("""SELECT id, body FROM messages WHERE cid=? AND author!='@agent'""", (cid,))
    by_body = {}
    for q in questions:
        body = q["body"]
        by_body[body] = None if body in by_body else q["id"]
    suffix = "\n調查資料\n" + (case["evidence"] or "")
    prefix = "使用者訊息\n"
    previous = None
    for item in users:
        prompt = item["info"].get("id")
        if prompt in known:
            previous = known[prompt]
            continue
        parts = item.get("parts") or []
        automatic = any((p.get("type") == "compaction" and p.get("auto") is True)
                        or (p.get("synthetic") and (p.get("metadata") or {}).get("compaction_continue") is True)
                        for p in parts)
        texts = [p.get("text") for p in parts if p.get("type") == "text"]
        first = texts[0] if texts else None
        if isinstance(first, str) and first.startswith(prefix) and first.endswith(suffix):
            previous = by_body.get(first[len(prefix):-len(suffix)])
        elif first != continuation and not automatic:
            previous = None
        if prompt and previous is not None:
            db.execute("INSERT OR IGNORE INTO usage_prompts(cid,prompt_id,question_id) VALUES (?, ?, ?)", (cid, prompt, previous))


def summary(db, cid):
    row = db.execute("""SELECT SUM(total_tokens), COUNT(*) - COUNT(total_tokens)
                        FROM usage_steps WHERE cid=?""", (cid,)).fetchone()
    return {"total": row[0], "partial": bool(row[1])}
