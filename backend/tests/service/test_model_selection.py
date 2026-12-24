import json
import sqlite3
import threading
from unittest.mock import patch

from app import create_app
from .fixture import ServiceFixture


FAST = {"id": "gateway/vendor/fast", "description": "快速查詢"}
DEEP = {"id": "gateway/vendor/deep", "description": "多步驟分析"}
CATALOG = {"providers": [{"id": "gateway", "models": {
    "vendor/fast": {}, "vendor/deep": {}, "private": {}
}}]}


class ModelSelectionTests(ServiceFixture):
    @patch("investigator.upstream.remote", return_value=CATALOG)
    def test_authorization_validation_and_shared_model_list(self, remote):
        env = dict(self.env, OPENCODE_MODEL="other/legacy", SSH_SITES={
            "worker": dict(name="Remote", url="http://worker.invalid", target="worker")})
        self.client = create_app(env).test_client()
        path = "admin/model?site=Remote"
        settings = dict(model=DEEP["id"], models=[FAST, DEEP])
        self.assertEqual(self.api("GET", "models").status_code, 401)
        self.user()
        self.assertEqual(self.api("PUT", path, json=settings).status_code, 403)
        self.assertEqual(self.api("GET", "admin/models").status_code, 403)
        self.assertEqual(self.api("GET", "models?site=unknown").status_code, 400)
        remote.assert_not_called()
        self.user(admin=True)
        self.assertEqual(self.api("PUT", path, json=settings).status_code, 200)
        self.assertEqual(remote.call_args.args[1], "agent/config/providers")
        for invalid in ([], None, [FAST], [DEEP, DEEP], [DEEP, {}], [DEEP, {"id": "other/legacy"}],
                        [dict(DEEP, description=False)], [dict(DEEP, description="x" * 201)]):
            with self.subTest(invalid=invalid):
                response = self.api("PUT", path, json=dict(settings, models=invalid))
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.api("PUT", path, json={"model": "gateway/private"}).status_code, 400)
        self.client = create_app(env).test_client()
        self.user()
        remote.reset_mock()
        self.assertEqual(self.api("GET", "models").json["model"], DEEP["id"])
        result = self.api("GET", "models?site=Remote")
        self.assertEqual(result.json, self.api("GET", "models").json)
        self.assertTrue(result.cache_control.no_store)
        self.assertEqual(result.json, dict(model=DEEP["id"], models=[
            dict(item, first_text_seconds=None, level=None) for item in (FAST, DEEP)]))
        remote.assert_not_called()

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote", return_value=CATALOG)
    def test_pinned_choice_survives_removal_and_admin_followup(self, remote, source):
        self.mapping()
        settings = dict(model=FAST["id"], models=[FAST, DEEP])
        self.assertEqual(self.api("PUT", "admin/model", json=settings).status_code, 200)
        self.user()
        form = dict(text="問題", program="demo", folder=str(self.run), model=DEEP["id"])
        remote.return_value = {"id": "ses_choice"}
        result = self.api("POST", "cases", data=form)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json["model"], DEEP["id"])
        path = "cases/%d/turn" % result.json["id"]
        self.user(2, True)
        remote.return_value = CATALOG
        self.assertEqual(self.api("PUT", "admin/model", json=dict(settings, models=[FAST])).status_code, 200)
        self.client = create_app(self.env).test_client()
        self.user()
        remote.reset_mock()
        source.reset_mock()
        self.assertEqual(self.api("POST", "cases", data=form).status_code, 400)
        remote.assert_not_called()
        source.assert_not_called()
        answer = {"parts": [{"type": "text", "text": "結論"}]}
        remote.side_effect = [answer, {"title": "title"}, answer]
        self.assertEqual(self.api("POST", path).status_code, 204)
        self.user(2, True)
        self.assertEqual(self.api("POST", path, data=dict(text="補充", model=FAST["id"])).status_code, 204)
        for call in (remote.call_args_list[0], remote.call_args_list[-1]):
            self.assertEqual(call.args[2]["agent"], "investigate-web")
            self.assertEqual(call.args[2]["model"], dict(providerID="gateway", modelID="vendor/deep"))
        with sqlite3.connect(self.root / "state/cases.sqlite") as conn:
            self.assertEqual(conn.execute("SELECT model FROM usage_prompts").fetchall(), [(DEEP["id"],)] * 2)

    @patch("investigator.investigations.model_probes.first_text")
    def test_backend_probes_shared_by_sites_without_opening_ui(self, measure):
        env = dict(self.env, OPENCODE_MODEL=FAST["id"], SSH_SITES={
            "worker": dict(name="Remote", url="http://worker.invalid", target="worker")},
            MODEL_PROBES={"gateway": dict(url="http://gateway.invalid/v1/chat/completions")})
        app = create_app(env)
        self.client = app.test_client()
        probes = app.extensions["model_probes"]
        ready = threading.Event()
        measure.return_value = 1.25
        original = probes._measure

        def measure_and_signal(name):
            original(name)
            ready.set()

        probes._measure = measure_and_signal
        probes.start(app)
        self.addCleanup(probes.stop)
        self.assertTrue(ready.wait(2))
        self.user()
        for site in ("main-lab", "Remote"):
            choices = self.api("GET", "models?site=" + site).json["models"]
            self.assertEqual(choices, [dict(id=FAST["id"], description="", first_text_seconds=1.25, level=1)])
        measure.assert_called_once_with(probes.targets["gateway"], "vendor/fast")

    def test_migrate_conflicting_lists_once_without_enabling_extra_models(self):
        env = dict(self.env, SSH_SITES={
            "worker": dict(name="Remote", url="http://worker.invalid", target="worker")})
        database = self.root / "state/cases.sqlite"
        with sqlite3.connect(database) as conn:
            conn.execute("CREATE TABLE site_models(site TEXT PRIMARY KEY, model TEXT NOT NULL, options TEXT)")
            conn.executemany("INSERT INTO site_models VALUES (?,?,?)", [
                ("worker", "gateway/private", json.dumps([dict(id="gateway/private", description="other")])),
                ("", DEEP["id"], json.dumps([DEEP, FAST]))])
            conn.execute("INSERT INTO cases(site,selected_model) VALUES ('worker','gateway/private')")
        with self.assertLogs("investigator.database", "WARNING") as logs:
            self.client = create_app(env).test_client()
        self.assertIn("site=main-lab", logs.output[0])
        self.user(admin=True)
        for path in ("models", "models?site=Remote", "models?site=main-lab"):
            self.assertEqual(self.api("GET", path).json, dict(model=DEEP["id"], models=[
                dict(item, first_text_seconds=None, level=None) for item in (DEEP, FAST)]))
        self.assertEqual(self.api("PUT", "admin/model", json=dict(model=FAST["id"])).status_code, 200)
        self.client = create_app(env).test_client()
        self.user(admin=True)
        self.assertEqual(self.api("GET", "models?site=Remote").json["model"], FAST["id"])
        with sqlite3.connect(database) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM site_models").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT model FROM model_settings").fetchall(), [(FAST["id"],)])
            self.assertEqual(conn.execute("SELECT selected_model FROM cases").fetchone()[0], "gateway/private")

    def test_migrate_remote_full_list_in_preference_to_single_default(self):
        env = dict(self.env, SSH_SITES={
            "worker": dict(name="Remote", url="http://worker.invalid", target="worker")})
        with sqlite3.connect(self.root / "state/cases.sqlite") as conn:
            conn.execute("CREATE TABLE site_models(site TEXT PRIMARY KEY, model TEXT NOT NULL, options TEXT)")
            conn.executemany("INSERT INTO site_models VALUES (?,?,?)", [
                ("", "other/default", None), ("worker", FAST["id"], json.dumps([FAST, DEEP]))])
        with self.assertLogs("investigator.database", "WARNING"):
            self.client = create_app(env).test_client()
        self.user()
        result = self.api("GET", "models").json
        self.assertEqual(result["model"], FAST["id"])
        self.assertEqual(result["models"][1]["description"], DEEP["description"])

    def test_migrate_legacy_defaults_without_options_column(self):
        env = dict(self.env, SSH_SITES={
            "worker": dict(name="Remote", url="http://worker.invalid", target="worker")})
        with sqlite3.connect(self.root / "state/cases.sqlite") as conn:
            conn.execute("CREATE TABLE site_models(site TEXT PRIMARY KEY, model TEXT NOT NULL)")
            conn.executemany("INSERT INTO site_models VALUES (?,?)", [
                ("removed", "gateway/removed"), ("worker", FAST["id"])])
        self.client = create_app(env).test_client()
        self.user()
        self.assertEqual(self.api("GET", "models").json["model"], FAST["id"])
        self.assertEqual(self.api("GET", "models?site=Remote").json["model"], FAST["id"])
