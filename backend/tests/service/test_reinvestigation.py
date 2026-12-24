import io
import sqlite3
from unittest.mock import patch

from app import create_app
from .fixture import ServiceFixture


FIRST = "gateway/vendor/first"
SECOND = "gateway/vendor/second"
OPTIONS = {"model": FIRST, "models": [{"id": FIRST}, {"id": SECOND}]}
CATALOG = {"providers": [{"id": "gateway", "models": {"vendor/first": {}, "vendor/second": {}}}]}


class ReinvestigationTests(ServiceFixture):
    def setUp(self):
        super().setUp()
        upstream = patch("investigator.upstream.remote", return_value=CATALOG)
        self.remote = upstream.start()
        self.addCleanup(upstream.stop)
        self.user(admin=True)
        self.assertEqual(self.api("POST", "programs", json=dict(
            name="demo", program_path=str(self.program_file))).status_code, 204)
        self.assertEqual(self.api("PUT", "admin/model", json=OPTIONS).status_code, 200)
        self.user()
        self.database = self.root / "state/cases.sqlite"

    def open_source(self, text="原始問題", **extra):
        self.remote.return_value = {"id": "ses_source"}
        result = self.api("POST", "cases", data=dict(
            text=text, program="demo", folder=str(self.run), model=FIRST, **extra))
        self.assertEqual(result.status_code, 201, result.data)
        self.original = result.json
        self.path = "cases/%d" % result.json["id"]
        self.redo = self.path + "/reinvestigate"
        self.remote.reset_mock()
        self.remote.return_value = {"id": "ses_other"}

    def test_separate_session_copies_only_the_first_question_and_preserves_history(self):
        self.open_source(image=[(io.BytesIO(b"\x89PNG\r\n\x1a\nfirst"), "first.png"),
                                (io.BytesIO(b"\xff\xd8\xffsecond"), "second.jpg")])
        first = self.original["messages"][0]
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE cases SET session_title='original' WHERE id=1")
            conn.executemany("INSERT INTO messages(cid,author,body) VALUES (1,?,?)",
                             [("@agent", "answer"), ("alice", "follow-up"), ("@agent", "later answer")])
            conn.execute("INSERT INTO case_feedback VALUES (1,1,'partial',1)")
        before = self.api("GET", self.path).json
        preview = self.api("GET", self.redo)
        self.assertTrue(preview.cache_control.no_store)
        self.assertEqual(preview.json, dict(program="demo", folder=str(self.run), site="main-lab",
                                           model=FIRST, text=first["body"], images=first["images"]))
        self.remote.assert_not_called()
        result = self.api("POST", self.redo, data=dict(model=SECOND, text="override", folder="/other",
                                                        site="other", program="other"))
        self.assertEqual(result.status_code, 201)
        new = result.json
        self.assertEqual((new["parent_case_id"], new["sid"], new["model"]), (1, "ses_other", SECOND))
        self.assertIsNone(new["feedback"])
        self.assertEqual(self.api("GET", self.path).json, before)
        question, = new["messages"]
        self.assertEqual((question["body"], question["images"]), (first["body"], first["images"]))
        self.assertNotEqual(first["id"], question["id"])
        self.assertEqual((new["program"], new["site"], new["folder"]), ("demo", "main-lab", str(self.run)))
        with sqlite3.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT workspace) FROM cases").fetchone()[0], 2)
        self.client = create_app(self.env).test_client()
        self.user()
        child, parent = self.api("GET", "cases").json
        self.assertEqual(child["parent_case_id"], parent["id"])
        self.assertIsNone(parent["parent_case_id"])
        self.remote.return_value = True
        self.assertEqual(self.api("DELETE", self.path).status_code, 204)
        self.assertIsNone(self.api("GET", "cases/2").json["parent_case_id"])
        self.remote.reset_mock()
        self.remote.side_effect = [{"parts": [{"type": "text", "text": "new answer"}]}, {"title": "new"}]
        self.assertEqual(self.api("POST", "cases/2/turn").status_code, 204)
        sent = self.remote.call_args_list[0].args
        self.assertIn("/session/ses_other/message?", sent[1])
        self.assertEqual(sent[2]["model"], {"providerID": "gateway", "modelID": "vendor/second"})
        self.assertEqual(sent[2]["agent"], "investigate-web")
        self.assertEqual(len(sent[2]["parts"]), 3)
        self.assertNotIn("follow-up", str(sent[2]))

    def test_access_same_model_and_stale_options(self):
        self.open_source()
        self.user(2)
        self.assertEqual(self.api("GET", self.redo).status_code, 403)
        self.assertEqual(self.api("POST", self.redo, data=dict(model=SECOND)).status_code, 403)
        self.user()
        for fields in ({}, {"model": FIRST}, {"model": "unknown/model"}):
            self.assertEqual(self.api("POST", self.redo, data=fields).status_code, 400)
        self.remote.assert_not_called()
        self.user(2, True)
        self.assertEqual(self.api("GET", self.redo).status_code, 200)
        self.remote.return_value = CATALOG
        self.assertEqual(self.api("PUT", "admin/model", json=dict(model=FIRST, models=[dict(id=FIRST)])).status_code, 200)
        self.remote.reset_mock()
        self.assertEqual(self.api("POST", self.redo, data=dict(model=SECOND)).status_code, 400)
        self.remote.assert_not_called()
        self.assertEqual(len(self.api("GET", "cases").json), 1)

    def test_legacy_image_only_case_and_admin_ownership(self):
        self.open_source(text="", image=(io.BytesIO(b"\xff\xd8\xffimage"), "only.jpg"))
        original = self.original["messages"][0]
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE messages SET image=? WHERE id=1", (original["image"],))
            conn.execute("DELETE FROM message_images")
            conn.execute("UPDATE cases SET selected_model=NULL WHERE id=1")
        self.user(2, True)
        self.assertIsNone(self.api("GET", self.redo).json["model"])
        with sqlite3.connect(self.database) as conn:
            conn.execute("INSERT INTO usage_prompts(cid,question_id,prompt_id,model) VALUES (1,1,'first',?)", (SECOND,))
        self.assertEqual(self.api("GET", self.redo).json["model"], SECOND)
        self.assertEqual(self.api("POST", self.redo, data=dict(model=SECOND)).status_code, 400)
        result = self.api("POST", self.redo, data=dict(model=FIRST))
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json["author"], "bob")
        self.assertEqual(result.json["messages"][0]["image"], original["image"])
        self.assertEqual(result.json["messages"][0]["body"], "")
        self.remote.return_value = True
        self.assertEqual(self.api("DELETE", "cases/2").status_code, 204)
        self.assertEqual(self.api("GET", self.path).json["author"], "alice")

    def test_revalidates_directory_and_requires_a_new_session(self):
        self.open_source()
        self.run.rmdir()
        self.assertEqual(self.api("POST", self.redo, data=dict(model=SECOND)).status_code, 400)
        self.remote.assert_not_called()
        self.run.mkdir()
        self.remote.return_value = {"id": self.original["sid"]}
        self.assertEqual(self.api("POST", self.redo, data=dict(model=SECOND)).status_code, 502)
        self.assertEqual(self.api("GET", self.path).json, self.original)
        self.assertEqual(len(self.api("GET", "cases").json), 1)
