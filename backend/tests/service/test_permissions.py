import os
import shutil
import sqlite3
import subprocess
import threading
import unittest
from unittest.mock import patch
from app import create_app
from investigator.investigations.policy import CASE_PERMISSION_VERSION
from investigator.workspace.file_queries import ASK_RULE
from investigator.workspace.evidence import prepare
from .fixture import NATIVE_COMMANDS, ServiceFixture


class PermissionsTests(ServiceFixture):
    @patch("investigator.upstream.remote")
    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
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
    @patch("investigator.upstream.remote")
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

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote")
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
        with patch("investigator.investigations.queries.history_workspace") as history:
            self.assertEqual(self.api("POST", path, data={"text": "同案接續"}).status_code, 204)
            prepare, cleanup = history.call_args_list
            self.assertEqual(prepare.kwargs["repo"], "samples/demo")
            self.assertEqual(prepare.kwargs["revision"], "revision")
            self.assertEqual(cleanup.args, prepare.args)
            self.assertEqual(cleanup.kwargs, {})
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            self.assertEqual(db.execute("SELECT native_gitea,gitea_repo FROM cases").fetchone(), (CASE_PERMISSION_VERSION, "samples/demo"))
