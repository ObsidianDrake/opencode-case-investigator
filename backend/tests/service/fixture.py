import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import create_app


NATIVE_COMMANDS = [dict(permission="bash", pattern=cmd + " *", action="allow")
                   for cmd in ("git", "/usr/bin/git", "/usr/bin/curl", "lsb_release", "/usr/bin/lsb_release")]


class ServiceFixture(unittest.TestCase):
    prefix = "/tools/cases"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        temp_root = self.root / "tmp"
        temp_root.mkdir()
        roots = patch("investigator.workspace.evidence.TEMP_ROOTS", (temp_root,))
        roots.start()
        self.addCleanup(roots.stop)
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)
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

    def mapping(self):
        self.user(admin=True)
        data = dict(name="demo",program_path=str(self.program_file),repo="samples/demo",branch="main",entry="demo.py")
        self.assertEqual(self.api("POST","programs",json=data).status_code,204)
