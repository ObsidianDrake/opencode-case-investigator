import threading

from flask import current_app


class TurnRegistry:
    def __init__(self):
        # Leave Waitress workers available for abort and status requests.
        self.slots = threading.BoundedSemaphore(10)
        self.lock = threading.Lock()
        self.active = {}

    def get(self, cid):
        with self.lock:
            return self.active.get(cid)


def turns() -> TurnRegistry:
    return current_app.extensions["turns"]
