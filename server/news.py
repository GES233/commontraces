"""Send news about the project to the people who ticked the box for it.

    python server/news.py "Subject" body.txt               says how many people it would go to; sends nothing
    python server/news.py "Subject" body.txt --to a@b.org   one copy to that address, to see how it reads
    python server/news.py "Subject" body.txt --send         sends it

It needs the site's own settings (the database, CP_SECRET, CP_SITE_URL, CP_RESEND_KEY
and CP_MAIL_FROM), so run it where they are set. On Railway:

    railway run --service web -- python server/news.py "Subject" body.txt

Each person's copy ends with their own link to stop these emails.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("subject")
    ap.add_argument("body", help="a text file with the message")
    ap.add_argument("--to", help="send one copy to this address and nobody else")
    ap.add_argument("--send", action="store_true", help="send it to everyone who ticked the box")
    args = ap.parse_args(argv)
    import app as A
    base = os.environ.get("CP_SITE_URL", "").rstrip("/")
    if not (A.mail.on() and base):
        print("Set CP_RESEND_KEY, CP_MAIL_FROM and CP_SITE_URL first.")
        return 1
    body = Path(args.body).read_text(encoding="utf-8").strip()
    if not body:
        print("That file is empty.")
        return 1
    if args.to:
        ok = A.mail.send(args.to, args.subject, body + "\n\n(Each person's copy ends here with their own link to stop these emails.)\n")
        print("Sent one copy." if ok else "The mail service didn't take it.")
        return 0 if ok else 1
    with A.db() as c:
        people = c.execute("select * from users where email_ok=1 and email_news=1 and email is not null order by id").fetchall()
    n = len(people)
    if not args.send:
        print(f"This would go to {n} {'person' if n == 1 else 'people'}. Add --send to send it.")
        return 0
    sent = 0
    for u in people:
        link, headers = A.stop_link(base, u)
        sent += A.mail.send(u["email"], args.subject, f"{body}\n\nTo stop these emails, open this link:\n{link}\n", headers)
        time.sleep(0.6)  # well under the mail service's limit on messages a second
    print(f"Sent to {sent} of {n}.")
    return 0 if sent == n else 1


if __name__ == "__main__":
    sys.exit(main())
