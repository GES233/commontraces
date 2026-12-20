# /// script
# requires-python = ">=3.10"
# dependencies = ["torch", "transformers"]
#
# [tool.uv.sources]
# torch = { index = "pytorch-cpu" }
#
# [[tool.uv.index]]
# name = "pytorch-cpu"
# url = "https://download.pytorch.org/whl/cpu"
# explicit = true
# ///
"""See what the privacy model flags in your own sessions, as web pages.

  uv run eval/flag_review.py                 # the 3 newest sessions that fit
  uv run eval/flag_review.py 4 12 ~/x.jsonl  # by number from `commontraces list`, or by path
  python3 eval/flag_review.py --serve        # serve the pages already made, on this machine only
  python3 eval/flag_review.py --serve --bind "$(tailscale ip -4)"   # or to your own devices

Each session is cleaned with the rules, then openai/privacy-filter reads the
result exactly as `commontraces --model` does. The page shows the session with
every piece of text the model tagged, its label and its score, and every place
the cli would put a placeholder. Mark the false flags as you go and download them.

The pages hold your sessions' text. They are written to eval/out/flags, which
is git-ignored and readable only by you, and nothing is sent anywhere.

uv installs torch and transformers for the run. Without uv: pip install
transformers torch, then python eval/flag_review.py.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import html
import http.server
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "cli"))
import commontraces as ct  # noqa: E402


def encode(obj) -> tuple[str, list[tuple[int, int, tuple, str]]]:
    """json.dumps(obj, ensure_ascii=False), plus where each string value sits in it:
    (start, end, path, value), start and end being inside the quotes."""
    out, found, pos = [], [], 0

    def emit(s):
        nonlocal pos
        out.append(s)
        pos += len(s)

    def walk(o, path):
        if isinstance(o, str):
            enc = json.dumps(o, ensure_ascii=False)
            found.append((pos + 1, pos + len(enc) - 1, path, o))
            emit(enc)
        elif isinstance(o, dict):
            emit("{")
            for i, (k, v) in enumerate(o.items()):
                emit((", " if i else "") + json.dumps(k, ensure_ascii=False) + ": ")
                walk(v, path + (k,))
            emit("}")
        elif isinstance(o, list):
            emit("[")
            for i, v in enumerate(o):
                emit(", " if i else "")
                walk(v, path + (i,))
            emit("]")
        else:
            emit(json.dumps(o))

    walk(obj, ())
    return "".join(out), found


def decoded_offsets(value: str) -> list[int]:
    """For each character of value's JSON encoding, its index in value, so a place in
    the file can be shown in the text a person reads. One more entry marks the end."""
    at = []
    for i, ch in enumerate(value):
        enc = json.dumps(ch, ensure_ascii=False)[1:-1]  # "\\n" for a newline, the character itself otherwise
        at += [i] * len(enc)
    return at + [len(value)]


def layout(text: str) -> tuple[list[dict], list[dict], list[int]]:
    """The cleaned file as steps of text fields, each field knowing where it sits in the file."""
    steps, fields, starts, pos = [], [], [], 0
    for line in text.split("\n"):
        if line.strip():
            try:
                row = json.loads(line)
                enc, strings = encode(row)
            except ValueError:
                row, enc, strings = None, None, []
            if enc != line or not isinstance(row, dict):  # not a line this file's writer made: show it as it is
                row, strings = {"type": "raw"}, [(0, len(line), ("raw",), None)]
            msg = row.get("message") if isinstance(row.get("message"), dict) else {}
            step = {"role": msg.get("role") or row.get("type") or "", "fields": []}
            for a, b, where, value in strings:
                name = ".".join(str(x) for x in where if x != "message")
                if name in ("type", "role"):
                    continue
                f = {"k": name, "t": line[a:b] if value is None else value, "m": [], "o": [],
                     "_at": None if value is None else decoded_offsets(value), "_start": pos + a, "_end": pos + b}
                step["fields"].append(f)
                fields.append(f)
                starts.append(pos + a)
            steps.append(step)
        pos += len(line) + 1
    return steps, fields, starts


def analyse(path: str, say=print) -> dict:
    """One session: its cleaned text as steps, everything the model tagged in it, and
    every place the cli would replace a tagged value."""
    text, _red, harness = ct.prep(path, False, images=False)  # the model reads text, so pictures are left off the page
    t0 = time.time()
    spans = ct.model_spans(text, progress=lambda done, total: say(f"\r  model: {100 * done // total}%", end="", flush=True))
    say(f"\r  model: {len(spans)} tags in {time.time() - t0:.0f} s")
    steps, fields, starts = layout(text)

    def place(a: int, b: int):
        """The field that holds file[a:b], with the same place in the field's own text."""
        i = bisect.bisect_right(starts, a) - 1
        f = fields[i] if i >= 0 else None
        if f is None or a >= f["_end"]:
            return None, 0, 0, False
        whole = b <= f["_end"]
        a, b = a - f["_start"], min(b, f["_end"]) - f["_start"]
        if f["_at"] is not None:
            a, b = f["_at"][a], f["_at"][b]
        return f, a, b, whole

    values, index = [], {}
    for s in spans:
        raw = text[s["start"]:s["end"]]
        key = (raw, s["label"])
        if key not in index:
            index[key] = len(values)
            skip = ct.Redactor.unsafe_value(raw)
            if ct.MODEL_LABELS.get(s["label"]) == "DATE":
                skip = "the cli leaves dates in"
            elif s["label"] not in ct.MODEL_LABELS:
                skip = "the cli doesn't use this label"
            values.append({"v": raw, "l": s["label"], "max": 0.0, "n": 0, "skip": skip, "out": 0, "struct": 0})
        v = values[index[key]]
        v["max"], v["n"] = max(v["max"], round(s["score"], 4)), v["n"] + 1
        f, a, b, _whole = place(s["start"], s["end"])
        if f is None or a >= b:  # in a key or between fields, not in text a person or an agent wrote
            v["out"] += 1
        else:
            f["m"].append([a, b, index[key], round(s["score"], 4)])

    # The cli replaces a flagged value everywhere it stands as a whole word, not only where the model saw it.
    for i, v in enumerate(values):
        if v["skip"]:
            continue
        for m in ct.Redactor.value_rx(v["v"]).finditer(text):
            f, a, b, whole = place(m.start(), m.end())
            if f is None or not whole or a >= b:
                v["struct"] += 1  # a key, a role or the like: replacing it changes the file's structure
            else:
                f["o"].append([a, b, i])
    for f in fields:
        for k in ("_at", "_start", "_end"):
            del f[k]

    first = next((f["t"] for s in steps if s["role"] == "user" for f in s["fields"] if f["k"] == "content" and f["t"].strip()), "")
    title = " ".join(first.split())[:90] or os.path.basename(path)
    return {"id": hashlib.sha256(path.encode()).hexdigest()[:12], "title": title, "harness": harness,
            "source": ct.short_dir(path), "bytes": len(text.encode()), "cutoff": ct.MODEL_CUTOFF,
            "labels": {k: v.lower() for k, v in ct.MODEL_LABELS.items()}, "values": values, "steps": steps,
            "made": time.strftime("%Y-%m-%d %H:%M")}


def page(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")  # so no text can end the script
    return (HERE / "flag_review.html").read_text().replace("__TITLE__", html.escape(data["title"])).replace("__DATA__", blob)


def index_page(rows: list[dict]) -> str:
    items = "".join(
        f'<li><a href="{r["id"]}.html">{html.escape(r["title"])}</a>'
        f'<div class="dim">{html.escape(r["harness"])}, {r["bytes"] // 1024} KB. '
        f'The cli would replace {r["replace"]} value{"" if r["replace"] == 1 else "s"} out of {r["values"]} the model tagged.</div></li>'
        for r in rows)
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>what the privacy model flags</title>
<style>
body {{ background: #ECEAE6; color: #141414; font: 15px/1.5 "Helvetica Neue", Helvetica, Arial, sans-serif; margin: 0; padding: 48px 6vw; }}
h1 {{ color: #E84A34; font-size: 64px; line-height: 0.95; letter-spacing: -0.02em; margin: 0 0 24px; max-width: 12em; }}
p {{ max-width: 44em; }} ul {{ list-style: none; padding: 0; max-width: 60em; }} li {{ padding: 14px 0; border-top: 1px solid #A9A49A; }}
a {{ color: #141414; }} .dim {{ color: #6E6A64; font-size: 14px; }}
</style>
<h1>what the privacy model flags</h1>
<p>Each page is one of your sessions after the rules cleaned it, with everything openai/privacy-filter tagged in it.
These pages hold your sessions' text. They are files on this machine, and nothing was uploaded.</p>
<ul>{items}</ul>"""


def pick(n: int, max_kb: int) -> list[str]:
    """The newest sessions small enough to read through in one sitting."""
    out = []
    for _harness, p, size in ct.discover():
        if size > max_kb * 8192 and "#" not in p:
            continue
        try:
            cleaned = len(ct.prep(p, False, images=False)[0])
        except (SystemExit, ValueError, OSError):
            continue
        if 15_000 < cleaned < max_kb * 1024:
            out.append(p)
        if len(out) >= n:
            break
    return out


def write_private(path: Path, text: str):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def serve(out: Path, port: int, bind: str = "127.0.0.1"):
    """Serve the pages under a path nobody can guess, on this machine only unless
    bind names another of its addresses, such as its Tailscale one."""
    tok_file = out / ".token"
    if not tok_file.exists():
        write_private(tok_file, secrets.token_urlsafe(18))
    token = tok_file.read_text().strip()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(out), **kw)

        def allowed(self) -> bool:
            name = self.path.split("?")[0].removeprefix(f"/{token}/")
            if not self.path.startswith(f"/{token}/") or not re.fullmatch(r"(index|[0-9a-f]{12})\.html|", name):
                self.send_error(404)
                return False
            self.path = "/" + (name or "index.html")
            return True

        def do_GET(self):
            if self.allowed():
                super().do_GET()

        def do_HEAD(self):
            if self.allowed():
                super().do_HEAD()

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex")
            super().end_headers()

        def log_message(self, *a):
            pass

    print(f"http://{bind}:{port}/{token}/   (ctrl-c stops it)")
    http.server.ThreadingHTTPServer((bind, port), Handler).serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("sessions", nargs="*", help="numbers from `commontraces list`, or paths")
    ap.add_argument("-n", type=int, default=3, help="with no sessions named: how many of the newest to take")
    ap.add_argument("--max-kb", type=int, default=300, help="with no sessions named: skip sessions bigger than this once cleaned")
    ap.add_argument("--out", default=str(HERE / "out" / "flags"))
    ap.add_argument("--serve", action="store_true", help="serve the pages when done (alone: serve what's there)")
    ap.add_argument("--port", type=int, default=4670)
    ap.add_argument("--bind", default="127.0.0.1", help="address to serve on. Give this machine's Tailscale address to read the pages from your other devices")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)
    made = out / "sessions.json"
    rows = json.loads(made.read_text()) if made.exists() else []
    if a.sessions or not a.serve:
        paths = [ct.resolve(s) for s in a.sessions] or pick(a.n, a.max_kb)
        if not paths:
            sys.exit("No session fits. Name one: python eval/flag_review.py <number or path>")
        for p in paths:
            print(ct.short_dir(p))
            d = analyse(p)
            write_private(out / f"{d['id']}.html", page(d))
            replace = sum(1 for v in d["values"] if not v["skip"] and v["max"] >= d["cutoff"])
            rows = [r for r in rows if r["id"] != d["id"]]
            rows.insert(0, {"id": d["id"], "title": d["title"], "harness": d["harness"], "bytes": d["bytes"],
                            "values": len(d["values"]), "replace": replace})
            print(f"  {len(d['values'])} values tagged, {replace} the cli would replace -> {out / (d['id'] + '.html')}")
        write_private(made, json.dumps(rows))
        write_private(out / "index.html", index_page(rows))
        print(f"Open {out / 'index.html'}, or run this again with --serve.")
    if a.serve:
        serve(out, a.port, a.bind)


if __name__ == "__main__":
    main()
