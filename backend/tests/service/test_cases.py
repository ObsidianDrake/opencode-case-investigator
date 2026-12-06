import io
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from investigator.workspace.evidence import prepare, write_image
from .fixture import ServiceFixture


class CasesTests(ServiceFixture):
    @patch("investigator.upstream.remote")
    @patch("investigator.workspace.evidence.source_context")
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

    @patch("investigator.upstream.remote")
    @patch("investigator.workspace.evidence.source_context")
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
        with patch("investigator.workspace.evidence.os.open", side_effect=PermissionError()):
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
                with patch("investigator.workspace.evidence.os." + operation, side_effect=PermissionError()):
                    response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(self.run)))
                self.assertEqual(response.status_code, 403)
                self.assertIn("查案服務帳號", response.json["error"])
        self.assertEqual(self.api("GET", "cases").json, [])
        source.assert_not_called()
        remote.assert_not_called()

    @patch("investigator.upstream.remote")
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

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote", return_value={"id":"session"})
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

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote", return_value={"id":"session"})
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

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote", return_value={"id": "session"})
    def test_optional_case_feedback(self, remote, source):
        self.mapping()
        self.user()
        created = self.api("POST", "cases", data=dict(text="test", program="demo", folder=str(self.run))).json
        path = "cases/%d" % created["id"]
        def rate(outcome):
            return self.api("PUT", path + "/feedback", json={"outcome": outcome})
        self.assertIsNone(created["feedback"])
        self.assertEqual(rate("resolved").status_code, 409)
        remote.return_value = {"parts": [{"type": "text", "text": "answer"}]}
        self.assertEqual(self.api("POST", path + "/turn").status_code, 204)
        self.assertEqual(rate("typo").status_code, 400)
        for outcome in ("partial", "resolved", None, "unresolved"):
            self.assertEqual(rate(outcome).status_code, 200)
            self.assertEqual(self.api("GET", path).json["feedback"], outcome)
        for admin in (False, True):
            self.user(2, admin)
            self.assertFalse(self.api("GET", path).json["can_rate"])
            self.assertEqual(rate("resolved").status_code, 403)
        self.user()
        self.assertEqual(self.api("POST", path + "/turn", data={"text": "再問"}).status_code, 204)
        self.assertEqual(self.api("GET", path).json["feedback"], "unresolved")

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
