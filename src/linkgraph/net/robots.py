"""robots.txt rules and politeness: one request per host at a time."""
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from protego import Protego

from ..errors import LinkGraphError
from ..urls import origin_of
from .client import Client

TOKEN = "link-graph"
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
CACHE_FOR = timedelta(hours=24)


class Robots:
    """Thread-safe. Database reads and writes are left to the caller: ``cached`` in,
    ``changed`` out."""

    def __init__(self, client: Client, cached: dict[str, dict] | None = None,
                 now=lambda: datetime.now(UTC)):
        self.client = client
        self.now = now
        self.cache = dict(cached or {})
        self.changed: dict[str, tuple[str, str | None, str]] = {}
        self._parsed: dict[str, Protego] = {}
        self._lock = threading.Lock()
        self._causes: dict[str, str] = {}

    def check(self, url: str) -> float:
        """Raise if robots rules forbid ``url``; otherwise return the pause to leave."""
        origin = origin_of(url)
        state, parser = self._rules(origin)
        if state == "unreachable":
            cause = self._causes.get(origin)
            raise LinkGraphError("robots_unreachable", "The robots rules could not be read"
                                 + (f". {cause}" if cause else ""))
        if parser is None:
            return self.client.limits.host_delay
        if not parser.can_fetch(url, TOKEN):
            raise LinkGraphError("robots_blocked", "The site's robots rules exclude this page")
        delay = parser.crawl_delay(TOKEN)
        base = self.client.limits.host_delay
        return min(float(delay), self.client.limits.max_crawl_delay) if delay else base

    def _fresh(self, row: dict) -> bool:
        try:
            fetched = datetime.strptime(row["robots_fetched_at"], _STAMP).replace(tzinfo=UTC)
        except (TypeError, ValueError, KeyError):
            return False
        return self.now() - fetched < CACHE_FOR

    def _rules(self, origin: str) -> tuple[str, Protego | None]:
        with self._lock:
            row = self.cache.get(origin)
        if not (row and self._fresh(row)):
            row = self._download(origin, row)
        if row["robots_state"] != "ok":
            return row["robots_state"], None
        with self._lock:
            if origin not in self._parsed:
                self._parsed[origin] = Protego.parse(row["robots_body"] or "")
            return "ok", self._parsed[origin]

    def _download(self, origin: str, stale: dict | None) -> dict:
        state, body = "unreachable", None
        try:
            reply = self.client.get(origin + "/robots.txt",
                                    max_bytes=self.client.limits.max_robots_bytes)
        except LinkGraphError as exc:
            if exc.code in ("private_address", "network_blocked"):
                raise
            self._causes[origin] = exc.message
            reply = None
        if reply is not None and 200 <= reply.status < 300:
            state, body = "ok", reply.body.decode("utf-8", "replace")
        elif reply is not None and 400 <= reply.status < 500:
            state = "none"
        elif stale and stale.get("robots_state") in ("ok", "none"):
            return stale                 # keep using the old copy while the site is down
        stamp = self.now().strftime(_STAMP)
        row = {"robots_state": state, "robots_body": body, "robots_fetched_at": stamp}
        with self._lock:
            self.cache[origin] = row
            self._parsed.pop(origin, None)
            if state != "unreachable":
                self.changed[origin] = (state, body, stamp)
        return row


class HostPacer:
    """Holds a host while one request runs, then waits out its delay before the next."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self.sleep = sleep
        self.clock = clock
        self._locks: dict[str, threading.Lock] = {}
        self._ready: dict[str, float] = {}
        self._guard = threading.Lock()

    @contextmanager
    def turn(self, origin: str):
        with self._guard:
            lock = self._locks.setdefault(origin, threading.Lock())
        with lock:
            wait = self._ready.get(origin, 0) - self.clock()
            if wait > 0:
                self.sleep(wait)
            pause = [0.0]
            try:
                yield pause              # the caller sets pause[0] once it knows the delay
            finally:
                self._ready[origin] = self.clock() + pause[0]
