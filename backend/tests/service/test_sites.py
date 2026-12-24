import io
import json
import os
import shlex
import sys
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from werkzeug.exceptions import ServiceUnavailable
from app import create_app
from investigator.workspace.site_workspace import configured_sites, ssh_call
from .fixture import ServiceFixture


class SitesTests(ServiceFixture):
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
        with patch("investigator.workspace.site_workspace.subprocess.run", side_effect=ssh):
            self.assertTrue(ssh_call(site, "program", path="/bin/demo"))

    @patch("investigator.workspace.site_workspace.subprocess.run")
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

    @patch("investigator.workspace.site_workspace.subprocess.run")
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

    @patch("investigator.workspace.site_workspace.subprocess.run")
    def test_ssh_host_key_failure_is_logged_without_remote_output(self, run):
        site = dict(target="service@site-b", ssh_password="sensitive-password")
        run.side_effect = subprocess.CalledProcessError(255, ["ssh"], stderr=(
            b"No ECDSA host key is known for site-b and you have requested strict checking.\n"
            b"Host key verification failed.\nsensitive-password"))
        with self.assertLogs("investigator.workspace.site_workspace", level="ERROR") as logs, self.assertRaises(ServiceUnavailable):
            ssh_call(site, "inspect", folder="/private/case")
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)
        self.assertIn("target=service@site-b operation=inspect exit=255 reason=unknown host key", logs.output[0])
        self.assertNotIn("sensitive-password", logs.output[0])
        self.assertNotIn("/private/case", logs.output[0])

    @patch("investigator.workspace.site_workspace.subprocess.run")
    def test_create_case_access_log_identifies_503_stage(self, run):
        self.mapping()
        env = dict(self.env, SSH_SITES={"remote-lab": dict(target="service@site-b", url="http://site-b.invalid", workspace_root="/shared/remote")})
        self.client = create_app(env).test_client()
        self.user()
        inspect = subprocess.CompletedProcess([], 0, stdout=b'{"result":{"folder":"/private","logs":""}}')
        git_error = subprocess.CompletedProcess([], 0, stdout=b'{"error":"private text","status":503,"reason":"git_failed"}')
        denied = subprocess.CalledProcessError(255, [], stderr=b"Permission denied (password).")
        for replies, diagnostic in (([denied], "stage=inspect reason=permission denied"),
                                    ([inspect, git_error], "stage=prepare reason=git_failed")):
            with self.subTest(diagnostic=diagnostic), self.assertLogs("investigator", "ERROR") as logs:
                run.side_effect = replies
                response = self.api("POST", "cases", data=dict(site="remote-lab", program="demo", folder="/private", text="private report"))
                self.assertEqual(response.status_code, 503)
                line = logs.output[-1]
                self.assertIn("HTTP POST /tools/cases/api/cases status=503", line)
                self.assertIn("site=remote-lab " + diagnostic, line)
                self.assertNotIn("private", line)

    @patch("investigator.upstream.remote")
    def test_remote_site_workspace_and_session(self, remote):
        # Run the streamed operation in another process in place of the SSH transport.
        # The web process must never try to open the submitted folder itself.
        from investigator.workspace.site_workspace import subprocess as ssh_subprocess
        run_command = ssh_subprocess.run
        interpreter = self.root / "custom runtime" / "python3.9"
        interpreter.parent.mkdir()
        interpreter.symlink_to(sys.executable)
        def run_helper(command, **kwargs):
            self.assertEqual(command[-2], "service@site-b")
            self.assertEqual(shlex.split(command[-1])[0], str(interpreter))
            self.assertIn("-oBatchMode=yes", command)
            return run_command(shlex.split(command[-1]), cwd=self.root, **kwargs)

        remote_root = self.root / "remote-share"
        remote_root.mkdir()
        env = dict(self.env, SSH_SITES={"remote-lab": dict(name="Research Lab", workspace_root=str(remote_root), target="service@site-b",
                                                     python=str(interpreter),
                                                     url="http://site-b.invalid:4096")})
        self.client = create_app(env).test_client()
        self.user(admin=True)
        with patch("investigator.workspace.site_workspace.subprocess.run", side_effect=run_helper):
            self.assertEqual(self.api("GET", "me").json["sites"], ["main-lab", "Research Lab"])
            remote.return_value = {"providers": [{"id": "shared", "models": {"fast": {}, "deep": {}}}]}
            options = dict(model="shared/fast", models=[dict(id="shared/fast"), dict(id="shared/deep")])
            self.assertEqual(self.api("PUT", "admin/model", json=options).status_code, 200)
            self.assertEqual(remote.call_args.args[1], "agent/config/providers")
            remote.reset_mock()
            self.assertEqual(self.api("POST", "programs", json=dict(name="demo", program_path=str(self.program_file))).status_code, 204)
            self.user()
            form = dict(program="demo", text="查案", folder=str(self.run))
            for invalid in ("", "other", "http://unknown"):
                self.assertEqual(self.api("POST", "cases", data=dict(form, site=invalid)).status_code, 400)
            form["site"] = "Research Lab"
            denied = self.api("POST", "cases", data=dict(form, model="unavailable/model"))
            self.assertEqual(denied.status_code, 400)
            remote.assert_not_called()
            form["model"] = "shared/deep"
            self.run.chmod(0o750)
            (self.run / "job.log").write_text("site-b evidence")
            remote.side_effect = [dict(id="ses_remote"), {"parts":[{"type":"text","text":"done"}]},
                                  dict(title="test"), [], True]
            image = (io.BytesIO(b"\x89PNG\r\n\x1a\nimage"), "log.png")
            with patch("investigator.routes.cases.run_evidence", side_effect=AssertionError("used local run root")):
                second = (io.BytesIO(b"\xff\xd8\xffsecond"), "log.jpg")
                created = self.api("POST", "cases", data=dict(form, image=[image, second]))
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.json["site"], "Research Lab")
            self.assertEqual(created.json["model"], "shared/deep")
            env["SSH_SITES"]["remote-lab"]["name"] = "New Lab"
            self.client = create_app(env).test_client()
            self.user()
            case = "cases/" + str(created.json["id"])
            self.assertEqual(self.api("GET", case).json["site"], "New Lab")
            with patch("investigator.investigations.runner.write_image", side_effect=AssertionError("used local attachment folder")):
                self.assertEqual(self.api("POST", case + "/turn").status_code, 204)
            payload = remote.call_args_list[1].args[2]
            self.assertEqual(payload["model"], {"providerID": "shared", "modelID": "deep"})
            parts = payload["parts"]
            self.assertIn("site-b evidence", parts[0]["text"])
            attachment = Path(parts[1]["text"].splitlines()[-1])
            other = Path(parts[2]["text"].splitlines()[-1])
            self.assertTrue(attachment.name.endswith("-001.png"))
            self.assertTrue(other.name.endswith("-002.jpg"))
            self.assertEqual(other.read_bytes(), b"\xff\xd8\xffsecond")
            self.assertEqual(attachment.parents[2], remote_root)
            self.assertTrue(attachment.is_file())
            self.assertEqual(attachment.stat().st_mode & 0o777, 0o660)
            self.assertEqual(attachment.stat().st_gid, self.run.stat().st_gid)
            for directory in (attachment.parent, attachment.parent.parent):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o770)
            with patch("investigator.routes.turns.run_folder_error", side_effect=AssertionError("used local run root")):
                self.assertEqual(self.api("GET", case + "/run-folder").status_code, 204)
                self.run.rename(self.root / "moved")
                before = remote.call_count
                self.assertIn("找不到", self.api("GET", case + "/run-folder").json["error"])
                self.assertEqual(self.api("POST", case + "/turn", data={"text": "blocked"}).status_code, 422)
                self.assertEqual(remote.call_count, before)
                with patch("investigator.routes.turns.ssh_call", side_effect=ServiceUnavailable):
                    self.assertIn("連線", self.api("GET", case + "/run-folder").json["error"])
                    self.assertEqual(self.api("POST", case + "/turn", data={"text": "offline"}).status_code, 422)
                    self.assertEqual(self.api("GET", case).status_code, 200)
            self.assertEqual(self.api("DELETE", case).status_code, 204)
            for call in remote.call_args_list:
                self.assertEqual(urlsplit(call.args[1]).netloc, "site-b.invalid:4096")

    @patch("investigator.upstream.remote", return_value={"id": "session"})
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
