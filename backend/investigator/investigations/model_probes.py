"""Shared first-visible-text estimates for the case intake form."""
import http.client
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from bisect import bisect_right
from statistics import median
from urllib.parse import urlsplit

from .model_settings import model_choices
from ..runtime import runtime

logger = logging.getLogger(__name__)
INTERVAL = 180
TIMEOUT = 180
THRESHOLDS = (3, 10, 30, 60)
MAX_CONCURRENT = 8


def expand_header(match):
    value = os.environ.get(match[1])
    if not value:
        raise ValueError("Missing model probe environment variable: " + match[1])
    return value


def probe_targets(config):
    """Only deployment settings can supply gateway URLs and service headers."""
    if not isinstance(config, dict):
        raise ValueError("opencode.model_probes requires a provider mapping")
    targets = {}
    for provider, item in config.items():
        if not isinstance(provider, str) or not re.fullmatch(r"[^/\s]+", provider) or not isinstance(item, dict):
            raise ValueError("Invalid opencode.model_probes provider")
        url = item.get("url")
        endpoint = urlsplit(url) if isinstance(url, str) else None
        if (not endpoint or endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or endpoint.username is not None or endpoint.fragment or endpoint.query
                or not endpoint.path or endpoint.port == 0):
            raise ValueError("Invalid opencode.model_probes URL")
        headers = item.get("headers", {})
        if not isinstance(headers, dict):
            raise ValueError("Invalid opencode.model_probes headers")
        resolved = {}
        for key, value in headers.items():
            if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", key)
                    or not isinstance(value, str)):
                raise ValueError("Invalid opencode.model_probes header")
            value = re.sub(r"\{env:([A-Za-z_][A-Za-z_0-9]*)\}", expand_header, value)
            if not value.isascii() or not value.isprintable():
                raise ValueError("Invalid opencode.model_probes header value")
            resolved[key] = value
        targets[provider] = (endpoint, resolved)
    return targets


def has_text(response, deadline):
    """Parse complete SSE events, including multiple data lines, within a size bound."""
    payload = bytearray()
    while time.monotonic() < deadline:
        line = response.readline(65537)
        if len(line) > 65536:
            break
        if line.startswith(b"data:"):
            payload.extend(line[5:])
            if len(payload) > 65536:
                break
        if line.strip():
            continue
        if payload:
            if payload.strip() == b"[DONE]":
                break
            try:
                event = json.loads(payload)
            except ValueError:
                event = None
            payload.clear()
            if not isinstance(event, dict):
                continue
            error = event.get("error")
            if error:
                if isinstance(error, dict) and any(str(error.get(key)).lower() in
                        {"408", "504", "timeout", "timeout_error", "request_timeout"}
                        for key in ("code", "type")):
                    raise TimeoutError
                break
            for choice in event.get("choices") or ():
                delta = choice.get("delta") if isinstance(choice, dict) else None
                text = delta.get("content") if isinstance(delta, dict) else None
                if isinstance(text, str) and text.strip():
                    return True
        if not line:
            break
    return False


def first_text(target, model, timeout=TIMEOUT):
    endpoint, headers = target
    body = json.dumps(dict(model=model, stream=True, max_tokens=256, messages=[
        dict(role="user", content="Test ID %s. Reply only with OK." % secrets.token_hex(4))
    ]))
    client = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection
    connection = client(endpoint.hostname, endpoint.port, timeout=min(timeout, 5))
    start = time.monotonic()
    deadline = start + timeout
    timer = None
    try:
        connection.connect()
        # A socket read timeout alone never fires on a stream sending heartbeats.
        sock = connection.sock
        sock.settimeout(timeout)

        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(max(0, deadline - time.monotonic()), interrupt)
        timer.daemon = True
        timer.start()
        connection.request("POST", endpoint.path, body, {
            **headers, "Content-Type": "application/json", "Accept": "text/event-stream"})
        with connection.getresponse() as response:
            if response.status in (408, 504):
                raise TimeoutError
            if response.status != 200:
                raise ValueError("Unexpected HTTP status")
            if has_text(response, deadline):
                elapsed = time.monotonic() - start
                if elapsed >= timeout:
                    raise TimeoutError
                return elapsed
        raise ValueError("Stream ended without text")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if isinstance(exc, (TimeoutError, socket.timeout)) or time.monotonic() >= deadline:
            raise TimeoutError from None
        raise
    finally:
        if timer:
            timer.cancel()
        connection.close()


class ModelProbes:
    """One scheduler per Waitress service. No database access during network I/O."""
    def __init__(self, config):
        self.targets = probe_targets(config)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.due = {}
        self.running = set()
        self.samples = {}
        self.results = {}

    def status(self, name):
        with self.lock:
            at, estimate, level = self.results.get(name, (None, None, None))
        if at is None or time.monotonic() - at > 2 * INTERVAL:
            return dict(first_text_seconds=None, level=None)
        return dict(first_text_seconds=estimate, level=level)

    def start(self, app):
        if self.targets:
            threading.Thread(target=self._schedule, args=(app,), name="model-probes", daemon=True).start()

    def settings_changed(self):
        self.wake.set()

    def stop(self):
        self.stopped.set()
        self.wake.set()

    def _schedule(self, app):
        while True:
            self.wake.clear()
            if self.stopped.is_set():
                return
            try:
                with app.app_context():
                    names = {item["id"] for site in runtime().sites for item in model_choices(site)[1]
                             if item["id"].split("/", 1)[0] in self.targets}
                delay = self._dispatch(names)
            except Exception:
                logger.exception("Model probe scheduling failed")
                delay = INTERVAL
            self.wake.wait(delay)

    def _dispatch(self, names):
        now = time.monotonic()
        with self.lock:
            for old in self.due.keys() - names - self.running:
                self.due.pop(old)
                self.results.pop(old, None)
                self.samples.pop(old, None)
            waiting = sorted(names - self.running, key=lambda name: self.due.get(name, 0))
            for name in waiting:
                if len(self.running) >= MAX_CONCURRENT:
                    break
                if self.due.get(name, 0) > now:
                    return self.due[name] - now
                self.due[name] = now + INTERVAL
                self.running.add(name)
                threading.Thread(target=self._measure, args=(name,), name="model-probe", daemon=True).start()
        return INTERVAL

    def _measure(self, name):
        provider, model = name.split("/", 1)
        seconds = level = None
        try:
            seconds = first_text(self.targets[provider], model)
        except TimeoutError:
            level = 5
            logger.warning("Model probe timeout model=%s level=5", name)
        except Exception as exc:
            # Never log headers, response bodies or provider exception messages.
            logger.warning("Model probe failed model=%s error=%s", name, type(exc).__name__)
        with self.lock:
            now = time.monotonic()
            if seconds is not None:
                samples = [(t, v) for t, v in self.samples.get(name, []) if now - t < 4 * INTERVAL]
                self.samples[name] = samples[-2:] + [(now, seconds)]
                seconds = median(v for _, v in self.samples[name])
                level = 1 + bisect_right(THRESHOLDS, seconds)
            self.results[name] = (now, seconds, level)
            self.running.discard(name)
        self.wake.set()
