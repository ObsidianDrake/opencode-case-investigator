import logging
import re
import secrets
import sqlite3
from contextlib import closing

from flask import g

from .investigations import token_usage
from .runtime import runtime

CASES_TABLE = """CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER, author TEXT, program TEXT,
    folder TEXT, summary TEXT, revision TEXT, sid TEXT, evidence TEXT, workspace TEXT, session_title TEXT, session_directory TEXT);"""
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS service_settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_settings(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), model TEXT NOT NULL, options TEXT);
CREATE TABLE IF NOT EXISTS repository_sessions(
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, access_token TEXT NOT NULL, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS programs(name TEXT PRIMARY KEY, repo TEXT, branch TEXT, entry TEXT);
{CASES_TABLE}
{token_usage.SCHEMA}
CREATE TABLE IF NOT EXISTS case_feedback (
    cid INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('resolved', 'partial', 'unresolved')),
    updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, cid INTEGER, author TEXT, body TEXT, image TEXT);
CREATE TABLE IF NOT EXISTS message_images (
    message_id INTEGER NOT NULL, position INTEGER NOT NULL CHECK(position > 0), image TEXT NOT NULL,
    PRIMARY KEY(message_id, position));
CREATE INDEX IF NOT EXISTS thread ON messages(cid,id);
"""


def migrate_model_settings(conn, config):
    """Import one saved policy. Combining host lists could re-enable a removed model."""
    if conn.execute("SELECT 1 FROM model_settings").fetchone():
        return
    columns = {item[1] for item in conn.execute("PRAGMA table_info(site_models)")}
    if columns:
        # Preserve both versions of the old table unchanged for rollback.
        sql = ("SELECT site,model,options FROM site_models" if "options" in columns else
               "SELECT site,model,NULL FROM site_models")
        saved = {site: (model, options) for site, model, options in conn.execute(sql)}
        # Configured sites are ordered local first. Prefer an explicit list over a lone default.
        sites = [site for site in config.sites if site in saved]
        if sites:
            chosen = next((site for site in sites if saved[site][1]), sites[0])
            if any(saved[site] != saved[chosen] for site in sites):
                logging.getLogger(__name__).warning(
                    "Different legacy model settings found. Using shared settings from site=%s",
                    config.sites[chosen]["name"])
            conn.execute("INSERT INTO model_settings VALUES(1,?,?)", saved[chosen])
            return
    conn.execute("""INSERT INTO model_settings(singleton,model)
                    SELECT 1,value FROM service_settings WHERE name='investigation_model'""")


def init_database(app, config):
    state = config.state
    with closing(sqlite3.connect(state / "cases.sqlite")) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            app.secret_key = config.env.get("SESSION_SECRET")
            if not app.secret_key:
                key = db.execute("SELECT value FROM service_settings WHERE name='session_key'").fetchone()
                if key is None:
                    app.secret_key = secrets.token_hex(32)
                    db.execute("INSERT INTO service_settings VALUES ('session_key', ?)", (app.secret_key,))
                else:
                    app.secret_key = key[0]
            if "answered_at" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN answered_at INTEGER")
            if "source_revision" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN source_revision TEXT")
            if "reasoning" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN reasoning TEXT")
            if "needs_continuation" not in {c[1] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN needs_continuation INTEGER NOT NULL DEFAULT 0")
            if "session_directory" not in {c[1] for c in db.execute("PRAGMA table_info(cases)")}:
                db.execute("ALTER TABLE cases ADD COLUMN session_directory TEXT")
            if "session_title" not in {c[1] for c in db.execute("PRAGMA table_info(cases)")}:
                db.execute("ALTER TABLE cases ADD COLUMN session_title TEXT")

            # A deleted share link must never point to a future case.
            ddl = db.execute("SELECT sql FROM sqlite_master WHERE name='cases'").fetchone()[0]
            if "AUTOINCREMENT" not in ddl.upper():
                db.execute("ALTER TABLE cases RENAME TO cases_before_share_links")
                db.execute(CASES_TABLE)
                columns = "id,owner,author,program,folder,summary,revision,sid,evidence,workspace,session_title,session_directory"
                db.execute(f"INSERT INTO cases({columns}) SELECT {columns} FROM cases_before_share_links")
                db.execute("DROP TABLE cases_before_share_links")

            if "elapsed_ms" not in {c[1] for c in db.execute("PRAGMA table_info(usage_prompts)")}:
                db.execute("ALTER TABLE usage_prompts ADD COLUMN elapsed_ms INTEGER")

            existing = {c[1]: c for c in db.execute("PRAGMA table_info(cases)")}
            if "parent_case_id" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN parent_case_id INTEGER")
            db.execute("CREATE INDEX IF NOT EXISTS case_parent ON cases(parent_case_id)")
            if "feedback_muted" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN feedback_muted INTEGER NOT NULL DEFAULT 0")
            if "usage_revision" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN usage_revision INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE cases ADD COLUMN usage_synced INTEGER")
                db.execute("""INSERT OR IGNORE INTO usage_questions(cid, question_id, login, program)
                              SELECT c.id, m.id, m.author, c.program FROM cases c JOIN messages m ON c.id=m.cid
                              WHERE m.author!='@agent'""")
            if "site" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN site TEXT NOT NULL DEFAULT ''")
                local_key = ""
            else:
                # Previous releases used the column's literal default as the local routing key.
                # Keep that key for existing sessions, independent of the configured display name.
                default = existing["site"][4] or ""
                match = re.fullmatch(r"'([A-Za-z0-9_-]{0,32})'", default)
                if not match:
                    raise ValueError("Unrecognized local site default in cases.sqlite")
                local_key = match.group(1)
            # Migrate in the same transaction as the site key. A deleted case
            # may already have lost its site, so never assume the local host.
            if "site" not in {c[1] for c in db.execute("PRAGMA table_info(usage_questions)")}:
                db.execute("ALTER TABLE usage_questions ADD COLUMN site TEXT")
                db.execute("""UPDATE usage_questions SET site=(
                              SELECT site FROM cases WHERE id=usage_questions.cid)""")
            if "model" not in {c[1] for c in db.execute("PRAGMA table_info(usage_prompts)")}:
                db.execute("ALTER TABLE usage_prompts ADD COLUMN model TEXT")
            step_columns = {c[1] for c in db.execute("PRAGMA table_info(usage_steps)")}
            if "model" not in step_columns:
                db.execute("ALTER TABLE usage_steps ADD COLUMN model TEXT")
            if "output_tokens" not in step_columns:
                db.execute("ALTER TABLE usage_steps ADD COLUMN output_tokens INTEGER")
            config.configure_sites(local_key)
            migrate_model_settings(db, config)
            program_columns = {c[1] for c in db.execute("PRAGMA table_info(programs)")}
            if "program_path" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN program_path TEXT NOT NULL DEFAULT ''")
            if "program_dirs" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN program_dirs TEXT")
            if "ssh_program_dirs" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN ssh_program_dirs TEXT")
            if "skills" not in program_columns:
                db.execute("ALTER TABLE programs ADD COLUMN skills TEXT NOT NULL DEFAULT '[]'")
            if "native_gitea" not in existing:
                db.execute("ALTER TABLE cases ADD COLUMN native_gitea INTEGER NOT NULL DEFAULT 0")
            for column in ("custom_title", "custom_subtitle", "skills", "gitea_repo", "query_dirs", "source_branch", "source_entry", "selected_model"):
                if column not in existing:
                    db.execute(f"ALTER TABLE cases ADD COLUMN {column} TEXT")
    app.teardown_appcontext(close)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(runtime().state / "cases.sqlite", timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


def close(_error):
    if "db" in g:
        g.db.close()
