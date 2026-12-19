from datetime import datetime, timedelta, timezone
import sqlite3
import time

from .fixture import ServiceFixture


class MonitorTests(ServiceFixture):
    def test_settings_category_routes(self):
        categories = ["/setting/" + slug for slug in ("program-catalog", "model-agent", "skills", "monitor")]
        protected_pages = ["/setting", "/setting/", "/monitor", *categories]
        for path in protected_pages:
            response = self.client.get(self.prefix + path)
            self.assertEqual((response.status_code, response.location), (302, self.prefix + "/"))
        self.user()
        for path in protected_pages:
            self.assertEqual(self.client.get(self.prefix + path).status_code, 403)
        self.user(admin=True)
        for path in categories:
            page = self.client.get(self.prefix + path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(f'<base href="{self.prefix}/">', page.get_data(as_text=True))
        for old in ("/setting", "/setting/", "/?view=settings", "/monitor"):
            target = "/setting/monitor" if old == "/monitor" else "/setting/program-catalog"
            move = self.client.get(self.prefix + old)
            self.assertEqual((move.status_code, move.location), (302, self.prefix + target))
        self.assertEqual(self.client.get(self.prefix + "/setting/missing").status_code, 404)

    def test_monitor_access_and_attribution(self):
        path = "admin/monitor"
        self.assertEqual(self.api("GET", path).status_code, 401)
        self.user()
        self.assertEqual(self.api("GET", path).status_code, 403)
        now = int(time.time())
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            conn.executemany("INSERT INTO usage_questions(cid,question_id,user_id,login,program,asked_at) VALUES (1,?,?,?,?,?)",
                             [(10,1,"alice","demo",now),(11,2,"bob","demo",now)])
            conn.executemany("INSERT INTO usage_prompts(cid,prompt_id,question_id) VALUES (1,?,10)", [("a",),("b",)])
            conn.executemany("INSERT INTO usage_steps(cid,assistant_id,prompt_id,total_tokens,completed) VALUES (1,?,?,?,1)",
                             [("s1","a",100),("s2","a",40),("s3","b",10),("s4","unknown",23)])
            conn.execute("UPDATE usage_prompts SET elapsed_ms=CASE prompt_id WHEN 'a' THEN 1200 ELSE 800 END")
            conn.execute("INSERT INTO case_feedback VALUES(1,1,'resolved',?)", (now,))
        self.user(admin=True)
        report = self.api("GET",path).json
        self.assertEqual(report["undated_tokens"],23)
        rows = {row["login"]:row for row in report["rows"]}
        self.assertEqual((rows["alice"]["tokens"], rows["alice"]["questions"]), (150,1))
        self.assertEqual(sorted(rows["alice"]["durations_ms"]), [800, 1200])
        self.assertEqual(rows["bob"]["durations_ms"], [])
        self.assertEqual(rows["alice"]["outcome"], "resolved")
        self.assertIsNone(rows["bob"]["tokens"])
        self.assertTrue(rows["bob"]["partial"])
        self.assertEqual(self.api("GET",path+"?period=custom&from=2020-01-01&to=2020-01-01").json["rows"],[])
        self.assertEqual(self.api("GET",path+"?period=custom&from=x").status_code,400)

    def test_custom_date_bounds_and_full_history(self):
        path = "admin/monitor/dates"
        self.user()
        self.assertEqual(self.api("GET", path).status_code, 403)
        self.user(admin=True)
        today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        self.assertEqual(self.api("GET", path).json, {"from": None, "to": today})
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            conn.executemany("INSERT INTO usage_questions(cid,question_id,user_id,login,program,asked_at) VALUES(1,?,1,'alice','demo',?)",
                             [(1, 1577894400), (2, 1672588800), (3, None)])
        bounds = self.api("GET", path).json
        self.assertEqual(bounds, {"from": "2020-01-02", "to": today})
        report = self.api("GET", "admin/monitor?period=custom&from={from}&to={to}".format(**bounds))
        self.assertEqual(report.status_code, 200)
        self.assertEqual(sum(row["questions"] for row in report.json["rows"]), 2)

    def test_only_admin_can_remove_deleted_case_usage(self):
        path = "admin/monitor/cases/7/usage"
        self.assertEqual(self.api("DELETE", path).status_code, 401)
        now = int(time.time())
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            conn.execute("INSERT INTO cases(id) VALUES(7)")
            for cid in (7, 8):
                conn.execute("INSERT INTO usage_questions(cid,question_id,user_id,login,program,asked_at) VALUES(?,1,1,'alice','demo',?)", (cid,now))
                conn.execute("INSERT INTO usage_prompts(cid,prompt_id,question_id) VALUES(?,'p',1)", (cid,))
                conn.execute("INSERT INTO usage_steps(cid,assistant_id,prompt_id,total_tokens,completed) VALUES(?,'s','p',100,1)", (cid,))
                conn.execute("INSERT INTO usage_steps(cid,assistant_id,prompt_id,total_tokens,completed) VALUES(?,'old',NULL,10,1)", (cid,))
        self.user(admin=True)
        self.assertEqual(self.api("DELETE", path).status_code, 409)
        self.assertFalse(next(r for r in self.api("GET","admin/monitor").json["rows"] if r["cid"]==7)["deleted"])
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            conn.execute("DELETE FROM cases WHERE id=7")
        self.user()
        self.assertEqual(self.api("DELETE", path).status_code, 403)
        self.user(admin=True)
        before = self.api("GET","admin/monitor").json
        self.assertEqual(sum(r["tokens"] for r in before["rows"]), 200)
        self.assertEqual(self.api("DELETE", path).status_code, 204)
        self.assertEqual(self.api("DELETE", path).status_code, 204)
        after = self.api("GET","admin/monitor").json
        self.assertEqual([(r["cid"], r["tokens"]) for r in after["rows"]], [(8,100)])
        self.assertEqual(after["undated_tokens"], 10)
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM usage_prompts WHERE cid=7").fetchone()[0], 0)
