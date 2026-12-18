from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    """Small in-process limiter (single-process deployment). `hit` returns False when the limit is exceeded."""

    def __init__(self, max_events: int, window_seconds: float = 60.0, clock=time.monotonic):
        self.max, self.window, self.clock = max_events, window_seconds, clock
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            q = self._events[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.max:
                return False
            q.append(now)
            if len(self._events) > 10000:                      # bound memory
                for k in [k for k, v in self._events.items() if not v][:5000]:
                    self._events.pop(k, None)
            return True
