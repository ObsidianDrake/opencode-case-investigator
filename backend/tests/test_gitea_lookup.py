import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from evidence import WorkspaceError, workspace_operation


class GiteaLookupTests(unittest.TestCase):
    def test_authenticated_get_is_scoped_and_does_not_follow_redirects(self):
        requests = []
        status = 200
        body = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/unexpected")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, fmt, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as folder:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            base = "http://127.0.0.1:%d/gitea" % server.server_port
            def query(command, repo="sample/demo"):
                return workspace_operation("gitea_lookup", dict(base=base, repo=repo, query=command))
            with patch("evidence.Path.home", return_value=Path(folder)):
                with self.assertRaisesRegex(WorkspaceError, "gitea_token"):
                    query("GITEA_GET issue 12")
                token = Path(folder, ".gitea_token")
                token.write_text("line1\nline2\n")
                with self.assertRaisesRegex(WorkspaceError, "一行"):
                    query("GITEA_GET issue 12")
                token.write_text("test-credential\n")
                for invalid in ("GITEA_GET pr 0", "GITEA_GET issue 2 9", "GITEA_GET comments ../2",
                                "GITEA_GET pr 1; curl anywhere", "GITEA_GET issue https://other.test/2"):
                    with self.assertRaises(WorkspaceError):
                        query(invalid)
                with self.assertRaises(WorkspaceError):
                    query("GITEA_GET pr 1", "../demo")
                self.assertEqual(requests, [])
                for kind, suffix in (("pr", "pulls/12"), ("issue", "issues/12"),
                                     ("comments", "issues/12/comments?limit=10&page=2"),
                                     ("commits", "pulls/12/commits?limit=10&page=2")):
                    paged = kind in ("comments", "commits")
                    body = [{"body": "discussion"}] if paged else {"title": "design"}
                    result = query("GITEA_GET %s 12%s" % (kind, " 2" if paged else ""))
                    self.assertEqual(requests[-1], ("/gitea/api/v1/repos/sample/demo/" + suffix, "token test-credential"))
                    self.assertEqual(result["records"], body if paged else [body])
                    self.assertEqual(result.get("next_page"), 3 if paged else None)
                for status in (302, 401, 403, 404):
                    count = len(requests)
                    with self.assertRaisesRegex(WorkspaceError, "HTTP %d" % status):
                        query("GITEA_GET pr 12")
                    self.assertEqual(len(requests), count + 1)
