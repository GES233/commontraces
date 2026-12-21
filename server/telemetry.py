"""Counts for the people who run the site: which pages are read, where visitors came
from, and how far people get between the install and a published trace.

The events go to PostHog from this server. No PostHog script is loaded in a visitor's
browser and no cookie is set for it; a copy button tells this server it was pressed.
PostHog is sent no IP address, username, email, trace id, title or trace text: a
visitor is a keyed hash of their address that changes every day, a page is its route
(/item/{iid}), and a query string is dropped but for its utm tags. `count` in app.py
is where each event is made.

Set CP_POSTHOG_KEY to a project key (phc_...) to turn it on, and CP_POSTHOG_HOST for a
project that isn't on PostHog's US cloud. Without the key nothing is recorded or sent.
"""
from __future__ import annotations

import collections
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request

KEY = os.environ.get("CP_POSTHOG_KEY", "").strip()
HOST = (os.environ.get("CP_POSTHOG_HOST", "").strip() or "https://us.i.posthog.com").rstrip("/")
EVERY = 5.0  # seconds between sends
BATCH = 500  # events in one request
SESSION_IDLE = 30 * 60  # a visit ends after this long with nothing from the visitor
SESSION_MAX = 12 * 3600  # PostHog takes one session id for a day at most

_lock = threading.Lock()
_queue: collections.deque = collections.deque(maxlen=10_000)  # when PostHog is down, the oldest are dropped
_sessions: dict[str, tuple[str, float, float]] = {}  # visitor -> (session id, when it started, when last seen)
_thread: threading.Thread | None = None

# Crawlers and link previews that call themselves a browser.
_NOT_A_PERSON = re.compile(r"bot|crawl|spider|slurp|preview|headless|lighthouse|facebookexternalhit|\+https?://", re.I)


def on() -> bool:
    return bool(KEY)


def crawler(ua: str) -> bool:
    return bool(_NOT_A_PERSON.search(ua))


def browser(ua: str) -> bool:
    """Whether a page view came from a person's browser. Crawlers, link previews, curl and
    the cli also ask for pages; counting those would bury the visits."""
    return ua.startswith("Mozilla/") and not crawler(ua)


def visitor(secret: str, ip: str, now: float | None = None) -> str:
    """One visitor for one day. It's a keyed hash, so the address can't be worked back out
    of it, and tomorrow the same address gives another id. A browser and a cli at the same
    address get the same one, which is how a visit and the install after it line up."""
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    return "v_" + hmac.new(secret.encode(), f"{day} {ip}".encode(), hashlib.sha256).hexdigest()[:24]


def _uuid7(ms: int) -> str:
    """PostHog only takes a session id in this form: the time, then random bits."""
    n = (ms & (2 ** 48 - 1)) << 80 | 7 << 76 | secrets.randbits(12) << 64 | 2 << 62 | secrets.randbits(62)
    h = f"{n:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def session(who: str, now: float) -> str:
    """The id of this visitor's current visit. It lives in this process only."""
    with _lock:
        s = _sessions.get(who)
        if not s or now - s[2] > SESSION_IDLE or now - s[1] > SESSION_MAX:
            if len(_sessions) > 5000:  # forget the visits that have ended
                for k in [k for k, v in _sessions.items() if now - v[2] > SESSION_IDLE]:
                    del _sessions[k]
            s = (_uuid7(int(now * 1000)), now, now)
        _sessions[who] = (s[0], s[1], now)
        return s[0]


def capture(event: str, who: str, props: dict | None = None, now: float | None = None) -> None:
    """Queue one event. It returns at once; a thread sends the queue every few seconds."""
    if not on():
        return
    now = time.time() if now is None else now
    p = {k: v for k, v in (props or {}).items() if v is not None and v != ""}
    # No person profile is kept for a visitor, and PostHog doesn't look up where this server is.
    p.update({"$process_person_profile": False, "$geoip_disable": True, "$lib": "commontraces-server",
              "$session_id": session(who, now)})
    stamp = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat()
    with _lock:
        _queue.append({"event": event, "distinct_id": who, "properties": p, "timestamp": stamp})
    _start()


def _start() -> None:
    global _thread
    with _lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, daemon=True, name="telemetry")
            _thread.start()


def _run() -> None:
    while True:
        time.sleep(EVERY)
        try:
            while flush() == BATCH:
                pass
        except Exception as e:  # a bad batch must not end the thread
            print(f"telemetry: {type(e).__name__}", file=sys.stderr, flush=True)


def flush() -> int:
    """Send what's queued, one request's worth. Returns how many events it took off the
    queue. They are not put back if the send fails: a count is not worth a retry storm."""
    with _lock:
        batch = [_queue.popleft() for _ in range(min(BATCH, len(_queue)))]
    if batch:
        _post(json.dumps({"api_key": KEY, "batch": batch}).encode())
    return len(batch)


def _post(body: bytes) -> bool:
    """True if PostHog took the batch. Never raises, and never writes the key to the log."""
    req = urllib.request.Request(HOST + "/batch/", body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "commontraces-site/1"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        print(f"telemetry: PostHog answered {e.code}", file=sys.stderr, flush=True)
    except (OSError, ValueError) as e:
        print(f"telemetry: {type(e).__name__}", file=sys.stderr, flush=True)
    return False
