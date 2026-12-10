import sqlite3
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from app import create_app
from .fixture import ServiceFixture


class AdminTests(ServiceFixture):
    @patch("investigator.upstream.remote")
    def test_repository_search(self, remote):
        self.client = create_app(dict(self.env, GITEA_TOKEN=" configured-pat ")).test_client()
        self.user()
        self.assertEqual(self.api("GET", "admin/repositories").status_code, 403)
        remote.assert_not_called()
        self.user(admin=True)
        remote.return_value = {"data": [{"full_name": "tools/sample"}]}
        options = self.api("GET", "admin/repositories?q=sample&page=2")
        self.assertEqual(options.json, {"names": ["tools/sample"], "has_more": False})
        url = urlsplit(remote.call_args.args[1])
        self.assertTrue(url.path.endswith("/api/v1/repos/search"))
        self.assertEqual(parse_qs(url.query)["page"], ["2"])
        self.assertEqual(parse_qs(url.query)["q"], ["sample"])
        self.assertEqual(parse_qs(url.query)["private"], ["true"])
        self.assertEqual(remote.call_args.kwargs["headers"], {"Authorization": "token configured-pat"})

    @patch("investigator.upstream.remote")
    def test_repository_search_with_admin_oauth(self, remote):
        self.user(admin=True)
        self.assertEqual(self.api("GET", "admin/repositories").status_code, 403)
        remote.assert_not_called()
        login = self.client.get(self.prefix + "/auth/login")
        params = parse_qs(urlsplit(login.location).query)
        self.assertIn("read:repository", params["scope"][0].split())
        remote.side_effect = [
            {"access_token": "admin-credential", "expires_in": 600},
            {"id": 1, "login": "alice", "email": "alice@internal.invalid", "is_admin": True},
            {"data": [{"full_name": "private/project"}]},
        ]
        self.client.get(self.prefix + "/auth/callback", query_string={"code": "test", "state": params["state"][0]})
        with self.client.session_transaction(path=self.prefix + "/") as cookie:
            self.assertNotIn("admin-credential", str(dict(cookie)))
            credential_id = cookie["repository_session"]
        self.assertEqual(self.api("GET", "admin/repositories").json["names"], ["private/project"])
        self.assertEqual(remote.call_args.kwargs["headers"], {"Authorization": "Bearer admin-credential"})
        self.user(uid=2, admin=True)
        self.assertEqual(self.api("GET", "admin/repositories").status_code, 403)
        self.user(admin=True)
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            db.execute("UPDATE repository_sessions SET expires_at=0 WHERE id=?", (credential_id,))
        self.assertEqual(self.api("GET", "admin/repositories").status_code, 403)
        self.api("POST", "logout")
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            self.assertIsNone(db.execute("SELECT id FROM repository_sessions").fetchone())
        self.assertEqual(remote.call_count, 3)

    @patch("investigator.upstream.remote", return_value={"id": "session"})
    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    def test_program_display_name(self, source, remote):
        self.user(admin=True)
        name = "設計規則 / DRC（正式版）"
        program = dict(name=name, program_path=str(self.program_file), repo="tools/demo", branch="main")
        for invalid in ("  ", "a" * 129, "a\nb"):
            self.assertEqual(self.api("POST", "programs", json=dict(program, name=invalid)).status_code, 400)
        self.assertEqual(self.api("POST", "programs", json=program).status_code, 204)
        self.assertEqual(self.api("GET", "programs").json[0]["name"], name)
        case = self.api("POST", "cases", data=dict(program=name, folder=str(self.run), text="測試"))
        self.assertEqual(case.status_code, 201)
        self.assertEqual(source.call_args.args[3], self.program_file.name)
        renamed = name + " v2"
        self.assertEqual(self.api("PUT", "programs", query_string={"name": name},
                                  json={"name": renamed}).status_code, 204)
        self.assertEqual(self.api("DELETE", "programs", query_string={"name": renamed}).status_code, 204)
        self.assertEqual(self.api("GET", "programs").json, [])

    def test_program_path_round_trip(self):
        self.user(admin=True)
        for fields in ({}, {"program_path": "  "}):
            result = self.api("POST", "programs", json=dict(name="demo", **fields))
            self.assertEqual(result.status_code, 400)
            self.assertIn("程式路徑", result.json["error"])
        data = dict(name="demo", program_path=str(self.program_file))
        self.assertEqual(self.api("POST", "programs", json=data).status_code, 204)
        self.assertEqual(self.api("GET", "programs").json[0]["program_path"], data["program_path"])
        self.assertEqual(self.api("PUT", "programs/demo", json=dict(name="demo")).status_code, 204)
        self.assertEqual(self.api("GET", "programs").json[0]["program_path"], data["program_path"])
        self.assertEqual(self.api("PUT", "programs/demo", json=dict(name="demo", program_path="")).status_code, 400)
        self.assertEqual(self.api("GET", "programs").json[0]["program_path"], data["program_path"])

    def test_validate_program_file_before_save(self):
        self.user(admin=True)
        link = self.root / "deployed"
        link.symlink_to(self.program_file)
        data = dict(name="demo", program_path=str(link))
        self.assertEqual(self.api("POST", "programs", json=data).status_code, 204)
        for path in ("demo.py", str(self.root), str(self.root / "missing"), str(self.program_file) + "/"):
            with self.subTest(path=path):
                edit = dict(name="changed", program_path=path)
                self.assertEqual(self.api("PUT", "programs/demo", json=edit).status_code, 400)
                self.assertEqual(self.api("POST", "programs", json=edit).status_code, 400)
        self.program_file.unlink()
        self.assertEqual(self.api("PUT", "programs/demo", json={"name": "changed"}).status_code, 400)
        rows = self.api("GET", "programs").json
        self.assertEqual([(row["name"], row["program_path"]) for row in rows], [("demo", str(link))])

    def test_model_settings_access_validation_and_restart(self):
        self.assertEqual(self.api("GET", "admin/model").status_code, 401)
        self.user()
        self.assertEqual(self.api("GET", "admin/model").status_code, 403)
        self.assertEqual(self.api("PUT", "admin/model", json={"model": "test/model"}).status_code, 403)
        self.user(admin=True)
        self.assertEqual(self.api("GET", "admin/model").json, {"model": ""})
        self.assertEqual(self.api("PUT", "admin/model", json={"model": "test/vendor/model"}).status_code, 200)
        for invalid in ("", "test", "test/", "/model", "test//id", "test/a b", None):
            self.assertEqual(self.api("PUT", "admin/model", json={"model": invalid}).status_code, 400)
        self.client = create_app(dict(self.env, OPENCODE_MODEL="other/default")).test_client()
        self.user(admin=True)
        self.assertEqual(self.api("GET", "admin/model").json, {"model": "test/vendor/model"})

    @patch("investigator.upstream.remote")
    def test_site_model_settings_upgrade_and_isolation(self, remote):
        env = dict(self.env, OPENCODE_MODEL="base/default", SSH_SITES={
            "worker": dict(name="Remote Lab", url="http://worker.invalid", target="worker")})
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            db.execute("INSERT INTO service_settings VALUES ('investigation_model','old/shared')")
        self.client = create_app(env).test_client()
        self.user(admin=True)
        remote_model = "admin/model?site=Remote+Lab"
        self.assertEqual(self.api("GET", remote_model).json, {"model": "old/shared"})
        self.assertEqual(self.api("PUT", remote_model, json={"model": "remote/only"}).json, {"model": "remote/only"})
        self.assertEqual(self.api("GET", "admin/model").json, {"model": "old/shared"})
        self.assertEqual(self.api("PUT", "admin/model?site=unknown", json={"model": "bad/write"}).status_code, 400)
        self.assertEqual(self.api("GET", "admin/models?site=unknown").status_code, 400)
        remote.assert_not_called()
        remote.return_value = {"providers": []}
        self.assertEqual(self.api("GET", "admin/models?site=Remote+Lab").json, [])
        self.assertEqual(remote.call_args.args[1], "http://worker.invalid/config/providers")
        env["SSH_SITES"]["worker"]["name"] = "Renamed"
        env["SSH_SITES"]["new"] = dict(target="new", url="http://new.invalid")
        self.client = create_app(env).test_client()
        self.user(admin=True)
        self.assertEqual(self.api("GET", "admin/model?site=Renamed").json, {"model": "remote/only"})
        self.assertEqual(self.api("GET", "admin/model?site=new").json, {"model": "base/default"})

    @patch("investigator.upstream.remote")
    def test_investigation_agent(self, remote):
        env = dict(self.env, SSH_SITES={"worker": dict(name="Remote Lab", url="http://worker.invalid", target="worker")})
        self.client = create_app(env).test_client()
        path = "admin/investigation-agent"
        self.assertEqual(self.api("GET", path).status_code, 401)
        self.user()
        self.assertEqual(self.api("GET", path).status_code, 403)
        self.user(admin=True)
        self.assertEqual(self.api("GET", path + "?site=unknown").status_code, 400)
        remote.assert_not_called()
        remote.return_value = [{"name": "other", "prompt": "other"}, {"name": "investigate-web", "prompt": "line 1\nline 2"}]
        response = self.api("GET", path + "?site=Remote+Lab")
        self.assertEqual(response.json, {"prompt": "line 1\nline 2"})
        self.assertTrue(response.cache_control.no_store)
        self.assertEqual(remote.call_args.args[1], "http://worker.invalid/agent")
        remote.return_value = []
        self.assertEqual(self.api("GET", path).status_code, 404)
        self.assertEqual(remote.call_args.args[1], "agent/agent")
        remote.return_value = [{"name": "investigate-web"}]
        self.assertEqual(self.api("GET", path).status_code, 502)

    @patch("investigator.upstream.remote")
    def test_skill_previews(self, remote):
        env = dict(self.env, SSH_SITES={"worker": dict(name="Remote Lab", url="http://worker.invalid", target="worker")})
        self.client = create_app(env).test_client()
        path = "admin/skill-previews"
        self.assertEqual(self.api("GET", path).status_code, 401)
        self.user()
        self.assertEqual(self.api("GET", path).status_code, 403)
        self.user(admin=True)
        self.assertEqual(self.api("GET", path + "?site=unknown").status_code, 400)
        remote.assert_not_called()
        skill = dict(name="gitea-api", content="# Read an issue", description="Gitea", location="/skills/gitea-api/SKILL.md")
        remote.return_value = [dict(skill, unused=True)]
        response = self.api("GET", path + "?site=Remote+Lab")
        self.assertEqual(response.json, [skill])
        self.assertTrue(response.cache_control.no_store)
        self.assertEqual(remote.call_args.args[1], "http://worker.invalid/skill")
        remote.return_value = []
        self.assertEqual(self.api("GET", path).json, [])

        remote.side_effect = [[{"name": "gitea-api"}], {"data": [skill]}]
        self.assertEqual(self.api("GET", path + "?site=Remote+Lab").json, [skill])
        self.assertEqual(remote.call_args.args[1], "http://worker.invalid/api/skill")
        remote.side_effect = [{"unexpected": True}, {"data": [skill]}]
        self.assertEqual(self.api("GET", path).json, [skill])

    @patch("investigator.upstream.remote")
    def test_available_models(self, remote):
        self.assertEqual(self.api("GET", "admin/models").status_code, 401)
        self.user()
        self.assertEqual(self.api("GET", "admin/models").status_code, 403)
        remote.assert_not_called()
        self.user(admin=True)
        remote.return_value = {"providers": [{"id": "gateway", "options": {"apiKey": "private"},
            "models": {"vendor/vision": {"capabilities": {"input": {"image": True}}}, "text": {}}}]}
        self.assertEqual(self.api("GET", "admin/models").json, [
            {"id": "gateway/text", "image_input": False},
            {"id": "gateway/vendor/vision", "image_input": True}])
        remote.assert_called_once_with("OpenCode list models", "agent/config/providers", None, {}, timeout=10, method=None)
        remote.return_value = {"providers": []}
        self.assertEqual(self.api("GET", "admin/models").json, [])
        remote.return_value = {}
        self.assertEqual(self.api("GET", "admin/models").status_code, 502)

    def test_edit_and_delete_mapping(self):
        self.mapping()
        update = dict(name="renamed",repo="samples/demo",branch="master",entry="main.py")
        self.assertEqual(self.api("PUT","programs/demo",json=update).status_code,204)
        self.assertEqual(self.api("GET","programs").json,[dict(update, skills=[], program_path=str(self.program_file))])
        self.assertEqual(self.api("DELETE","programs/renamed").status_code,204)
        self.assertEqual(self.api("GET","programs").json,[])
