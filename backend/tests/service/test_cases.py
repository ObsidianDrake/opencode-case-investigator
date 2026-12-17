import io
import sqlite3
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from investigator.workspace.evidence import WorkspaceError, allocate_workspace, prepare, write_image
from .fixture import ServiceFixture


class CasesTests(ServiceFixture):
    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote")
    def test_run_folder_blocks_turns_without_losing_history(self, remote, source):
        self.mapping()
        self.user()
        answer = {"parts": [{"type": "text", "text": "ok"}]}
        remote.side_effect = [{"id": "ses_folder"}, answer, {"title": "folder check"}, answer]
        created = self.api("POST", "cases", data=dict(text="test", program="demo", folder=str(self.run))).json
        path = "cases/%d" % created["id"]
        check = path + "/run-folder"
        turn = path + "/turn"
        self.assertEqual(self.api("GET", check).status_code, 204)
        self.run.rmdir()
        self.assertEqual(self.api("POST", turn).status_code, 422)
        self.assertEqual(self.api("POST", turn, data={"action": "continue"}).status_code, 422)
        self.assertEqual(remote.call_count, 1)
        self.assertEqual(source.call_count, 1)
        self.run.mkdir(mode=0o550)
        self.assertEqual(self.api("POST", turn).status_code, 204)
        history = self.api("GET", path).json["messages"]
        source.reset_mock()
        remote.reset_mock()

        def verify_blocked(reason):
            status = self.api("GET", check)
            self.assertEqual(status.status_code, 422)
            self.assertIn(reason, status.json["error"])
            response = self.api("POST", turn, data=dict(text="blocked"))
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json, status.json)
            self.assertEqual(response.json["code"], "run_folder_unavailable")
            self.assertEqual(self.api("GET", path).json["messages"], history)
            self.assertIsNone(self.api("GET", path + "/activity").json["turn_id"])
            with sqlite3.connect(self.root / "state/cases.sqlite") as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM usage_questions").fetchone()[0], 1)
            source.assert_not_called()
            remote.assert_not_called()

        self.run.rmdir()
        verify_blocked("找不到")
        self.user(2, True)
        verify_blocked("找不到")
        self.user(2)
        self.assertEqual(self.api("GET", check).status_code, 403)
        self.assertEqual(self.api("POST", turn, data=dict(text="blocked")).status_code, 403)
        self.user()
        self.run.touch()
        verify_blocked("資料夾")
        self.run.unlink()
        self.run.symlink_to(self.root)
        verify_blocked("資料夾")
        self.run.unlink()
        self.run.mkdir(mode=0o550)
        with patch("investigator.workspace.evidence.os.access", return_value=False):
            verify_blocked("權限")
        with patch("investigator.workspace.evidence.os.scandir", side_effect=PermissionError):
            verify_blocked("權限")
        self.assertEqual(self.api("GET", check).status_code, 204)
        self.assertEqual(self.api("POST", turn, data=dict(text="restored")).status_code, 204)
        self.assertEqual(self.api("GET", path).json["messages"][-2]["body"], "restored")

    @patch("investigator.upstream.remote")
    def test_ordered_images_retry_restore_and_followup(self, remote):
        self.user(admin=True)
        self.api("POST", "programs", json=dict(name="demo", program_path=str(self.program_file)))
        png = b"\x89PNG\r\n\x1a\nfirst"
        jpg = b"\xff\xd8\xffsecond"

        def uploads(*data):
            return [(io.BytesIO(raw), "same.png") for raw in data]

        form = dict(program="demo", folder=str(self.run), text="比較第一張圖片與第二張圖片")
        invalid = self.api("POST", "cases", data=dict(form, image=uploads(png, b"bad")))
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("第 2 張", invalid.json["error"])
        remote.assert_not_called()
        answer = {"parts": [{"type": "text", "text": "ok"}]}
        remote.side_effect = [{"id": "ses_order"}, None, answer, {"title": "order"}, answer, [], True]
        created = self.api("POST", "cases", data=dict(form, image=uploads(png, jpg)))
        self.assertEqual(created.status_code, 201)
        path = "cases/%d" % created.json["id"]
        question = created.json["messages"][0]
        self.assertEqual([img.split(";")[0] for img in question["images"]], ["data:image/png", "data:image/jpeg"])
        self.assertEqual(self.api("POST", path + "/turn").status_code, 503)
        self.assertEqual(self.api("POST", path + "/turn").status_code, 204)

        def files(call, mid, extensions):
            parts = call.args[2]["parts"][1:]
            self.assertEqual(len(parts), len(extensions))
            paths = []
            for index, (part, ext) in enumerate(zip(parts, extensions), 1):
                instruction, filename = part["text"].splitlines()
                self.assertIn(f"第 {index} 張", instruction)
                self.assertIn("read", instruction)
                self.assertEqual(Path(filename).name, f"message-{mid}-{index:03d}.{ext}")
                paths.append(Path(filename))
            return paths

        first = files(remote.call_args_list[1], question["id"], ["png", "jpg"])
        self.assertEqual(first, files(remote.call_args_list[2], question["id"], ["png", "jpg"]))
        self.assertEqual([p.read_bytes() for p in first], [png, jpg])
        first[1].unlink()
        followup = dict(text="再比較一次", image=uploads(jpg, png))
        self.assertEqual(self.api("POST", path + "/turn", data=followup).status_code, 204)
        messages = self.api("GET", path).json["messages"]
        self.assertEqual(messages[0], question)
        self.assertEqual(messages[2]["images"], question["images"][::-1])
        second = files(remote.call_args_list[4], messages[2]["id"], ["jpg", "png"])
        self.assertEqual([p.read_bytes() for p in first + second], [png, jpg, jpg, png])
        self.assertEqual(self.api("DELETE", path).status_code, 204)
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM message_images").fetchone()[0], 0)

    def test_workspace_root_capacity_and_empty_cleanup(self):
        small, missing, chosen = [self.root / name for name in ("small", "missing", "chosen")]
        small.mkdir()
        chosen.mkdir()
        empty = chosen / ("case-investigator-" + "1" * 32)
        nonempty = chosen / ("case-investigator-" + "2" * 32)
        unrelated = chosen / "case-investigator-other"
        link = chosen / ("case-investigator-" + "3" * 32)
        for directory in (empty, nonempty, unrelated):
            directory.mkdir()
        (nonempty / ".hidden").touch()
        link.symlink_to(unrelated)
        with patch(
                "investigator.workspace.evidence.shutil.disk_usage",
                side_effect=lambda path: SimpleNamespace(free=1024**3 - int(path == small))):
            for invalid in (small, missing, link):
                with self.assertRaises(WorkspaceError):
                    allocate_workspace(invalid)
            result = allocate_workspace(chosen)
            second = allocate_workspace(chosen)
        self.assertEqual(result.parent, chosen)
        self.assertNotEqual(second, result)
        self.assertTrue(result.is_dir())
        self.assertFalse(empty.exists())
        self.assertFalse(missing.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue((nonempty / ".hidden").exists())
        self.assertTrue(unrelated.is_dir())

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
        private = self.run / "private run"
        private.mkdir(mode=0o700)
        with patch("investigator.workspace.evidence.os.open", side_effect=PermissionError()):
            response = self.api("POST", "cases", data=dict(text="失敗", program="demo", folder=str(private)))
        self.assertEqual(response.status_code, 403)
        self.assertIn("查案服務帳號", response.json["error"])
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
        self.assertTrue(created["can_rate"])
        self.assertIsNone(created["feedback"])
        self.assertEqual(rate("resolved").status_code, 409)
        remote.return_value = {"parts": [{"type": "text", "text": "answer"}]}
        self.assertEqual(self.api("POST", path + "/turn").status_code, 204)
        self.assertEqual(rate("typo").status_code, 400)
        for outcome in ("partial", "resolved", None, "unresolved"):
            self.assertEqual(rate(outcome).status_code, 200)
            for admin in (False, True):
                self.user(2, admin)
                detail = self.api("GET", path).json
                self.assertEqual(detail["feedback"], outcome)
                self.assertEqual(self.api("GET", "cases").json[0]["feedback"], outcome)
                refreshed = self.api("GET", "session-status?include=cases").json["cases"]
                self.assertEqual(refreshed[0]["feedback"], outcome)
                self.assertEqual(self.api("GET", path + "/activity").json["feedback"], outcome)
                self.assertFalse(detail["can_rate"])
                self.assertEqual(detail["can_reply"], admin)
                for attempt in ("resolved", None):
                    self.assertEqual(rate(attempt).status_code, 403)
            self.user()
            self.assertEqual(self.api("GET", path).json["feedback"], outcome)
        self.user(2, True)
        self.assertEqual(self.api("POST", path + "/turn", data={"text": "管理員接手"}).status_code, 204)
        self.assertEqual(rate(None).status_code, 403)
        self.assertEqual(self.api("GET", path).json["feedback"], "unresolved")
        self.user()
        self.assertEqual(rate("resolved").status_code, 200)
        self.assertEqual(self.api("POST", path + "/turn", data={"text": "再問"}).status_code, 204)
        self.assertEqual(self.api("GET", path).json["feedback"], "resolved")

    @patch("investigator.workspace.evidence.source_context", return_value=("revision", "source"))
    @patch("investigator.upstream.remote", return_value={"id": "ses_reminder"})
    def test_feedback_reminders(self, remote, source):
        self.mapping()
        self.user()
        created = self.api("POST", "cases", data=dict(text="test", program="demo", folder=str(self.run))).json
        path = "cases/%d" % created["id"]

        def reminders():
            with self.client.session_transaction(path=self.prefix + "/") as session:
                session["invite_feedback"] = True
            return self.api("GET", "me?include=feedback-reminders").json["reminders"]

        def mute(value):
            return self.api("PUT", path + "/feedback-reminder", json={"muted": value}).status_code

        self.assertEqual(reminders(), [])
        remote.return_value = {"parts": [{"type": "text", "text": "answer"}]}
        self.assertEqual(self.api("POST", path + "/turn").status_code, 204)
        rows = reminders()
        self.assertEqual([r["id"] for r in rows], [created["id"]])
        self.assertTrue(rows[0]["asked_at"])
        with self.client.application.extensions["turns"].track(created["id"]):
            self.assertEqual(reminders(), [])
        for admin in (False, True):
            self.user(2, admin)
            self.assertEqual(reminders(), [])
            self.assertEqual(mute(True), 403)
        self.user()
        self.assertEqual(mute("false"), 400)
        self.assertEqual(mute(True), 204)
        self.assertEqual(reminders(), [])
        self.assertIsNone(self.api("GET", path).json["feedback"])
        self.assertEqual(mute(False), 204)
        self.assertEqual(reminders(), rows)
        self.assertEqual(self.api("PUT", path + "/feedback", json={"outcome": "partial"}).status_code, 200)
        self.assertEqual(reminders(), [])

    @patch("investigator.upstream.remote")
    def test_followup_recreates_cleaned_workspace_and_records_new_revision(self, remote):
        repo = self.root / "repos/samples/demo.git"
        repo.mkdir(parents=True)
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()
        git("init", "-q", "-b", "main")
        def commit(text):
            (repo / "demo.py").write_text(text)
            git("add", "demo.py")
            git("-c", "user.name=Test", "-c", "user.email=test@invalid", "commit", "-qm", text)
            return git("rev-parse", "HEAD")
        first = commit("first")
        from app import create_app
        self.client = create_app(dict(self.env, GITEA_BASE=str(repo.parents[1]))).test_client()
        self.mapping()
        remote.side_effect = [{"id": "ses_long"}, {"parts":[{"type":"text","text":"ok"}]}, {"title":"title"},
                              {"parts":[{"type":"text","text":"ok"}]}, {"title":"title"}]
        self.run.chmod(0o550)
        form = dict(text="first", program="demo", folder=str(self.run),
                    image=(io.BytesIO(b"\x89PNG\r\n\x1a\nmock"), "test.png"))
        result = self.api("POST", "cases", data=form)
        self.assertEqual(result.status_code, 201)
        url = "cases/%d/turn" % result.json["id"]
        self.assertEqual(self.api("POST", url).status_code, 204)
        with sqlite3.connect(self.root / "state/cases.sqlite") as db:
            old = Path(db.execute("SELECT workspace FROM cases").fetchone()[0])
            shutil.rmtree(old)
            second = commit("second")
            self.assertEqual(self.api("POST", url, data=dict(text="follow-up")).status_code, 204)
            workspace, rev, sid = db.execute("SELECT workspace, revision, sid FROM cases").fetchone()
            self.assertEqual((rev, sid), (first, "ses_long"))
            self.assertNotEqual(Path(workspace), old)
            self.assertEqual((Path(workspace)/"source/demo.py").read_text(), "second")
            self.assertTrue(list((Path(workspace)/"attachments").glob("*.png")))
            revisions = db.execute("SELECT source_revision FROM messages WHERE author!='@agent' ORDER BY id").fetchall()
            self.assertEqual(revisions, [(first,), (second,)])
            new_root = self.root / "new-share"
            new_root.mkdir()
            self.client = create_app(dict(self.env, GITEA_BASE=str(repo.parents[1]),
                                          WORKSPACE_ROOT=str(new_root))).test_client()
            self.user(admin=True)
            remote.side_effect = [{"parts":[{"type":"text","text":"ok"}]}, {"title":"title"}]
            self.assertEqual(self.api("POST", url, data=dict(text="after move")).status_code, 204)
            moved, sid = db.execute("SELECT workspace, sid FROM cases").fetchone()
            self.assertEqual((Path(moved).parent, sid), (new_root, "ses_long"))
            self.assertTrue(Path(workspace).is_dir())
            self.assertTrue(list((Path(moved)/"attachments").glob("*.png")))
            self.assertEqual((Path(moved)/"source/demo.py").read_text(), "second")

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
            with prepare(self.env["WORKSPACE_ROOT"], self.root, str(self.root/"repos"),
                         ("samples/demo","main",""), "demo", None) as prepared:
                snap = Path(prepared["workspace"])
                rev, text = prepared["revision"], prepared["source"]
                self.assertEqual(snap.parent, self.root / "tmp")
                self.assertTrue((snap/"source"/".git").is_dir())
                self.assertEqual((snap/"source"/"run").stat().st_mode & 0o777, 0o770)
                self.assertEqual((snap/"source"/"helper.py").stat().st_mode & 0o777, 0o660)
                self.assertEqual(self.program_file.stat().st_mode & 0o777, 0o600)
                for path in (snap, *snap.rglob("*")):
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
