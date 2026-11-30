import os
import subprocess
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock

from gitea_agent import CURL_COMMAND, GiteaQuery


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
            gitea = GiteaQuery("http://127.0.0.1:%d/gitea" % server.server_port, "team/demo")
            path = "issues/7/comments?page=2&limit=50"
            command = CURL_COMMAND.replace("URL", gitea.prefix + path)
            self.assertTrue(gitea.allowed.fullmatch(command))
            token = Path(home, ".gitea_token")
            for content, expected in ((b"test-only\r\n", True), (b"two\nlines", False), (b"", False)):
                token.write_bytes(content)
                result = subprocess.run(["/bin/sh", "-c", command], capture_output=True, timeout=3,
                                        env=dict(os.environ, HOME=home))
                self.assertEqual(result.returncode == 0, expected)
                self.assertNotIn(b"test-only", result.stdout + result.stderr)
                if expected:
                    self.assertIn(b'{"title":"private issue"}\nHTTP 200', result.stdout)
            self.assertEqual(calls, [("/gitea/api/v1/repos/team/demo/" + path, "token test-only")])

    def test_approval_uses_full_command_session_turn_and_tool_input(self):
        gitea = GiteaQuery("https://code.example/gitea", "team/demo")
        row = dict(sid="ses_case", site="remote", session_directory="/run", workspace="/fallback")
        active = dict(lock=threading.Lock(), stopped=threading.Event(), sending=True, message_id="msg_user")
        request = dict(id="per_1", sessionID="ses_case", permission="bash",
                       tool=dict(messageID="msg_agent", callID="call_1"))
        for endpoint, expected in (("issues/9", "once"), ("pulls/9", "once"),
                                   ("pulls/9/commits?page=1&limit=50", "once"), ("issues/0", "reject"),
                                   ("../other/issues/9", "reject"), ("issues/9?token=1", "reject")):
            command = CURL_COMMAND.replace("URL", gitea.prefix + endpoint)
            part = dict(tool="bash", callID="call_1", state={"input": {"command": command}})
            message = dict(info={"parentID": "msg_user"}, parts=[part])
            oc = Mock(side_effect=[[dict(request, sessionID="ses_other"), request], message, True])
            gitea.respond(oc, row, "msg_user", active)
            self.assertEqual(oc.call_count, 3)
            self.assertEqual(oc.call_args.args[2]["reply"], expected)
            for call in oc.call_args_list:
                self.assertEqual(call.kwargs["site"], "remote")
                self.assertTrue(call.args[1].endswith("?directory=%2Frun"))
        good = CURL_COMMAND.replace("URL", gitea.prefix + "issues/1")
        for command, metadata, call_id in ((good + " | cat", good, "call_1"), (good, good + " >> output", "call_1"),
                                            (good, good, "different")):
            tool = dict(tool="bash", callID=call_id, state={"input": {"command": command}})
            oc = Mock(side_effect=[[dict(request, metadata=dict(command=metadata))],
                                   dict(info={"parentID": "msg_user"}, parts=[tool]), True])
            gitea.respond(oc, row, "msg_user", active)
            self.assertEqual(oc.call_args.args[2]["reply"], "reject")
        active["stopped"].set()
        oc = Mock(side_effect=[[request], dict(info={"parentID": "msg_user"}, parts=[])])
        gitea.respond(oc, row, "msg_user", active)
        self.assertEqual(oc.call_count, 2)
