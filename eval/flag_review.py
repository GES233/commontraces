# /// script
# requires-python = ">=3.10"
# dependencies = ["torch", "transformers", "onnxruntime"]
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

Each session is cleaned with the rules, then the privacy model the cli is set to
use (jonathanli/commontraces-redactor, unless `commontraces model use` changed it) reads the
result exactly as the cli does: field by field, as text. The page
shows the session with every piece of text the model tagged, its label and its
score, and every place the cli would put a placeholder. Mark the false flags as
you go and download them.

The pages hold your sessions' text. They are written to eval/out/flags, which
is git-ignored and readable only by you, and nothing is sent anywhere.

uv installs what the model runs on for this run. Without uv, python
eval/flag_review.py uses the model `commontraces model install` put here.
"""
from __future__ import annotations

import argparse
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


def where(row: dict, path: tuple) -> str:
    """What the page calls a field. A message's own text needs no name."""
    path = tuple(x for x in path if x != "message")
    if path == ("content",):
        return ""
    if path[:1] == ("reasoningContent",):
        return "reasoning"
    if path[:1] == ("toolCalls",) and path[2:4] == ("function", "arguments"):
        try:
            name = row["message"]["toolCalls"][path[1]]["function"]["name"]
        except (KeyError, IndexError, TypeError):
            name = "a tool"
        rest = ".".join(str(x) for x in path[4:])
        return f"call to {name}" + (f", {rest}" if rest else "")
    if path[:1] == ("content",):  # a tool's answer that is JSON: its own keys
        return ".".join(str(x) for x in path[1:])
    return ".".join(str(x) for x in path)


def analyse(path: str, say=print) -> dict:
    """One session: its cleaned text field by field, everything the model tagged in it,
    and every place the cli would replace a tagged value."""
    text, _red, harness = ct.prep(path, False, images=False)  # rules only; the model reads text, so pictures are left off
    t0 = time.time()
    try:
        tags = ct.find_spans(text)  # the cli's own way to run whichever model it is set to use
    except Exception as e:  # not installed, a download that failed, a repo that isn't this kind of model
        sys.exit(f"The privacy model ({ct.pii_model()}) couldn't run: {e}")
    fields = ct._text_fields(text)[1]
    say(f"  model: {len(tags)} tags in {time.time() - t0:.0f} s")
    rows = ct._json_rows(text) or []
    rows = rows[1:] if rows and rows[0] is ct._WHOLE else rows

    steps, by_row, shown = [], {}, []
    for i, where_, s in fields:
        row = rows[i] if i < len(rows) and isinstance(rows[i], dict) else {}
        f = {"k": where(row, where_), "t": s, "m": [], "o": []}
        shown.append(f)
        if not s.strip():
            continue
        if i not in by_row:
            msg = row.get("message") if isinstance(row.get("message"), dict) else {}
            by_row[i] = {"role": msg.get("role") or row.get("type") or "", "fields": []}
            steps.append(by_row[i])
        by_row[i]["fields"].append(f)

    values, index, names = [], {}, ct.structural_names(text)
    for t in tags:
        f = shown[t["field"]]
        raw = f["t"][t["start"]:t["end"]]
        key = (raw, t["label"])
        if key not in index:
            index[key] = len(values)
            values.append({"v": raw, "l": t["label"], "max": 0.0, "n": 0,
                           "skip": ct.model_kept(raw, ct.placeholder_label(t["label"]), names, raw=t["label"])})
        v = values[index[key]]
        v["max"], v["n"] = max(v["max"], round(t["score"], 4)), v["n"] + 1
        f["m"].append([t["start"], t["end"], index[key], round(t["score"], 4)])

    # The cli replaces a flagged value everywhere it stands as a whole word, not only where the model saw it.
    for i, v in enumerate(values):
        if v["skip"]:
            continue
        rx = ct.Redactor.value_rx(v["v"])
        for f in shown:
            if v["v"] in f["t"]:
                blank = ct.PACKED.sub(lambda m: " " * len(m.group(0)), f["t"])  # nothing is replaced inside packed data
                f["o"] += [[m.start(), m.end(), i] for m in rx.finditer(blank)]

    first = next((f["t"] for s in steps if s["role"] == "user" for f in s["fields"] if not f["k"]), "")
    title = " ".join(first.split())[:90] or os.path.basename(path)
    model = ct.pii_model()  # one page for each model that read a session, so two models can be compared
    key = path if model == ct.DEFAULT_MODEL else f"{path}\n{model}"
    return {"id": hashlib.sha256(key.encode()).hexdigest()[:12], "title": title, "harness": harness,
            "source": ct.short_dir(path), "bytes": len(text.encode()), "cutoff": ct.model_cutoff(),
            "labels": {v["l"]: ct.placeholder_label(v["l"]).lower() for v in values}, "values": values, "steps": steps,
            "model": model, "made": time.strftime("%Y-%m-%d %H:%M")}


def page(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")  # so no text can end the script
    return (HERE / "flag_review.html").read_text().replace("__TITLE__", html.escape(data["title"])).replace("__DATA__", blob)


def index_page(rows: list[dict]) -> str:
    items = "".join(
        f'<li><a href="{r["id"]}.html">{html.escape(r["title"])}</a>'
        f'<div class="dim">{html.escape(r["harness"])}, {r["bytes"] // 1024} KB, read by {html.escape(r.get("model") or ct.DEFAULT_MODEL)}. '
        f'The cli would replace {r["replace"]} value{"" if r["replace"] == 1 else "s"} out of {r["values"]} it tagged.</div></li>'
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
<p>Each page is one of your sessions after the rules cleaned it, with everything a privacy model tagged in it.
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
            rows.insert(0, {"id": d["id"], "title": d["title"], "harness": d["harness"], "bytes": d["bytes"], "model": d["model"],
                            "values": len(d["values"]), "replace": replace})
            print(f"  {len(d['values'])} values tagged, {replace} the cli would replace -> {out / (d['id'] + '.html')}")
        write_private(made, json.dumps(rows))
        write_private(out / "index.html", index_page(rows))
        print(f"Open {out / 'index.html'}, or run this again with --serve.")
    if a.serve:
        serve(out, a.port, a.bind)


if __name__ == "__main__":
    main()
