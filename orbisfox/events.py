"""A tiny publish/subscribe hub. Every open panel (browser window) gets its own queue and receives
events as Server-Sent Events."""
import json
import queue
import threading


class Hub:
    def __init__(self):
        self._lock = threading.Lock()
        self._subs = set()
        self._windows = {}   # queue -> the window id the page sent (one per open panel window)

    def subscribe(self, window=None):
        q = queue.Queue(maxsize=5000)
        with self._lock:
            self._subs.add(q)
            self._windows[q] = window or f"q{id(q)}"
        self._publish_windows()
        return q

    def unsubscribe(self, q):
        with self._lock:
            known = q in self._subs
            self._subs.discard(q)
            self._windows.pop(q, None)
        if known:
            self._publish_windows()

    @property
    def windows(self):
        """How many different panel windows are connected. A window that reconnects sends the same
        id, so its old, not yet noticed connection doesn't count twice."""
        with self._lock:
            return len(set(self._windows.values()))

    def _publish_windows(self):
        self.publish("windows", {"count": self.windows})

    def publish(self, kind, data):
        msg = (kind, json.dumps(data, separators=(",", ":"), default=str))
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:   # a stalled client; drop it rather than block the server
                self.unsubscribe(q)

    @property
    def clients(self):
        with self._lock:
            return len(self._subs)
