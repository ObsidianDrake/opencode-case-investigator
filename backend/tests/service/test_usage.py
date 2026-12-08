import sqlite3
from unittest.mock import patch
from werkzeug.exceptions import ServiceUnavailable
from app import create_app
from investigator.investigations.policy import CONTINUE_PROMPT
from .fixture import ServiceFixture


class UsageTests(ServiceFixture):
    @patch("investigator.workspace.evidence.source_context", return_value=("rev", "source"))
    @patch("investigator.upstream.remote")
    def test_usage_owner_admin_continuation_and_delete(self, remote, source):
        self.mapping()
        self.user()
        history = []
        attempts = []
        def upstream(operation, url, data=None, *args, **kwargs):
            if "create session" in operation:
                return {"id": "ses_usage"}
            if "read session title" in operation:
                return {"title": "investigation"}
            if "delete session" in operation:
                return True
            if "read thinking" in operation:
                return history
            if "pending permissions" in operation:
                return []
            self.assertIn("send message", operation)
            prompt = data["messageID"]
            attempts.append(prompt)
            history.append(dict(info=dict(role="user", id=prompt), parts=data["parts"]))
            def step(suffix, usage, finish, body):
                info = dict(role="assistant", id=prompt + suffix, parentID=prompt, tokens=usage,
                            finish=finish, time={"completed": 1})
                item = dict(info=info, parts=[{"type": "text", "text": body}])
                history.append(item)
                return item
            if len(attempts) == 1:
                step("a", {"total": 10}, "tool-calls", "")
                return step("b", {"total": 20, "input": 12, "output": 8}, "length", "")
            if len(attempts) == 2:
                return step("c", dict(input=11, output=5, reasoning=2, cache=dict(read=4, write=1)), "stop", "done")
            return step("d", {"total": 9}, "stop", "admin reply")
        remote.side_effect = upstream
        result = self.api("POST", "cases", data=dict(program="demo", text="owner question", folder=str(self.run)))
        cid = result.json["id"]
        path = "cases/%d" % cid
        # Even when the owner sends the first question and an admin starts the pending turn.
        self.user(2, True)
        self.assertEqual(self.api("POST", path+"/turn").status_code, 204)
        self.assertEqual(self.api("POST", path+"/turn", data={"text": "admin question"}).status_code, 204)
        self.assertEqual(self.api("GET", path).json["token_usage"], dict(total=62, partial=False, pending=False))
        self.assertEqual(self.api("GET", path+"/usage").json["total"], 62)
        self.assertEqual(self.api("DELETE", path).status_code, 204)
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM usage_prompts WHERE elapsed_ms >= 0").fetchone()[0], 3)
            usage = db.execute("""SELECT q.user_id, q.login, q.program, q.asked_at IS NOT NULL,
                                         COUNT(DISTINCT q.question_id), COUNT(DISTINCT p.prompt_id), SUM(s.total_tokens)
                                  FROM usage_questions q JOIN usage_prompts p USING(cid, question_id)
                                  JOIN usage_steps s USING(cid, prompt_id)
                                  GROUP BY q.user_id ORDER BY q.user_id""").fetchall()
            self.assertEqual(usage, [(1, "alice", "demo", 1, 1, 2, 53), (2, "bob", "demo", 1, 1, 1, 9)])

    @patch("investigator.workspace.evidence.source_context", return_value=("rev", "source"))
    @patch("investigator.upstream.remote")
    def test_usage_recovers_after_timeout_and_restart(self, remote, source):
        self.mapping()
        self.user()
        steps = []
        def upstream(operation, url, data=None, *args, **kwargs):
            if "create session" in operation:
                return {"id": "ses_recovery"}
            if "send message" in operation:
                steps.append(dict(info=dict(role="assistant", id="a", parentID=data["messageID"],
                                            tokens={"total": 100}, time={"completed": 1})))
                raise ServiceUnavailable()
            if "read thinking" in operation:
                raise ServiceUnavailable()
            return []
        remote.side_effect = upstream
        cid = self.api("POST", "cases", data=dict(program="demo", text="question", folder=str(self.run))).json["id"]
        path = "cases/%d" % cid
        self.assertEqual(self.api("POST", path+"/turn").status_code, 503)
        self.client = create_app(self.env).test_client()
        self.user(2, True)
        remote.side_effect = None
        remote.return_value = steps
        self.assertEqual(self.api("GET", path+"/usage").json, dict(total=100, partial=False, pending=False))
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            self.assertEqual(db.execute("""SELECT login, total_tokens FROM usage_questions
                                           JOIN usage_prompts USING(cid, question_id)
                                           JOIN usage_steps USING(cid, prompt_id)""").fetchall(), [("alice", 100)])

    @patch("investigator.upstream.remote")
    def test_historical_usage_with_ambiguous_questions(self, remote):
        self.user()
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            db.execute("DROP TABLE cases")
            db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY AUTOINCREMENT, program TEXT, sid TEXT, evidence TEXT, workspace TEXT)")
            cid = db.execute("INSERT INTO cases(program, sid, evidence) VALUES('demo','ses_old','logs')").lastrowid
            for login, body in [("alice", "owner"), ("alice", "repeat"), ("bob", "repeat")]:
                db.execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)", (cid, login, body))
        self.client = create_app(self.env).test_client()
        self.user()
        history = []
        for idx, prompt in enumerate(["使用者訊息\nowner\n調查資料\nlogs", CONTINUE_PROMPT,
                                      "使用者訊息\nrepeat\n調查資料\nlogs", CONTINUE_PROMPT]):
            history.append(dict(info=dict(role="user", id=str(idx)), parts=[dict(type="text", text=prompt)]))
            history.append(dict(info=dict(role="assistant", id="a"+str(idx), parentID=str(idx),
                                          tokens={"total": 7}, time={"completed": 1})))
        remote.side_effect = [ServiceUnavailable(), history]
        path = "cases/%d/usage" % cid
        self.assertEqual(self.api("GET", path).json, dict(total=None, partial=False, pending=True))
        self.assertEqual(self.api("GET", path).json, dict(total=28, partial=False, pending=False))
        self.assertEqual(self.api("GET", path).json["total"], 28)
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            matches = db.execute("SELECT prompt_id, login FROM usage_prompts JOIN usage_questions USING(cid, question_id) ORDER BY prompt_id").fetchall()
            self.assertEqual(matches, [("0", "alice"), ("1", "alice")])
