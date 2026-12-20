"""The mail this site sends: a link to confirm an address, a link to reset a password,
and the reminder and news people tick a box for.

It goes to Resend's API over HTTPS, because Railway closes outbound SMTP below its
Pro plan. Set CP_RESEND_KEY and CP_MAIL_FROM (an address on a domain Resend has
verified) to turn it on. Without both, the site shows no email field anywhere and
never asks for an address.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

KEY = os.environ.get("CP_RESEND_KEY", "")
FROM = os.environ.get("CP_MAIL_FROM", "")
API = os.environ.get("CP_MAIL_API", "https://api.resend.com/emails")


def on() -> bool:
    return bool(KEY and FROM)


def send(to: str, subject: str, text: str, headers: dict | None = None) -> bool:
    """One plain-text message. True if the service took it. Never raises, and never
    writes the address or the text to the log."""
    if not on():
        return False
    body = {"from": FROM, "to": [to], "subject": subject, "text": text}
    if headers:
        body["headers"] = headers
    req = urllib.request.Request(API, json.dumps(body).encode(), method="POST", headers={
        "Authorization": "Bearer " + KEY, "Content-Type": "application/json", "User-Agent": "commontraces-site/1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        try:  # the service's name for what went wrong, which never holds the address
            why = str(json.loads(e.read(2000)).get("name") or "")[:60]
        except Exception:
            why = ""
        print(f"mail: the service answered {e.code} {why}".rstrip(), file=sys.stderr, flush=True)
    except (OSError, ValueError) as e:
        print(f"mail: {type(e).__name__}", file=sys.stderr, flush=True)
    return False
