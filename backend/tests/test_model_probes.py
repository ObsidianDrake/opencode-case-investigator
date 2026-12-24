import io
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from investigator.investigations import model_probes as probes


class ModelProbeTests(unittest.TestCase):
    config = {"gateway": {"url": "https://example.invalid/v1/chat/completions"}}

    def test_targets_validate_and_resolve_headers(self):
        for invalid in (None, {"a/b": {}}, {"a": {"url": "file:///temp"}},
                        {"a": {"url": "http://name:secret@host/path"}},
                        {"a": dict(self.config["gateway"], headers={"X-User": "x\nInjected: y"})}):
            with self.assertRaises(ValueError):
                probes.probe_targets(invalid)
        config = {"gateway": dict(self.config["gateway"], headers={"X-User": "{env:PROBE_USER}"})}
        with patch.dict(os.environ, PROBE_USER=""):
            with self.assertRaises(ValueError):
                probes.probe_targets(config)
        with patch.dict(os.environ, PROBE_USER="service"):
            self.assertEqual(probes.probe_targets(config)["gateway"][1], {"X-User": "service"})

    @patch.object(probes, "first_text")
    def test_same_thresholds_rolling_estimate_and_timeout(self, measure):
        self.assertEqual(probes.INTERVAL, 180)
        service = probes.ModelProbes(self.config)
        for i, (seconds, level) in enumerate([(2.99, 1), (3, 2), (9.99, 2), (10, 3), (29.99, 3),
                                               (30, 4), (59.99, 4), (60, 5)]):
            name = "gateway/model%d" % i
            measure.return_value = seconds
            service._measure(name)
            self.assertEqual(service.status(name), dict(first_text_seconds=seconds, level=level))
        name = "gateway/vendor/fast"
        measure.side_effect = [1, 2, 120, 4, TimeoutError(), 1, ValueError("sensitive")]
        for expected in (1, 1.5, 2, 4):
            service._measure(name)
            self.assertEqual(service.status(name)["first_text_seconds"], expected)
        with self.assertLogs(probes.logger, "WARNING") as logs:
            service._measure(name)
        self.assertIn("timeout model=gateway/vendor/fast level=5", logs.output[0])
        self.assertEqual(service.status(name), dict(first_text_seconds=None, level=5))
        service._measure(name)
        self.assertEqual(service.status(name)["level"], 2)
        with self.assertLogs(probes.logger, "WARNING") as logs:
            service._measure(name)
        self.assertNotIn("sensitive", str(logs.output))
        self.assertEqual(service.status(name), dict(first_text_seconds=None, level=None))

    def test_multiline_event_and_explicit_upstream_timeout(self):
        payload = (b": ping\n\ndata: \n\ndata: {\"choices\":\n"
                   b'data: [{"delta":{"content":"OK"}}]}\n\n')
        self.assertTrue(probes.has_text(io.BytesIO(payload), time.monotonic() + 1))
        with self.assertRaises(TimeoutError):
            probes.has_text(io.BytesIO(b'data: {"error":{"type":"timeout"}}\n\n'), time.monotonic() + 1)

    def test_stream_waits_for_visible_text_and_limits_total_time(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers["X-User"], data))
                mode = data["model"]
                self.send_response(504 if mode == "timeout" else 200)
                self.end_headers()
                if mode == "timeout":
                    return
                try:
                    for delta in ({"role": "assistant"}, {"reasoning_content": "thinking"}, {"content": " "}):
                        payload = json.dumps({"choices": [{"delta": delta}]}).encode()
                        self.wfile.write(b"data: " + payload + b"\n\n")
                    if mode == "heartbeat":
                        for _ in range(100):
                            self.wfile.write(b": keep-alive\n\n")
                            time.sleep(0.02)
                    if mode == "vendor/fast":
                        self.wfile.write(b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n')
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            url = "http://127.0.0.1:%d/v1/chat/completions" % server.server_port
            target = probes.probe_targets({"gateway": dict(url=url, headers={"X-User": "tester"})})["gateway"]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.assertGreater(probes.first_text(target, "vendor/fast"), 0)
                path, user, body = received[0]
                self.assertEqual((path, user, body["model"]), ("/v1/chat/completions", "tester", "vendor/fast"))
                self.assertTrue(body["stream"])
                self.assertEqual(body["max_tokens"], 256)
                with self.assertRaises(ValueError):
                    probes.first_text(target, "empty")
                for mode in ("timeout", "heartbeat"):
                    with self.assertRaises(TimeoutError):
                        probes.first_text(target, mode, timeout=0.2)
            finally:
                server.shutdown()
