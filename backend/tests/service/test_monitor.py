import sqlite3
import time

from .fixture import ServiceFixture


class MonitorTests(ServiceFixture):
    def test_monitor_access_and_attribution(self):
        path = "admin/monitor"
        for url in (self.prefix + "/monitor", self.prefix + "/api/" + path):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.user()
        for url in (self.prefix + "/monitor", self.prefix + "/api/" + path):
            self.assertEqual(self.client.get(url).status_code, 403)
        now = int(time.time())
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as conn:
            conn.executemany("INSERT INTO usage_questions VALUES (1,?,?,?,?,?)",
                             [(10,1,"alice","demo",now),(11,2,"bob","demo",now)])
            conn.executemany("INSERT INTO usage_prompts VALUES (1,?,10)", [("a",),("b",)])
            conn.executemany("INSERT INTO usage_steps VALUES (1,?,?,?,1)",
                             [("s1","a",100),("s2","a",40),("s3","b",10),("s4","unknown",23)])
            conn.execute("INSERT INTO case_feedback VALUES(1,1,'resolved',?)", (now,))
        self.user(admin=True)
        self.assertEqual(self.client.get(self.prefix + "/monitor").status_code, 200)
        report = self.api("GET",path).json
        self.assertEqual(report["undated_tokens"],23)
        rows = {row["login"]:row for row in report["rows"]}
        self.assertEqual((rows["alice"]["tokens"], rows["alice"]["questions"]), (150,1))
        self.assertEqual(rows["alice"]["outcome"], "resolved")
        self.assertIsNone(rows["bob"]["tokens"])
        self.assertTrue(rows["bob"]["partial"])
        self.assertEqual(self.api("GET",path+"?period=custom&from=2020-01-01&to=2020-01-01").json["rows"],[])
        self.assertEqual(self.api("GET",path+"?period=custom&from=x").status_code,400)
