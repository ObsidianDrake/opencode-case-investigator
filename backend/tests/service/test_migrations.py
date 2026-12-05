import sqlite3
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from app import create_app
from investigator.workspace.file_queries import ASK_RULE
from .fixture import NATIVE_COMMANDS, ServiceFixture


class MigrationsTests(ServiceFixture):
    def test_upgrade_preserves_existing_shared_case_ids(self):
        self.mapping()
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            db.execute("DROP TABLE cases")
            db.execute("""CREATE TABLE cases(id INTEGER PRIMARY KEY,owner INTEGER,author TEXT,
                       program TEXT,folder TEXT,summary TEXT,revision TEXT,sid TEXT,evidence TEXT,
                       workspace TEXT,session_title TEXT)""")
            db.execute("INSERT INTO cases(id,owner,session_title) VALUES(42,1,'原案件')")
        self.client = create_app(self.env).test_client()
        self.user(2)
        result = self.api("GET", "cases/42")
        self.assertEqual(result.json["session_title"], "原案件")
        self.assertEqual(result.json["site"], "main-lab")
        self.assertFalse(result.json["can_reply"])
        self.user()
        self.assertEqual(self.api("DELETE","cases/42").status_code, 204)
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            self.assertGreater(db.execute("INSERT INTO cases(owner) VALUES(1)").lastrowid, 42)

    @patch("investigator.upstream.remote", return_value=True)
    def test_upgrade_with_existing_local_and_remote_site_keys(self, remote):
        self.mapping()
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as db:
            # Reproduce the previously shipped column with its installation-specific local default.
            db.execute("ALTER TABLE cases RENAME COLUMN site TO unused_site")
            db.execute("ALTER TABLE cases ADD COLUMN site TEXT NOT NULL DEFAULT 'old-primary'")
            db.execute("INSERT INTO cases(id, owner, sid) VALUES(41, 1, 'ses_primary')")
            db.execute("INSERT INTO cases(id, owner, site, sid) VALUES(42, 1, 'worker', 'ses_worker')")
        env = dict(self.env, LOCAL_SITE="Primary", SSH_SITES={
            "worker": dict(name="Worker", url="http://worker.invalid", target="worker")})
        self.client = create_app(env).test_client()
        self.user()
        self.assertEqual(self.api("GET", "cases/41").json["site"], "Primary")
        self.assertEqual(self.api("GET", "cases/42").json["site"], "Worker")
        self.assertIn("demo", [p["name"] for p in self.api("GET", "programs").json])
        self.assertEqual(self.api("DELETE", "cases/41").status_code, 204)
        self.assertTrue(remote.call_args.args[1].startswith(self.env["OPENCODE_BASE"] + "/session/ses_primary?"))
        # Removing the SSH site must not redirect its old sessions to a similarly named local site.
        self.client = create_app(dict(self.env, LOCAL_SITE="worker")).test_client()
        self.user()
        remote.reset_mock()
        self.assertEqual(self.api("DELETE", "cases/42").status_code, 503)
        remote.assert_not_called()
        self.client = create_app(env).test_client()
        self.user()
        self.assertEqual(self.api("DELETE", "cases/42").status_code, 204)
        self.assertEqual(urlsplit(remote.call_args.args[1]).netloc, "worker.invalid")

    @patch("investigator.upstream.remote")
    def test_legacy_session_keeps_original_directory(self, remote):
        self.user()
        snapshot = self.root / "state" / "snapshot-old"
        snapshot.mkdir()
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as db:
            cid = db.execute("INSERT INTO cases(owner,folder,workspace,sid,evidence) VALUES(?,?,?,?,?)",
                             (1, str(self.run), str(snapshot), "old", "legacy")).lastrowid
            db.execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)", (cid, "alice", "retry"))
        original = [dict(permission="*", pattern="*", action="deny")]
        remote.side_effect = [{"permission": original}, {"permission": original + [dict(permission="external_directory", pattern="*", action="allow"),
                                            dict(permission="read", pattern="*.gitea_token", action="deny"), ASK_RULE] + NATIVE_COMMANDS},
                              {"parts": [{"type": "text", "text": "ok"}]}, {"title": "old case"}]
        self.assertEqual(self.api("POST", "cases/%d/turn" % cid).status_code, 204)
        for call in remote.call_args_list:
            self.assertEqual(parse_qs(urlsplit(call.args[1]).query)["directory"], [str(snapshot)])
