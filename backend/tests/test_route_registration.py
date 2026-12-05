import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.request import urlopen

import yaml


class RouteRegistrationTests(unittest.TestCase):
    def test_startup_with_route_api(self):
        requests = []
        status = 201

        class Handler(BaseHTTPRequestHandler):
            def do_PUT(self):
                requests.append((self.path, self.headers.get("Authorization"),
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(status)
                self.end_headers()

        with HTTPServer(("127.0.0.1", 0), Handler) as api, TemporaryDirectory() as tmp:
            thread = threading.Thread(target=api.serve_forever, daemon=True)
            thread.start()
            try:
                root = Path(__file__).resolve().parents[2]
                config = yaml.safe_load((root / "config.example.yml").read_text())
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    config["server"]["port"] = listener.getsockname()[1]
                config["server"].update(state_dir=tmp, prefix="/tools/cases")
                config["gitea"].update(client_id="test", client_secret="test")
                path = Path(tmp) / "config.yml"
                for enabled, status in [(False, 201), (True, 201), (True, 409)]:
                    with self.subTest(enabled=enabled, status=status):
                        requests.clear()
                        config["server"]["traefik-api"] = dict(enable=enabled, token="test-token",
                                                               url="http://127.0.0.1:%d/manage" % api.server_port)
                        path.write_text(yaml.safe_dump(config))
                        command = [sys.executable, str(root / "backend/run_api.py"), "--config", str(path)]
                        with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as proc:
                            try:
                                if status == 409:
                                    log = proc.communicate(timeout=10)[1]
                                    self.assertNotEqual(proc.returncode, 0)
                                    self.assertIn("HTTP 409", log)
                                    self.assertNotIn("test-token", log)
                                    continue
                                for line in proc.stderr:
                                    if "Serving on " in line:
                                        origin = line.split("Serving on ")[1].strip()
                                        break
                                else:
                                    self.fail("Service exited before listening")
                                self.assertEqual(origin, "http://127.0.0.1:%d" % config["server"]["port"])
                                with urlopen(origin + "/tools/cases/", timeout=3) as response:
                                    self.assertEqual(response.status, 200)
                                expected = dict(pathPrefix="/tools/cases", probePath="/tools/cases/",
                                                stripPrefix=False, upstreams=[origin])
                                self.assertEqual(requests, [("/manage/v1/routes/case-investigator",
                                                             "Bearer test-token", expected)] if enabled else [])
                            finally:
                                proc.terminate()
            finally:
                api.shutdown()
                thread.join()
