import io
import json
import os
import shlex
import shutil
import sys
import re
import sqlite3
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from werkzeug.exceptions import ServiceUnavailable

from app import CASE_PERMISSION_VERSION, CONTINUE_PROMPT, create_app
from file_queries import ASK_RULE
from evidence import prepare, write_image
from site_workspace import configured_sites, ssh_call


NATIVE_COMMANDS = [dict(permission="bash", pattern=cmd + " *", action="allow")
                   for cmd in ("git", "/usr/bin/git", "/usr/bin/curl", "lsb_release", "/usr/bin/lsb_release")]


class ServiceTests(unittest.TestCase):
    prefix = "/tools/cases"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.program_file = self.root / "demo.py"
        self.program_file.write_text("print(1)")
        self.run = self.root / "shared" / "batch-run"
        self.run.mkdir(parents=True)
        self.run.chmod(0o770)
        env = dict(CASE_STATE=str(self.root/"state"), CASE_PREFIX=self.prefix,
                   GITEA_BASE="gitea", PUBLIC_ORIGIN="public", GITEA_CLIENT_ID="id",
                   GITEA_CLIENT_SECRET="test", INTERNAL_DOMAINS="internal.invalid",
                   SESSION_SECRET="test-only", LOCAL_SITE="main-lab", OPENCODE_BASE="agent")
        self.env = env
        self.client = create_app(env).test_client()

    def user(self, uid=1, admin=False):
        with self.client.session_transaction(path=self.prefix+"/") as s:
            s["email"] = "member@internal.invalid"
            s["user"] = dict(id=uid, login="alice" if uid==1 else "bob", admin=admin)

    def api(self, method, path, **kw):
        return self.client.open(self.prefix+"/api/"+path, method=method, headers={"X-Case-Request":"1"}, **kw)

    @patch("time.time")
    def test_login_idle_timeout(self, clock):
        clock.return_value = 1700000000
        self.user()
        with self.client.session_transaction(path=self.prefix + "/") as cookie:
            cookie.permanent = True
        for idle_hours in (2, 11):
            clock.return_value += idle_hours * 3600
            self.assertEqual(self.api("GET", "me").status_code, 200)
        clock.return_value += 11 * 3600
        probe = self.api("GET", "session-status")
        self.assertEqual(probe.json, {"id": 1})
        self.assertNotIn("Set-Cookie", probe.headers)
        listed = self.api("GET", "session-status?include=cases")
        self.assertEqual(listed.json, {"id": 1, "cases": []})
        self.assertNotIn("Set-Cookie", listed.headers)
        clock.return_value += 3601
        self.assertEqual(self.api("GET", "session-status").status_code, 401)
        self.assertEqual(self.api("GET", "me").status_code, 401)

    def mapping(self):
        self.user(admin=True)
        data = dict(name="demo",program_path=str(self.program_file),repo="samples/demo",branch="main",entry="demo.py")
        self.assertEqual(self.api("POST","programs",json=data).status_code,204)

    def test_ssh_password_separate_from_http_and_helper_payload(self):
        password = " a'$&測試 "
        site = dict(target="service@site-b", ssh_password=password,
                    password="upstream-only")
        run = subprocess.run
        def ssh(command, **kwargs):
            self.assertIn("-oStrictHostKeyChecking=yes", command)
            self.assertIn("-oBatchMode=no", command)
            self.assertEqual(shlex.split(command[-1])[0], "python3")
            self.assertNotIn(password, " ".join(command))
            self.assertEqual(json.loads(kwargs["input"].split(b"\n", 1)[0]), {"operation": "program", "args": {"path": "/bin/demo"}})
            env = kwargs["env"]
            answer = run([env["SSH_ASKPASS"], "Password:"], env=env, capture_output=True, check=True)
            self.assertEqual(answer.stdout.decode(), password + "\n")
            return subprocess.CompletedProcess(command, 0, stdout=b'{"result": true}')
        with patch("site_workspace.subprocess.run", side_effect=ssh):
            self.assertTrue(ssh_call(site, "program", path="/bin/demo"))

    @patch("site_workspace.subprocess.run")
    def test_frozen_ssh_uses_original_library_path(self, run):
        run.return_value.stdout = b'{"result": true}'
        for original, password in ((None, ""), ("/site/libs", "test-password")):
            with self.subTest(original=original), patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle"}, clear=True), \
                    patch.object(sys, "frozen", True, create=True):
                if original is not None:
                    os.environ["LD_LIBRARY_PATH_ORIG"] = original
                ssh_call(dict(target="service@site-b", ssh_password=password), "program", path="/bin/demo")
                self.assertEqual(run.call_args.kwargs["env"].get("LD_LIBRARY_PATH"), original)
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    @patch("site_workspace.subprocess.run")
    def test_ssh_host_key_policy_and_storage(self, run):
        run.return_value.stdout = b'{"result": true}'
        remote = dict(target="service@site-b", url="http://site-b.invalid:4096")
        env = dict(self.env, CONFIG_DIR=str(self.root), SSH_SITES={"remote-lab": remote})
        default = Path(self.env["CASE_STATE"]) / "ssh_known_hosts"
        custom = self.root / "ssh keys" / "hosts"
        for policy, filename, expected in (("strict", None, None), ("accept-new", None, default),
                                           ("accept-new", "ssh keys/hosts", custom),
                                           ("strict", "ssh keys/hosts", custom)):
            with self.subTest(policy=policy, filename=filename):
                remote["host_key_checking"] = policy
                if filename:
                    remote["known_hosts"] = filename
                ssh_call(configured_sites(env)["remote-lab"], "program", path="/bin/demo")
                command = run.call_args.args[0]
                self.assertIn("-oStrictHostKeyChecking=" + ("yes" if policy == "strict" else policy), command)
                stores = [arg for arg in command if arg.startswith("-oUserKnownHostsFile=")]
                self.assertEqual(stores, [] if expected is None else ['-oUserKnownHostsFile="%s"' % expected])
                if policy == "accept-new":
                    self.assertTrue(expected.is_file())
                    self.assertEqual(expected.stat().st_mode & 0o777, 0o600)
        for invalid in ({"host_key_checking": "no"}, {"known_hosts": "/dev/null"}, {"known_hosts": ""},
                        {"python": "bin/python"}, {"python": None}, {"python": "/bin/python\n"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                configured_sites(dict(env, SSH_SITES={"remote-lab": dict(remote, **invalid)}))

    @patch("site_workspace.subprocess.run")
    def test_ssh_host_key_failure_is_logged_without_remote_output(self, run):
        site = dict(target="service@site-b", ssh_password="sensitive-password")
        run.side_effect = subprocess.CalledProcessError(255, ["ssh"], stderr=(
            b"No ECDSA host key is known for site-b and you have requested strict checking.\n"
            b"Host key verification failed.\nsensitive-password"))
        with self.assertLogs("site_workspace", level="ERROR") as logs, self.assertRaises(ServiceUnavailable):
            ssh_call(site, "inspect", folder="/private/case")
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)
        self.assertIn("target=service@site-b operation=inspect exit=255 reason=unknown host key", logs.output[0])
        self.assertNotIn("sensitive-password", logs.output[0])
        self.assertNotIn("/private/case", logs.output[0])

    @patch("site_workspace.subprocess.run")
    def test_create_case_access_log_identifies_503_stage(self, run):
        self.mapping()
        env = dict(self.env, SSH_SITES={"remote-lab": dict(target="service@site-b", url="http://site-b.invalid")})
        self.client = create_app(env).test_client()
        self.user()
        inspect = subprocess.CompletedProcess([], 0, stdout=b'{"result":{"folder":"/private","logs":""}}')
        git_error = subprocess.CompletedProcess([], 0, stdout=b'{"error":"private text","status":503,"reason":"git_failed"}')
        denied = subprocess.CalledProcessError(255, [], stderr=b"Permission denied (password).")
        for replies, diagnostic in (([denied], "stage=inspect reason=permission denied"),
                                    ([inspect, git_error], "stage=prepare reason=git_failed")):
            with self.subTest(diagnostic=diagnostic), self.assertLogs("app", "ERROR") as logs:
                run.side_effect = replies
                response = self.api("POST", "cases", data=dict(site="remote-lab", program="demo", folder="/private", text="private report"))
                self.assertEqual(response.status_code, 503)
                line = logs.output[-1]
                self.assertIn("HTTP POST /tools/cases/api/cases status=503", line)
                self.assertIn("site=remote-lab " + diagnostic, line)
                self.assertNotIn("private", line)

    @patch("app.remote")
    def test_remote_site_workspace_and_session(self, remote):
        # Run the streamed operation in another process in place of the SSH transport.
        # The web process must never try to open the submitted folder itself.
        from site_workspace import subprocess as ssh_subprocess
        run_command = ssh_subprocess.run
        interpreter = self.root / "custom runtime" / "python3.9"
        interpreter.parent.mkdir()
        interpreter.symlink_to(sys.executable)
        def run_helper(command, **kwargs):
            self.assertEqual(command[-2], "service@site-b")
            self.assertEqual(shlex.split(command[-1])[0], str(interpreter))
            self.assertIn("-oBatchMode=yes", command)
            return run_command(shlex.split(command[-1]), cwd=self.root, **kwargs)

        env = dict(self.env, SSH_SITES={"remote-lab": dict(name="Research Lab", target="service@site-b",
                                                     python=str(interpreter),
                                                     url="http://site-b.invalid:4096")})
        self.client = create_app(env).test_client()
        self.user(admin=True)
        with patch("site_workspace.subprocess.run", side_effect=run_helper):
            self.assertEqual(self.api("GET", "me").json["sites"], ["main-lab", "Research Lab"])
            self.assertEqual(self.api("POST", "programs", json=dict(name="demo", program_path=str(self.program_file))).status_code, 204)
            self.user()
            form = dict(program="demo", text="查案", folder=str(self.run))
            for invalid in ("", "other", "http://unknown"):
                self.assertEqual(self.api("POST", "cases", data=dict(form, site=invalid)).status_code, 400)
            form["site"] = "Research Lab"
            self.run.chmod(0o750)
            denied = self.api("POST", "cases", data=form)
            self.assertEqual(denied.status_code, 403)
            self.assertIn("chmod 775", denied.json["error"])
            remote.assert_not_called()
            self.run.chmod(0o770)
            (self.run / "job.log").write_text("site-b evidence")
            remote.side_effect = [dict(id="ses_remote"), {"parts":[{"type":"text","text":"done"}]},
                                  dict(title="test"), [], True]
            image = (io.BytesIO(b"\x89PNG\r\n\x1a\nimage"), "log.png")
            with patch("app.run_evidence", side_effect=AssertionError("used local run root")):
                created = self.api("POST", "cases", data=dict(form, image=image))
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.json["site"], "Research Lab")
            env["SSH_SITES"]["remote-lab"]["name"] = "New Lab"
            self.client = create_app(env).test_client()
            self.user()
            case = "cases/" + str(created.json["id"])
            self.assertEqual(self.api("GET", case).json["site"], "New Lab")
            with patch("app.write_image", side_effect=AssertionError("used local attachment folder")):
                self.assertEqual(self.api("POST", case + "/turn").status_code, 204)
            parts = remote.call_args_list[1].args[2]["parts"]
            self.assertIn("site-b evidence", parts[0]["text"])
            attachment = Path(parts[1]["text"].splitlines()[-1])
            self.assertTrue(attachment.is_file())
            self.assertEqual(attachment.stat().st_mode & 0o777, 0o660)
            self.assertEqual(attachment.stat().st_gid, self.run.stat().st_gid)
            for directory in (attachment.parent, attachment.parent.parent, self.run / ".opencode-tmp"):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o770)
            self.assertEqual(self.api("DELETE", case).status_code, 204)
            for call in remote.call_args_list:
                self.assertEqual(urlsplit(call.args[1]).netloc, "site-b.invalid:4096")

    @patch("app.remote")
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

    @patch("app.remote")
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

    @patch("app.remote")
    @patch("evidence.source_context")
    def test_repository_optional_for_investigation(self, source, remote):
        self.user(admin=True)
        self.assertEqual(self.api("POST", "programs", json={"name": ""}).status_code, 400)
        self.assertEqual(self.api("POST", "programs", json={"name": "demo", "program_path": str(self.program_file), "repo": "tools/demo"}).status_code, 400)
        self.assertEqual(self.api("POST", "programs", json={"name": "demo", "program_path": str(self.program_file)}).status_code, 204)
        self.user()
        remote.side_effect = [{"id": "session"}, {"parts": [{"type": "text", "text": "OK"}]}, {"title": "Demo"}]
        create = self.api("POST", "cases", data=dict(text="check", program="demo", folder=str(self.run)))
        self.assertEqual(create.status_code, 201)
        cid = "cases/" + str(create.json["id"])
        self.assertEqual(self.api("POST", cid + "/turn").status_code, 204)
        prompt = remote.call_args_list[1].args[2]["parts"][0]["text"]
        self.assertIn(str(self.run), prompt)
        self.assertIn("實際程式路徑：" + str(self.program_file), prompt)
        self.assertEqual(self.api("GET", cid).json["revision"], "")
        source.assert_not_called()

    @patch("app.remote", return_value={"id": "session"})
    def test_deployment_directory_rules(self, remote):
        bindir = self.root / "tools" / "bin"
        (bindir / "lib").mkdir(parents=True)
        entry = bindir / "demo"
        release = self.root / "release"
        release.mkdir()
        (release / "demo").touch()
        entry.symlink_to(release / "demo")
        self.user(admin=True)
        self.assertEqual(self.api("POST", "programs", json=dict(name="demo", program_path=str(entry))).status_code, 204)
        other = self.root / "unrelated"
        other.mkdir()
        target = other / "new"
        target.touch()
        entry.unlink()
        entry.symlink_to(target)
        self.user()
        form = dict(program="demo", folder=str(self.run), text="check")
        self.assertEqual(self.api("POST", "cases", data=form).status_code, 201)
        rules = remote.call_args.args[2]["permission"]
        self.assertEqual(rules[0], {"permission": "*", "pattern": "*", "action": "deny"})
        allowed = [r["pattern"] for r in rules if r["permission"] == "external_directory" and r["action"] == "allow"]
        self.assertEqual(allowed, ["*"])
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            roots = json.loads(db.execute("SELECT query_dirs FROM cases").fetchone()[0])
        self.assertIn(str(release), roots)
        self.assertNotIn(str(other), roots)

        # A registration without recorded shell roots still allows native external reads.
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            db.execute("UPDATE programs SET program_dirs=NULL WHERE name='demo'")
        self.assertEqual(self.api("POST", "cases", data=form).status_code, 201)
        self.assertEqual([r["pattern"] for r in remote.call_args.args[2]["permission"]
                          if r["permission"] == "external_directory"], ["*"])

    @patch("app.remote", return_value={"id": "session"})
    @patch("evidence.source_context", return_value=("revision", "source"))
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

    def test_routes_and_roles(self):
        self.assertEqual(self.client.get(self.prefix).status_code,302)
        with self.client.get(self.prefix + "/") as page:
            self.assertEqual(page.status_code, 200)
            assets = re.findall(r'(?:href|src)="(\./assets/[^"]+)"', page.get_data(as_text=True))
        self.assertTrue({".css", ".js", ".png"}.issubset({Path(path).suffix for path in assets}))
        for path in assets:
            with self.client.get(self.prefix + "/" + path[2:]) as response:
                self.assertEqual(response.status_code,200)
        self.assertEqual(self.api("GET","cases").status_code,401)
        self.mapping()
        self.user()
        self.assertEqual(self.api("GET","programs").json,[{"name":"demo"}])
        self.assertEqual(self.api("DELETE","programs/demo").status_code,403)
        self.assertEqual(self.client.post(self.prefix+"/api/logout").status_code,403)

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

    @patch("app.remote")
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

    @patch("app.remote")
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

    @patch("app.remote")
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

    @patch("app.remote")
    def test_login_returns_to_shared_case(self, remote):
        self.assertEqual(self.api("GET", "cases/42").status_code, 401)
        case_key = "ses_df8a123ABC"
        self.client.get(self.prefix + "/auth/login?case=" + case_key)
        with self.client.session_transaction(path=self.prefix+"/") as session:
            state = session["state"]
        remote.side_effect = [{"access_token":"test"}, {"id":2, "login":"bob", "email":"bob@internal.invalid"}]
        result = self.client.get(self.prefix+"/auth/callback", query_string={"code":"test", "state":state})
        self.assertEqual(result.location, self.prefix+"/?case=" + case_key)

    @patch("app.remote")
    def test_external_denied_even_if_admin(self,remote):
        self.client.get(self.prefix+"/auth/login")
        with self.client.session_transaction(path=self.prefix+"/") as s:
            state = s["state"]
        remote.side_effect = [{"access_token":"test"},{"id":1,"login":"vendor","email":"demo_guest@internal.invalid","is_admin":True}]
        self.assertEqual(self.client.get(self.prefix+"/auth/callback",query_string=dict(code="code",state=state)).status_code,403)

    @patch("app.remote")
    @patch("evidence.source_context")
    def test_invalid_folder_stops_before_git_or_opencode(self, source, remote):
        self.mapping()
        regular_file = self.run / "run.log"
        regular_file.touch()
        for path in ("relative", str(self.run / "missing"), str(regular_file)):
            with self.subTest(path=path):
                response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=path))
                self.assertEqual(response.status_code, 400)
        self.run.chmod(0o750)
        response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(self.run)))
        self.assertEqual(response.status_code, 403)
        self.assertIn("chmod 775 " + str(self.run), response.json["error"])
        private = self.run / "private run"
        private.mkdir(mode=0o700)
        with patch("evidence.os.open", side_effect=PermissionError()):
            response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(private)))
        self.assertEqual(response.status_code, 403)
        self.assertIn("chmod 775 '" + str(private) + "'", response.json["error"])
        self.run.chmod(0o770)
        (self.run / ".opencode-tmp").symlink_to(self.root)
        self.assertEqual(self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(self.run))).status_code, 400)
        (self.run / ".opencode-tmp").unlink()
        for operation in ("scandir", "stat"):
            with self.subTest(operation=operation):
                # Simulate denial while listing or traversing, even when tests run as root.
                with patch("evidence.os." + operation, side_effect=PermissionError()):
                    response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(self.run)))
                self.assertEqual(response.status_code, 403)
                self.assertIn("查案服務帳號", response.json["error"])
        self.assertEqual(self.api("GET", "cases").json, [])
        source.assert_not_called()
        remote.assert_not_called()

    @patch("app.remote")
    @patch("evidence.source_context", return_value=("revision", "source"))
    def test_selected_skill_permissions(self, source, remote):
        self.mapping()
        catalog = [dict(name="sample", location="/srv/skills/sample/SKILL.md")]
        remote.return_value = catalog
        program = dict(name="demo", repo="samples/demo", branch="main", skills=["sample"])
        self.assertEqual(self.api("PUT", "programs/demo", json=program).status_code, 204)
        self.user()
        form = dict(text="test", program="demo", folder=str(self.run))
        remote.side_effect = [catalog, [dict(name="sample", location="/other/SKILL.md")]]
        self.assertEqual(self.api("POST", "cases", data=form).status_code, 409)
        source.assert_not_called()
        names_only = [dict(name="sample")]
        wrapped = {"location": {"directory": str(self.run)}, "data": catalog}
        remote.side_effect = [names_only, names_only, wrapped, wrapped, {"id": "session"}]
        created = self.api("POST", "cases", data=form)
        self.assertEqual(created.status_code, 201)
        rules = remote.call_args.args[2]["permission"]
        self.assertEqual(rules, [{"permission": "*", "pattern": "*", "action": "deny"}] + [
            {"permission": key, "pattern": pattern, "action": "allow"} for key, pattern in
            [("read", "*"), ("grep", "*"), ("glob", "*")]] + [dict(permission="external_directory", pattern="*", action="allow"),
                dict(permission="read", pattern="*.gitea_token", action="deny"),
                dict(permission="skill", pattern="sample", action="allow"), ASK_RULE] + NATIVE_COMMANDS)
        remote.side_effect = [{"parts": [{"type": "text", "text": "OK"}]}, {"title": "OK"}]
        self.assertEqual(self.api("POST", "cases/%s/turn" % created.json["id"]).status_code, 204)
        self.assertIn("sample", remote.call_args_list[-2].args[2]["system"])

    @unittest.skipUnless(shutil.which("tcsh"), "tcsh is required for shell integration")
    @patch("app.remote")
    def test_case_without_skill_approves_tcsh_diff(self, remote):
        self.user(admin=True)
        self.assertEqual(self.api("POST", "programs", json=dict(name="demo", program_path=str(self.program_file))).status_code, 204)
        self.user()
        remote.return_value = {"id": "ses_files"}
        case = self.api("POST", "cases", data=dict(program="demo", folder=str(self.run), text="比較部署程式"))
        self.assertEqual(case.status_code, 201)
        rules = remote.call_args.args[2]["permission"]
        self.assertEqual([r for r in rules if r["permission"] == "bash"], [ASK_RULE] + NATIVE_COMMANDS)
        (self.run / "new version.py").write_text("print(2)\n")
        response = threading.Event()
        message = {}
        command = ""
        def upstream(operation, url, data, headers, **kwargs):
            nonlocal command
            if "/permission?" in url:
                return [dict(sessionID="ses_files", id="p", permission="bash", tool=dict(messageID="assistant", callID="c"))]
            if "/message/assistant?" in url:
                return message
            if "/permission/p/reply?" in url:
                self.assertEqual(data, {"reply": "once"})
                response.set()
                return True
            if "/message?" in url:
                prefix = next(line for line in data["system"].splitlines() if line.startswith("/usr/bin/env "))
                command = prefix + "diff -u " + str(self.program_file) + " 'new version.py'"
                message.update(info={"parentID": data["messageID"]}, parts=[dict(tool="bash", callID="c",
                               state={"input": dict(command=command, workdir=str(self.run))})])
                self.assertTrue(response.wait(6))
                actual = subprocess.run(["tcsh", "-fc", command], cwd=self.run, text=True, capture_output=True)
                self.assertEqual(actual.returncode, 1, actual.stderr)
                self.assertIn("+print(2)", actual.stdout)
                return {"parts": [{"type": "text", "text": actual.stdout}]}
            return {"title": "已完成比對"}
        remote.side_effect = upstream
        with patch.dict(os.environ, HOME=str(self.root)):
            self.assertEqual(self.api("POST", "cases/%d/turn" % case.json["id"]).status_code, 204)
        self.assertFalse(list(self.root.glob(".case-investigator-read-*")))

    @patch("evidence.source_context", return_value=("revision", "source"))
    @patch("app.remote")
    def test_native_gitea_case_and_legacy_session(self, remote, source):
        self.client = create_app(dict(self.env, GITEA_BASE="https://code.example/gitea")).test_client()
        self.mapping()
        catalog = [dict(name="gitea-api", location="/srv/skills/gitea-api/SKILL.md")]
        remote.return_value = catalog
        mapping = dict(name="demo", repo="samples/demo", branch="main", skills=["gitea-api"])
        self.assertEqual(self.api("PUT", "programs/demo", json=mapping).status_code, 204)
        remote.side_effect = [catalog, catalog, {"id": "ses_demo"}]
        self.user()
        created = self.api("POST", "cases", data=dict(text="查證 issue 7", program="demo", folder=str(self.run)))
        self.assertEqual(created.status_code, 201)
        rules = remote.call_args.args[2]["permission"]
        self.assertEqual([r for r in rules if r["permission"] == "bash"],
                         [ASK_RULE] + NATIVE_COMMANDS)
        self.assertIn(dict(permission="skill", pattern="gitea-api", action="allow"), rules)
        self.assertIn(dict(permission="external_directory", pattern="*", action="allow"), rules)
        path = "cases/%d/turn" % created.json["id"]
        done = threading.Event()
        tool = dict(messageID="msg_assistant", callID="call_1")
        pending = dict(sessionID="ses_demo", id="per_demo", permission="bash", tool=tool)
        reply = {}
        check_history = False
        def serve(operation, url, data, headers, **kwargs):
            if "/permission?" in url:
                return [pending] if reply else []
            if "/message/msg_assistant?" in url:
                return reply
            if "/permission/per_demo/reply?" in url:
                self.assertEqual(data, {"reply": "once"})
                done.set()
                return True
            if "/message?" in url:
                self.assertEqual(data["agent"], "investigate-web")
                self.assertIn("參考檔：gitea-api", data["system"])
                command = data["system"].splitlines()[-1].replace("issues/123", "issues/7")
                self.assertIn("/repos/samples/demo/issues/7", command)
                self.assertIn("同站 issue", data["system"])
                self.assertTrue(command.startswith("/usr/bin/curl "))
                self.assertIn('${GITEA_TOKEN}', command)
                if check_history:
                    command = next(line for line in data["system"].splitlines() if line.endswith(" prepare-history"))
                    reply.update(info={"parentID": data["messageID"]}, parts=[dict(tool="bash", callID="call_1",
                                 state={"input": {"command": command}})])
                    self.assertTrue(done.wait(6))
                return {"parts": [{"type": "text", "text": "已取得 issue 7"}]}
            return {"title": "done"}
        remote.side_effect = serve
        self.assertEqual(self.api("POST", path).status_code, 204)
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            db.execute("UPDATE cases SET native_gitea=1")
            db.execute("UPDATE programs SET repo='samples/changed'")
        original = [r for r in rules if r["permission"] in ("*", "glob", "grep", "read") and r["pattern"] == "*"]
        old_awk = dict(permission="bash", pattern="/usr/bin/awk *", action="ask")
        def migrate(operation, url, data, headers, **kwargs):
            if "/skill" in url:
                return catalog
            if kwargs["method"] == "PATCH":
                self.assertEqual(data["permission"][:len(original)], original)
                self.assertNotIn(old_awk, data["permission"])
                for rule in NATIVE_COMMANDS:
                    self.assertIn(rule, data["permission"])
                    self.assertNotIn(dict(rule, action="ask"), data["permission"])
                return data
            if "read saved session" in operation:
                return {"permission": original + [old_awk] + [dict(rule, action="ask") for rule in NATIVE_COMMANDS]}
            return serve(operation, url, data, headers, **kwargs)
        check_history = True
        remote.side_effect = migrate
        done.clear()
        reply.clear()
        with patch("app.history_workspace") as history:
            self.assertEqual(self.api("POST", path, data={"text": "同案接續"}).status_code, 204)
            prepare, cleanup = history.call_args_list
            self.assertEqual(prepare.kwargs["repo"], "samples/demo")
            self.assertEqual(prepare.kwargs["revision"], "revision")
            self.assertEqual(cleanup.args, prepare.args)
            self.assertEqual(cleanup.kwargs, {})
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            self.assertEqual(db.execute("SELECT native_gitea,gitea_repo FROM cases").fetchone(), (CASE_PERMISSION_VERSION, "samples/demo"))

    @patch("app.remote")
    def test_image_only_intake(self, remote):
        self.user(admin=True)
        self.api("POST", "programs", json=dict(name="demo", program_path=str(self.program_file)))
        self.user()
        form = dict(program="demo", folder=str(self.run))
        for fields in ({}, {"text": "   "}, {"image": (io.BytesIO(b"bad"), "bad.png")}):
            self.assertEqual(self.api("POST", "cases", data=dict(form, **fields)).status_code, 400)
        remote.assert_not_called()
        remote.side_effect = [{"id": "ses_image"}, {"parts": [{"type": "text", "text": "OK"}]}, {"title": "OK"}]
        png = b"\x89PNG\r\n\x1a\nexample"
        created = self.api("POST", "cases", data=dict(form, image=(io.BytesIO(png), "screen.png")))
        self.assertEqual(created.status_code, 201)
        message = created.json["messages"][0]
        self.assertEqual(message["body"], "")
        self.assertTrue(message["image"].startswith("data:image/png;base64,"))
        self.assertEqual(self.api("POST", "cases/%d/turn" % created.json["id"]).status_code, 204)
        instruction = remote.call_args_list[1].args[2]["parts"][-1]["text"]
        self.assertIn("read", instruction)
        self.assertEqual(Path(instruction.splitlines()[-1]).read_bytes(), png)

    @patch("app.remote")
    @patch("evidence.source_context",return_value=("revision","source"))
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
        self.assertEqual([m["author"] for m in messages],["alice","@agent","bob","@agent"])

    @patch("evidence.source_context", return_value=("revision", "source"))
    @patch("app.remote")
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

    @patch("evidence.source_context", return_value=("revision", "source"))
    @patch("app.remote", return_value={"id":"session"})
    def test_delete_case_as_owner_and_admin(self, remote, source):
        self.mapping()
        form = dict(text="test", program="demo", folder=str(self.run))
        ids = []
        for admin in (False, True):
            self.user()
            remote.return_value = {"id": "session"}
            cid = self.api("POST", "cases", data=form).json["id"]
            ids.append(cid)
            if admin:
                self.user(2, True)
            path = "cases/%d" % cid
            remote.return_value = False
            self.assertEqual(self.api("DELETE", path).status_code, 502)
            self.assertEqual(self.api("GET", path).json["messages"][0]["body"], "test")
            remote.return_value = True
            self.assertEqual(self.api("DELETE", path).status_code, 204)
            url = urlsplit(remote.call_args.args[1])
            self.assertTrue(url.path.endswith("/session/session"))
            self.assertEqual(parse_qs(url.query)["directory"], [str(self.run)])
            self.assertEqual(remote.call_args.kwargs["method"], "DELETE")
            self.assertEqual(self.api("GET", path).status_code, 404)
            self.assertEqual(self.api("GET", "cases").json, [])
        self.assertGreater(ids[1], ids[0])
        with sqlite3.connect(self.root/"state"/"cases.sqlite") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)

    @patch("evidence.source_context", return_value=("revision", "source"))
    @patch("app.remote", return_value={"id":"session"})
    def test_rename_case_permissions_and_original_program(self, remote, source):
        self.mapping()
        self.user()
        cid = self.api("POST", "cases", data=dict(text="test", program="demo", folder=str(self.run))).json["id"]
        path = "cases/%d" % cid
        names = dict(custom_title="標題", custom_subtitle="副標題")
        self.assertEqual(self.api("PATCH", path, json=names).json, names)
        self.user(2)
        self.assertEqual(self.api("PATCH", path, json=names).status_code, 403)
        item = self.api("GET", "cases").json[0]
        self.assertFalse(item["can_manage"])
        self.assertEqual(item["custom_title"], names["custom_title"])
        detail = self.api("GET", path).json
        self.assertEqual(detail["custom_subtitle"], names["custom_subtitle"])
        self.assertEqual(detail["program"], "demo")
        self.user(2, True)
        result = self.api("PATCH", path, json=dict(custom_title="", custom_subtitle=""))
        self.assertEqual(result.json, dict(custom_title=None, custom_subtitle=None))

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

    @patch("app.remote", return_value=True)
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

    @patch("app.remote")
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

    @patch("evidence.source_context", return_value=("rev", "source"))
    @patch("app.remote")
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
            usage = db.execute("""SELECT q.user_id, q.login, q.program, q.asked_at IS NOT NULL,
                                         COUNT(DISTINCT q.question_id), COUNT(DISTINCT p.prompt_id), SUM(s.total_tokens)
                                  FROM usage_questions q JOIN usage_prompts p USING(cid, question_id)
                                  JOIN usage_steps s USING(cid, prompt_id)
                                  GROUP BY q.user_id ORDER BY q.user_id""").fetchall()
            self.assertEqual(usage, [(1, "alice", "demo", 1, 1, 2, 53), (2, "bob", "demo", 1, 1, 1, 9)])

    @patch("evidence.source_context", return_value=("rev", "source"))
    @patch("app.remote")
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

    @patch("app.remote")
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

    @patch("app.remote")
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

    @patch("app.remote")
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

    def test_clone_pins_each_case_revision(self):
        repo = self.root/"repos"/"samples"/"demo.git"
        repo.mkdir(parents=True)
        def git(*args):
            subprocess.run(["git","-C",str(repo),*args],check=True,capture_output=True)
        git("init","-b","main")
        (repo/"run").write_text("#!/bin/sh\n")
        (repo/"run").chmod(0o755)
        (repo/"linked").symlink_to(self.program_file)
        self.program_file.chmod(0o600)
        git("add", "run", "linked")
        revisions = []
        for value in ("first","second"):
            (repo/"demo").write_text(value)
            git("add","demo")
            git("-c","user.name=Test","-c","user.email=test@invalid","commit","-m",value)
            (repo/"helper.py").write_text(value)
            git("add","helper.py")
            git("-c","user.name=Test","-c","user.email=test@invalid","commit","-m","Add helper")
            with prepare(self.run, self.root, str(self.root/"repos"),
                         ("samples/demo","main",""), "demo", None) as prepared:
                snap = Path(prepared["workspace"])
                rev, text = prepared["revision"], prepared["source"]
                self.assertEqual(snap.parent, self.run / ".opencode-tmp")
                self.assertTrue((snap/"source"/".git").is_dir())
                self.assertEqual((snap/"source"/"run").stat().st_mode & 0o777, 0o770)
                self.assertEqual((snap/"source"/"helper.py").stat().st_mode & 0o777, 0o660)
                self.assertEqual(self.program_file.stat().st_mode & 0o777, 0o600)
                for path in (snap.parent, snap, *snap.rglob("*")):
                    if not path.is_symlink():
                        mode = path.stat().st_mode
                        self.assertEqual(mode & 0o777, 0o770 if path.is_dir() or mode & 0o100 else 0o660)
                        self.assertEqual(path.stat().st_gid, self.run.stat().st_gid)
            self.assertEqual((snap/"source"/"helper.py").read_text(),value)
            self.assertIn(value,text)
            revisions.append(rev)
        self.assertNotEqual(*revisions)

    def test_attachment_on_existing_private_case(self):
        parent = self.run / ".opencode-tmp"
        workspace = parent / "case-old"
        for directory in (parent, workspace, workspace / "attachments"):
            directory.mkdir(mode=0o700)
        image = Path(write_image(workspace, 3, "data:image/png;base64,YWJj"))
        self.assertEqual(image.stat().st_mode & 0o777, 0o660)
        for directory in (parent, workspace, image.parent):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o770)
