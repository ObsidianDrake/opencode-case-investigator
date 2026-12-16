import io
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from werkzeug.exceptions import ServiceUnavailable
from app import create_app
from investigator.investigations.policy import CASE_PERMISSION_VERSION
from .fixture import ServiceFixture


class ConversationsTests(ServiceFixture):
    @patch("investigator.upstream.remote")
    @patch("investigator.workspace.evidence.source_context",return_value=("revision","source"))
    def test_case_with_image_admin_continuation(self,source,remote):
        self.client = create_app(dict(self.env, OPENCODE_MODEL="gateway/vendor/vision")).test_client()
        self.mapping()
        self.user()
        remote.side_effect = [{"id":"session"}, {"parts":[{"type":"text","text":"需要更多資訊"}]},
                              {"title":"輸入資料異常"}, {"parts":[{"type":"text","text":"調查結果"}]}]
        form = dict(text="執行失敗",program="demo",folder=str(self.run),
                    image=(io.BytesIO(b"\x89PNG\r\n\x1a\nabc"),"capture.png"))
        create = self.api("POST","cases",data=form)
        self.assertEqual(create.status_code,201)
        cid = "cases/"+str(create.json["id"])
        self.assertEqual(create.json, self.api("GET", cid).json)
        self.assertEqual(self.api("POST",cid+"/turn").status_code,204)
        self.assertEqual(remote.call_args_list[1].args[2]["agent"], "investigate-web")
        def check_image(call, expected, suffix):
            parts = call.args[2]["parts"]
            self.assertEqual([part["type"] for part in parts], ["text", "text"])
            self.assertNotIn("data:image/", str(parts))
            instruction, filename = parts[1]["text"].split("\n")
            self.assertIn("read", instruction)
            path = Path(filename)
            self.assertEqual(path.parent.name, "attachments")
            self.assertEqual(path.stat().st_mode & 0o777, 0o660)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o770)
            self.assertEqual(path.stat().st_gid, self.run.stat().st_gid)
            self.assertEqual(path.suffix, suffix)
            self.assertEqual(path.read_bytes(), expected)
            return path
        expected_model = {"providerID": "gateway", "modelID": "vendor/vision"}
        self.assertEqual(remote.call_args_list[1].args[2]["model"], expected_model)
        first = check_image(remote.call_args_list[1], b"\x89PNG\r\n\x1a\nabc", ".png")
        self.assertNotIn("title",remote.call_args_list[0].args[2])
        self.assertEqual(self.api("GET","cases").json[0]["session_title"],"輸入資料異常")
        self.assertEqual(self.api("GET",cid).json["session_title"],"輸入資料異常")
        self.user(2)
        self.assertEqual(self.api("GET","cases").json[0]["id"], create.json["id"])
        shared = self.api("GET",cid)
        self.assertEqual(shared.status_code, 200)
        self.assertFalse(shared.json["can_reply"])
        self.assertEqual(shared.json["author"], "alice")
        self.assertEqual(len(shared.json["messages"]), 2)
        self.assertEqual(self.api("DELETE", cid).status_code, 403)
        for form in ({}, {"text": "追問"}):
            self.assertEqual(self.api("POST", cid+"/turn", data=form).status_code, 403)
        self.user(2,True)
        self.assertEqual(self.api("PUT", "admin/model", json={"model":"gateway/next/vision"}).status_code, 200)
        jpeg = b"\xff\xd8\xfftest"
        self.assertEqual(self.api("POST",cid+"/turn",data=dict(text="補充", image=(io.BytesIO(jpeg), "capture.jpg"))).status_code,204)
        self.assertEqual(remote.call_args.args[2]["model"], {"providerID":"gateway", "modelID":"next/vision"})
        followup = check_image(remote.call_args, jpeg, ".jpg")
        self.assertEqual(first.parent, followup.parent)
        self.assertTrue(first.is_file())
        self.assertEqual(remote.call_args.args[2]["agent"], "investigate-web")
        detail = self.api("GET",cid).json
        self.assertEqual(detail["author"], "alice")
        messages = detail["messages"]
        self.assertEqual(messages[0]["created_at"], create.json["messages"][0]["created_at"])
        for message in messages:
            self.assertGreater(message["created_at"], 0)
        self.assertEqual([m["author"] for m in messages],["alice","@agent","bob","@agent"])

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote")
    def test_stop_active_turn(self, remote, source):
        started, stopped = threading.Event(), threading.Event()
        sent = {}
        history = []
        resume = threading.Event()
        def upstream(operation, url, *args, **kwargs):
            self.assertEqual(parse_qs(urlsplit(url).query)["directory"], [str(self.run)])
            if "/message?" in url and args[0] is None:
                if sent.pop("fail_poll", False):
                    raise ServiceUnavailable()
                return history
            if "/message?" in url:
                payload = args[0]
                self.assertNotIn("model", payload)
                self.assertIsNone(kwargs["timeout"])
                index = len(history)
                info = {"id": "assistant-%d" % index, "parentID": payload["messageID"]}
                part = {"type": "reasoning", "text": ["initial", "checking logs", "corrected question"][index]}
                history.append({"info": info, "parts": [part]})
                if index == 1:
                    started.set()
                    self.assertTrue(stopped.wait(5))
                    return {"info": {"error": {"name": "MessageAbortedError"}}}
                if index == 2:
                    started.set()
                    self.assertTrue(resume.wait(5))
                return {"info": info, "parts": [{"type": "text", "text": "done"}]}
            if "/abort?" in url:
                stopped.set()
                return True
            return {"id": "session", "title": "test"}
        remote.side_effect = upstream
        self.mapping()
        path = "cases/" + str(self.api("POST", "cases", data=dict(
            text="test", program="demo", folder=str(self.run))).json["id"])
        with ThreadPoolExecutor(1) as pool:
            self.assertEqual(self.api("POST", path + "/turn").status_code, 204)
            turn = pool.submit(self.api, "POST", path + "/turn", data={"text": "typo"})
            self.assertTrue(started.wait(5))
            self.assertEqual(self.api("GET", path + "/activity?reasoning=1").json["reasoning"], "checking logs")
            self.assertEqual(self.api("DELETE", path).status_code, 409)
            token = self.api("GET", path + "/activity").json
            self.assertEqual(self.api("POST", path + "/abort", data=dict(turn_id="stale")).status_code, 409)
            self.user(2)
            self.assertEqual(self.api("POST", path + "/abort", data=token).status_code, 403)
            self.user(2, True)
            self.assertEqual(self.api("POST", path + "/abort", data=token).status_code, 204)
            self.assertEqual(turn.result().status_code, 204)
            started.clear()
            turn = pool.submit(self.api, "POST", path + "/turn", data={"text": "corrected"})
            try:
                self.assertTrue(started.wait(5))
                poll = path + "/activity?reasoning=1"
                sent["fail_poll"] = True
                unavailable = self.api("GET", poll).json
                self.assertFalse(unavailable["history_available"])
                self.assertNotEqual(unavailable["turn_id"], token["turn_id"])
                live = self.api("GET", poll).json
                self.assertTrue(live["history_available"])
                self.assertEqual(live["reasoning"], "corrected question")
            finally:
                resume.set()
            self.assertEqual(turn.result().status_code, 204)
        detail = self.api("GET", path).json
        self.assertIsNone(detail["active_turn"])
        self.assertEqual(detail["messages"][-1]["reasoning"], "corrected question")
        self.assertEqual(detail["messages"][-3]["reasoning"], "checking logs")
        self.assertIn("終止", detail["messages"][-3]["body"])

    @patch("investigator.upstream.remote")
    def test_reload_and_abort_while_preparing_followup(self, remote):
        self.user()
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as db:
            cid = db.execute("INSERT INTO cases(owner,workspace,sid) VALUES(?,?,?)",
                             (1, str(self.run), "ses_test")).lastrowid
            db.execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)",
                       (cid, "@agent", "此回合已由使用者終止。"))
        path = "cases/%d" % cid
        preparing, release = threading.Event(), threading.Event()

        def prepare(row, message):
            preparing.set()
            self.assertTrue(release.wait(5))
            return row

        remote.return_value = {"title": "demo"}
        with patch("investigator.routes.turns.turn_workspace", side_effect=prepare), ThreadPoolExecutor(1) as pool:
            turn = pool.submit(self.api, "POST", path + "/turn", data={"text": "follow-up"})
            try:
                self.assertTrue(preparing.wait(5))
                detail = self.api("GET", path).json
                self.assertEqual(detail["messages"][-1]["body"], "follow-up")
                token = detail["active_turn"]
                self.assertTrue(token)
                activity = self.api("GET", path + "/activity?reasoning=1").json
                self.assertEqual(activity["turn_id"], token)
                self.assertEqual(activity["reasoning"], "")
                self.assertEqual(self.api("POST", path + "/turn").status_code, 409)
                self.assertEqual(self.api("POST", path + "/abort", data={"turn_id": "previous"}).status_code, 409)
                self.assertEqual(self.api("POST", path + "/abort", data={"turn_id": token}).status_code, 204)
                self.assertTrue(self.api("GET", path + "/activity?reasoning=1").json["stopping"])
            finally:
                release.set()
            self.assertEqual(turn.result().status_code, 204)
        detail = self.api("GET", path).json
        self.assertIsNone(detail["active_turn"])
        self.assertEqual(detail["messages"][-1]["body"], "此回合已由使用者終止。")
        self.assertEqual(self.api("GET", path + "/activity?reasoning=1").json["last_message_id"],
                         detail["messages"][-1]["id"])
        self.assertTrue(all("title" in c.args[0] for c in remote.call_args_list))

    @patch("investigator.upstream.remote")
    def test_continue_after_reasoning_only(self, remote):
        self.user()
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as db:
            cid = db.execute("INSERT INTO cases(owner,workspace,sid,evidence,native_gitea) VALUES(?,?,?,?,?)",
                             (1, str(self.run), "ses_demo", "original evidence", CASE_PERMISSION_VERSION)).lastrowid
            db.execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)", (cid, "alice", "question"))
        path = "cases/%d" % cid
        responses = iter([{"parts": [{"type": "reasoning", "text": "checking"}]},
                              {"info": {"finish": "tool-calls"}, "parts": [{"type": "text", "text": "checking logs"}]},
                              {"info": {"finish": "length"}, "parts": [{"type": "text", "text": "partial"}]},
                              {"parts": [{"type": "text", "text": "answer"}]}, {"title": "demo"}])
        remote.side_effect = lambda operation, *args, **kwargs: [] if "pending permissions" in operation else next(responses)
        self.assertEqual(self.api("POST", path + "/turn").status_code, 204)
        sends = [call.args for call in remote.call_args_list if "send message" in call.args[0]]
        self.assertEqual(len({call[2]["messageID"] for call in sends}), 4)
        self.assertIn("original evidence", sends[0][2]["parts"][0]["text"])
        for call in sends[1:]:
            self.assertEqual(sends[0][1], call[1])
            self.assertTrue(call[2]["parts"][0]["text"].startswith("Continue."))
            self.assertNotIn("original evidence", str(call[2]["parts"]))
        self.assertEqual([m["body"] for m in self.api("GET", path).json["messages"]], ["question", "answer"])

    @patch("investigator.upstream.remote")
    def test_abort_between_continuations(self, remote):
        self.user()
        with sqlite3.connect(self.root / "state" / "cases.sqlite") as db:
            cid = db.execute("INSERT INTO cases(owner,workspace,sid,evidence,native_gitea) VALUES(?,?,?,?,?)",
                             (1, str(self.run), "ses_demo", "evidence", CASE_PERMISSION_VERSION)).lastrowid
            db.execute("INSERT INTO messages(cid,author,body) VALUES(?,?,?)", (cid, "alice", "question"))
        path = "cases/%d" % cid
        reading, release = threading.Event(), threading.Event()
        def upstream(operation, url, data, headers, **kwargs):
            if "read thinking" in operation:
                reading.set()
                self.assertTrue(release.wait(5))
                return []
            if "title" in operation:
                return {"title": "demo"}
            self.assertIn("send message", operation)
            return {"info": {"id": "step"}, "parts": []}
        remote.side_effect = upstream
        with ThreadPoolExecutor(1) as pool:
            turn = pool.submit(self.api, "POST", path + "/turn")
            try:
                self.assertTrue(reading.wait(5))
                token = self.api("GET", path + "/activity").json
                self.assertEqual(self.api("POST", path + "/abort", data=token).status_code, 204)
            finally:
                release.set()
            self.assertEqual(turn.result().status_code, 204)
        self.assertEqual(sum("send message" in c.args[0] for c in remote.call_args_list), 1)
        self.assertIn("終止", self.api("GET", path).json["messages"][-1]["body"])
