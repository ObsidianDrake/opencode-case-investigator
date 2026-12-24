import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import create_app
from investigator.investigations.token_usage import store_steps
from .fixture import ServiceFixture


class MonitorFlowTests(ServiceFixture):
    def test_live_and_annual_are_admin_only(self):
        for endpoint in ("live", "annual"):
            path = "admin/monitor/" + endpoint
            self.assertEqual(self.api("GET", path).status_code, 401)
        self.user()
        for endpoint in ("live", "annual"):
            self.assertEqual(self.api("GET", "admin/monitor/" + endpoint).status_code, 403)

    @patch("investigator.workspace.evidence.source_context", return_value=("rev", "source"))
    @patch("investigator.upstream.remote")
    def test_turn_model_snapshot_and_idle(self, remote, source):
        self.mapping()
        model = "gateway/vendor/shared"
        env = dict(self.env, OPENCODE_MODEL=model, SSH_SITES={
            "other": dict(name="Remote", url="http://other.invalid", target="other")})
        self.client = create_app(env).test_client()
        self.user(admin=True)
        sent, release = threading.Event(), threading.Event()
        history = []

        def upstream(operation, url, data=None, *args, **kwargs):
            if "create session" in operation or "read session title" in operation:
                return {"id": "ses_monitor", "title": "demo"}
            if "read thinking" in operation:
                return history
            if "pending permissions" in operation:
                return []
            self.assertIn("send message", operation)
            self.assertEqual(data["model"], {"providerID": "gateway", "modelID": "vendor/shared"})
            history.append(dict(info=dict(role="assistant", id="a", parentID=data["messageID"],
                                          providerID="gateway", modelID="vendor/actual",
                                          tokens={"output": 9, "total": 90}, time={"completed": 1}),
                                parts=[dict(type="text", text="private answer")]))
            sent.set()
            self.assertTrue(release.wait(8))
            return history[0]

        remote.side_effect = upstream
        path = "admin/monitor/live"
        idle = self.api("GET", path).json
        self.assertEqual(idle["active"], [])
        self.assertEqual(idle["sites"], [dict(name="main-lab", model=model), dict(name="Remote", model=model)])
        self.user()
        form = dict(text="private question", site="main-lab", program="demo", folder=str(self.run))
        self.assertEqual(self.api("POST", "cases", data=dict(form, model="ignored/value")).status_code, 400)
        result = self.api("POST", "cases", data=dict(form, model=model))
        self.assertEqual(result.status_code, 201, result.data)
        case_path = "cases/%d" % result.json["id"]
        self.user(2, True)
        with ThreadPoolExecutor(1) as pool:
            turn = pool.submit(self.api, "POST", case_path + "/turn")
            try:
                self.assertTrue(sent.wait(5))
                self.api("PUT", "admin/model", json={"model": "gateway/next"})
                before = remote.call_count
                snapshot = self.api("GET", path).json
                self.assertEqual(remote.call_count, before)
                self.assertNotIn("private", str(snapshot))
                self.assertNotIn(str(self.run), str(snapshot))
                current, = snapshot["active"]
                self.assertEqual(current["login"], "alice")
                self.assertEqual(current["sid"], "ses_monitor")
                self.assertEqual(current["model"], model)
                self.assertIsNone(current["rate"])
                self.api("GET", case_path + "/activity?reasoning=1")
                current, = self.api("GET", path).json["active"]
                self.assertEqual(current["model"], "gateway/vendor/actual")
                self.assertGreater(current["rate"], 0)
            finally:
                release.set()
            self.assertEqual(turn.result().status_code, 204)
        idle = self.api("GET", path).json
        self.assertFalse(idle["active"])
        self.assertEqual([site["model"] for site in idle["sites"]], ["gateway/next"] * 2)
        row, = self.api("GET", "admin/monitor").json["rows"]
        self.assertEqual((row["site"], row["model"], row["tokens"]), ("main-lab", "gateway/vendor/actual", 90))

    def test_split_usage_and_daily_totals_survive_deletion(self):
        self.user(admin=True)
        local = timezone(timedelta(hours=8))
        midnight = datetime.now(local).replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = (midnight - timedelta(days=1)).date().isoformat()
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as conn:
            conn.execute("INSERT INTO usage_questions VALUES (1,1,1,'alice','demo',?,'')", (int(midnight.timestamp())-1,))
            conn.executemany("INSERT INTO usage_prompts VALUES (1,?,1,?,?)", [
                ("p1", 1000, "vendor/a"), ("p2", 900, "vendor/a"), ("p3", 500, "vendor/b")])

            def step(key, prompt, total, model=None, completed=True):
                return dict(info=dict(id=key, role="assistant", parentID=prompt,
                                      providerID="vendor", modelID=model, time=dict(completed=completed),
                                      tokens=dict(total=total, output=total//2)))

            store_steps(conn, 1, [step("1", "p1", 40), step("2", "p1", 20), step("3", "p2", 10),
                                  step("4", "p3", 90), step("5", "p3", 5, "a")])
            # Reconciliation can supply a model even with an unchanged total.
            store_steps(conn, 1, [step("3", "p2", 10, "b"), step("1", "p1", 100, completed=False)])
            self.assertEqual(conn.execute("SELECT output_tokens FROM usage_steps WHERE assistant_id='1'").fetchone()[0], 20)
        report = self.api("GET", "admin/monitor?period=7d").json
        rows = {r["model"]: r for r in report["rows"]}
        self.assertEqual(set(rows), {"vendor/a", "vendor/b"})
        self.assertEqual([rows[m]["tokens"] for m in sorted(rows)], [65, 100])
        self.assertTrue(all(r["deleted"] and r["questions"] == 1 for r in rows.values()))
        self.assertEqual(rows["vendor/a"]["durations_ms"], [1000])
        self.assertEqual(rows["vendor/b"]["durations_ms"], [900])
        annual = self.api("GET", "admin/monitor/annual").json["rows"]
        self.assertEqual(sorted((r["day"], r["site"], r["model"], r["tokens"]) for r in annual),
                         [(yesterday, "main-lab", "vendor/a", 65), (yesterday, "main-lab", "vendor/b", 100)])
        self.api("DELETE", "admin/monitor/cases/1/usage")
        self.assertFalse(self.api("GET", "admin/monitor/annual").json["rows"])

    def test_legacy_reports_never_inherit_the_current_model(self):
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as conn:
            conn.executescript("""
                DROP TABLE usage_questions;
                DROP TABLE usage_prompts;
                DROP TABLE usage_steps;
                CREATE TABLE usage_questions(cid,question_id,user_id,login,program,asked_at,PRIMARY KEY(cid,question_id));
                CREATE TABLE usage_prompts(cid,prompt_id,question_id,elapsed_ms,PRIMARY KEY(cid,prompt_id));
                CREATE TABLE usage_steps(cid,assistant_id,prompt_id,total_tokens,completed,PRIMARY KEY(cid,assistant_id));
                INSERT INTO cases(id,site) VALUES (8,'');
                INSERT INTO usage_prompts VALUES(8,'p',1,2000);
                INSERT INTO usage_steps VALUES(8,'s','p',120,1);
            """)
            conn.execute("INSERT INTO usage_questions VALUES(8,1,1,'alice','demo',?)", (int(time.time()),))
        for _ in range(2):
            self.client = create_app(dict(self.env, OPENCODE_MODEL="new/default")).test_client()
            self.user(admin=True)
            row, = self.api("GET", "admin/monitor").json["rows"]
            self.assertEqual((row["model"], row["site"], row["tokens"]), ("", "main-lab", 120))
