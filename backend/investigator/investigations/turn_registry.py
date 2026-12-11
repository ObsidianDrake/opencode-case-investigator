import threading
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
        active = dict(id=uuid.uuid4().hex, reasoning={}, message_id=None, lock=threading.Lock(),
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

    def get(self, cid):
        with self.lock:
            return self.active.get(cid)


def turns() -> TurnRegistry:
    return current_app.extensions["turns"]
