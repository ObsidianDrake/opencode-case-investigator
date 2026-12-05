import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from investigator.workspace.gitea_agent import CaseQueries


class AgentCurlTests(unittest.TestCase):
    def test_direct_private_issue_request(self):
        calls = []

        class Gitea(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"title":"private issue"}')

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Gitea) as server, tempfile.TemporaryDirectory() as home, ExitStack() as cleanup:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            cleanup.callback(worker.join)
            cleanup.callback(server.shutdown)
            base = "http://127.0.0.1:%d/gitea" % server.server_port
            with patch.dict(os.environ, GITEA_TOKEN="webservice-test-only"):
                prompt = CaseQueries(base, "Team/Demo").prompt()
            self.assertNotIn("webservice-test-only", prompt)
            command = prompt.splitlines()[-1].replace("Team/Demo/issues/123", "team/requests/issues/7/comments?page=2&limit=50")
            self.assertTrue(command.startswith("/usr/bin/curl "))
            self.assertIn('${GITEA_TOKEN}', command)
            self.assertNotIn("|", command)
            Path(home, ".gitea_token").write_text("cli-test-only\n")
            shell = shutil.which("tcsh") or "/bin/sh"
            result = subprocess.run([shell, "-fc", command], capture_output=True, timeout=5,
                                    env=dict(os.environ, HOME=home, GITEA_TOKEN="serve-test-only"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), b'{"title":"private issue"}\nHTTP 200')
            self.assertNotIn(b"serve-test-only", result.stderr)
            self.assertEqual(calls, [("/gitea/api/v1/repos/team/requests/issues/7/comments?page=2&limit=50",
                                      "token serve-test-only")])

    @unittest.skipUnless(shutil.which("tcsh"), "tcsh is required to verify undefined-variable handling")
    def test_missing_serve_token_stops_before_curl(self):
        env = os.environ.copy()
        env.pop("GITEA_TOKEN", None)
        command = CaseQueries("http://127.0.0.1:1", "team/demo").prompt().splitlines()[-1]
        result = subprocess.run(["tcsh", "-fc", command], capture_output=True, env=env, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"GITEA_TOKEN: Undefined variable", result.stderr)
        self.assertEqual(result.stdout, b"")
