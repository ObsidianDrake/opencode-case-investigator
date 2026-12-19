import threading
import time
import uuid
from contextlib import contextmanager

from flask import current_app
from werkzeug.exceptions import ServiceUnavailable


class TurnRegistry:
    def __init__(self):
        # Leave Waitress workers available for abort and status requests.
        self.slots = threading.BoundedSemaphore(10)
        self.lock = threading.Lock()
        self.active = {}

    @contextmanager
    def track(self, cid):
        # The caller holds the case lock for this entire lifecycle.
        active = dict(started=time.monotonic(), dispatch=None,
                      id=uuid.uuid4().hex, reasoning={}, message_id=None, lock=threading.Lock(),
                      sending=False, stopped=threading.Event(), finished=False)
        if not self.slots.acquire(blocking=False):
            raise ServiceUnavailable("查案服務忙碌，請稍後重新取得回覆。")
        with self.lock:
            self.active[cid] = active
        try:
            yield active
        finally:
            with self.lock:
                del self.active[cid]
            self.slots.release()

    def snapshot(self):
        # Copy immutable references only. The per-turn lock can be held by
        # a slow abort request and must not block the entire monitor.
        with self.lock:
            return [(cid, turn["started"], turn["dispatch"])
                    for cid, turn in self.active.items()
                    if not turn["finished"] and not turn["stopped"].is_set()]

    def get(self, cid):
        with self.lock:
            return self.active.get(cid)


def turns() -> TurnRegistry:
    return current_app.extensions["turns"]
