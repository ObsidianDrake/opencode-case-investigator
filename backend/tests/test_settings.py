import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from werkzeug.exceptions import ServiceUnavailable

from app import create_app
from investigator.settings import load_settings
from investigator.workspace.site_workspace import configured_sites, workspace_root


class DeploymentSettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.yml"
        example = Path(__file__).resolve().parents[2] / "config.example.yml"
        self.config = yaml.safe_load(example.read_text(encoding="utf-8"))
        self.config["server"].update(state_dir=str(self.root / "state"), public_origin="http://test.invalid")
        self.config["gitea"].update(client_id="test", client_secret="test")
        self.write_config()

    def write_config(self):
        self.path.write_text(yaml.safe_dump(self.config), encoding="utf-8")

    def login(self, client, email, login):
        client.get("/case-investigator/auth/login")
        with client.session_transaction(path="/case-investigator/") as session:
            state = session["state"]
        profile = {"id": 1, "login": login, "email": email, "is_admin": True}
        with patch("investigator.upstream.remote", side_effect=[{"access_token": "test"}, profile]):
            return client.get("/case-investigator/auth/callback", query_string={"code": "test", "state": state})

    def test_required_listen_port(self):
        del self.config["server"]["port"]
        self.write_config()
        with self.assertRaisesRegex(ValueError, "Missing configuration: server.port"):
            load_settings(self.path)
        for invalid in (0, 65536, True, "8000", None):
            with self.subTest(port=invalid):
                self.config["server"]["port"] = invalid
                self.write_config()
                with self.assertRaisesRegex(ValueError, "server.port must be an integer"):
                    load_settings(self.path)

    def test_email_policy_and_admin(self):
        client = create_app(load_settings(self.path)).test_client()
        for email in ["DEMO_member@EXAMPLE.INVALID", "member@sub.example.invalid", "a@b@example.invalid", None]:
            with self.subTest(email=email):
                self.assertEqual(self.login(client, email, "admin").status_code, 403)
        self.assertEqual(self.login(client, "Member@EXAMPLE.INVALID", "demo_login").status_code, 302)
        self.assertTrue(client.get("/case-investigator/api/me").json["admin"])

    def test_workspace_roots_are_independent(self):
        remote = dict(target="other", url="http://other.invalid")
        self.config["opencode"].update(workspace_root="/shared/local/", ssh_sites={"backup": remote})
        for invalid in (None, "", ".", "/", "/shared/../other", "/shared/*"):
            with self.subTest(root=invalid):
                if invalid is not None:
                    remote["workspace_root"] = invalid
                self.write_config()
                sites = configured_sites(load_settings(self.path))
                self.assertEqual(workspace_root(sites[""]), "/shared/local")
                with self.assertRaisesRegex(ServiceUnavailable, "workspace_root"):
                    workspace_root(sites["backup"])
        remote["workspace_root"] = "/shared/remote"
        del self.config["opencode"]["workspace_root"]
        self.write_config()
        sites = configured_sites(load_settings(self.path))
        self.assertEqual(workspace_root(sites["backup"]), "/shared/remote")
        with self.assertRaisesRegex(ServiceUnavailable, "workspace_root"):
            workspace_root(sites[""])

    def test_site_names_from_yaml(self):
        self.config["opencode"].update(local_site="主站", ssh_sites={
            "backup": {"name": "備援站", "url": "http://other.invalid", "target": "other"}})
        self.write_config()
        client = create_app(load_settings(self.path)).test_client()
        self.login(client, "alice@example.invalid", "alice")
        self.assertEqual(client.get("/case-investigator/api/me").json["sites"], ["主站", "備援站"])
        for label in ("主站", "", " trailing ", None):
            with self.subTest(label=label):
                self.config["opencode"]["ssh_sites"]["backup"]["name"] = label
                self.write_config()
                with self.assertRaises(ValueError):
                    create_app(load_settings(self.path))

    def test_cookie_survives_restart_and_new_policy_is_enforced(self):
        app = create_app(load_settings(self.path))
        client = app.test_client()
        self.login(client, "alice@example.invalid", "alice")
        cookie = client.get_cookie("case_session", path="/case-investigator").value
        for excluded, status in [(["demo_"], 200), (["al"], 401)]:
            self.config["access_policy"]["excluded_account_prefixes"] = excluded
            self.write_config()
            restarted = create_app(load_settings(self.path))
            self.assertEqual(app.secret_key, restarted.secret_key)
            other = restarted.test_client()
            other.set_cookie("case_session", cookie, path="/case-investigator")
            self.assertEqual(other.get("/case-investigator/api/me").status_code, status)

    def test_explicit_file_never_falls_back_to_environment(self):
        with patch.dict(os.environ, {"CASE_STATE": "unused"}):
            with self.assertRaisesRegex(ValueError, "not found"):
                load_settings(self.root / "missing.yml")
            self.assertEqual(load_settings(self.path)["CASE_STATE"], self.config["server"]["state_dir"])

    def test_invalid_or_misspelled_exclusions_fail_closed(self):
        policy = self.config["access_policy"]
        for bad in ["demo_", [""], [None]]:
            policy["excluded_account_prefixes"] = bad
            self.write_config()
            with self.assertRaisesRegex(ValueError, "excluded_account_prefixes"):
                load_settings(self.path)
        policy["excluded_prefix"] = policy.pop("excluded_account_prefixes")
        self.write_config()
        with self.assertRaisesRegex(ValueError, "Unknown access_policy"):
            load_settings(self.path)
