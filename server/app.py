"""commontraces: a public commons for agent traces.

One process, server-rendered pages. Metadata and the search index live in
Postgres (or SQLite locally); trace files live in a bucket (or a local folder).
Run: uvicorn app:app --port 8000
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT.parent / "cli"))
import commontraces as ct  # noqa: E402  (the cli's redaction rules and importers)
import db as dblib  # noqa: E402
import storage  # noqa: E402

DATA = Path(os.environ.get("CP_DATA_DIR", ROOT / "data"))
SECRET = os.environ.get("CP_SECRET") or secrets.token_hex(32)
SITE_NAME = os.environ.get("CP_NAME", "commontraces")
SOURCE_URL = os.environ.get("CP_SOURCE_URL", "https://github.com/")
# Public address of the bucket (e.g. an R2 custom domain). When set, trace pages,
# downloads and the full export are read straight from the bucket, not the server.
PUBLIC_URL = os.environ.get("CP_PUBLIC_URL", "").rstrip("/")
EXPORT_KEY = "exports/all.jsonl.gz"
# Optional Cloudflare Turnstile bot check on sign-up. Both empty means off.
TURNSTILE_SITEKEY = os.environ.get("CP_TURNSTILE_SITEKEY", "")
TURNSTILE_SECRET = os.environ.get("CP_TURNSTILE_SECRET", "")
# Behind a proxy, the header that holds the visitor's address (e.g. CF-Connecting-IP).
# Only trust it if every request comes through that proxy: see CP_ORIGIN_SECRET.
CLIENT_IP_HEADER = os.environ.get("CP_CLIENT_IP_HEADER", "")
# If set, requests must carry X-Origin-Auth with this value. Have the proxy add it
# (a Cloudflare request header rule), so nobody can reach the app around the proxy.
ORIGIN_SECRET = os.environ.get("CP_ORIGIN_SECRET", "")
MAX_BYTES = 10 * 1024 * 1024
DRAFT_TTL = 24 * 3600
FLAGS_TO_HIDE = 3

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def only_through_proxy(request: Request, call_next):
    sent = request.headers.get("x-origin-auth", "").encode("latin-1", "replace")
    if ORIGIN_SECRET and not hmac.compare_digest(sent, ORIGIN_SECRET.encode()):
        return PlainTextResponse("not found", status_code=404)
    return await call_next(request)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
tpl = Jinja2Templates(directory=ROOT / "templates")

db = dblib.from_env(str(DATA / "commontraces.db"))
db.init()
store = storage.from_env(str(DATA / "blobs"))

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
_hits: dict[str, list[float]] = defaultdict(list)


def client_ip(request: Request) -> str:
    """The visitor's address, for rate limits. Never taken from X-Forwarded-For, which clients can fake."""
    if CLIENT_IP_HEADER:
        v = request.headers.get(CLIENT_IP_HEADER, "").strip()
        if v:
            return v
    return request.client.host if request.client else "?"


def limited(key: str, n: int, window: float) -> bool:
    """In-memory rate limit. True means over the limit."""
    now = time.time()
    q = [t for t in _hits[key] if now - t < window]
    _hits[key] = q
    if len(q) >= n:
        return True
    q.append(now)
    return False


def hash_pw(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return salt.hex() + ":" + h.hex()


def check_pw(pw: str, stored: str) -> bool:
    salt, _ = stored.split(":")
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(salt)), stored)


def csrf_for(token: str) -> str:
    return hmac.new(SECRET.encode(), token.encode(), "sha256").hexdigest()[:32]


def current_user(request: Request, c):
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return c.execute("select * from users where api_token=?", (auth[7:].strip(),)).fetchone()
    tok = request.cookies.get("s")
    if not tok:
        return None
    return c.execute("select u.* from users u join sessions s on s.user_id=u.id where s.token=?", (tok,)).fetchone()


def require_user(request: Request, c, csrf: str | None = None, check_csrf=True):
    u = current_user(request, c)
    if not u:
        raise HTTPException(303, headers={"Location": "/login"})
    if check_csrf and not request.headers.get("authorization"):
        tok = request.cookies.get("s", "")
        sent = csrf or request.headers.get("x-csrf", "")
        if not hmac.compare_digest(sent, csrf_for(tok)):
            raise HTTPException(403, "bad form token, reload the page")
    return u


def ago(t: float) -> str:
    s = int(time.time() - t)
    for n, u in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= n:
            k = s // n
            return f"{k} {u}{'s' if k > 1 else ''} ago"
    return "just now"


def render(request: Request, name: str, c, **ctx):
    u = current_user(request, c)
    ctx.update(request=request, me=u, site=SITE_NAME, ago=ago, source_url=SOURCE_URL,
               csrf=csrf_for(request.cookies.get("s", "")) if u else "", turnstile=TURNSTILE_SITEKEY)
    return tpl.TemplateResponse(request, name, ctx)


def contributions(c, uid: int) -> dict:
    t = c.execute("select count(*), coalesce(sum(n_msgs),0) from items where user_id=? and published is not null and dead=0", (uid,)).fetchone()
    fb = c.execute("select count(*) from comments c join items i on i.id=c.item_id where c.user_id=? and i.user_id!=? and c.dead=0",
                   (uid, uid)).fetchone()[0]
    return {"traces": t[0], "steps": t[1], "feedback": fb}


def item_row_sql(where: str) -> str:
    # by_name is only set when the submitter chose to show their traces on their profile.
    return f"""select i.id, i.title, i.kind, i.harness, i.model, i.outcome, i.n_msgs, i.published, i.created,
      i.dead, i.user_id, (select count(*) from comments c where c.item_id=i.id and c.dead=0) as n_comments,
      (select u.name from users u where u.id=i.user_id and u.show_traces=1) as by_name
      from items i where {where}"""


def cleanup(c):
    for r in c.execute("select id, blob_key from items where published is null and created < ?", (time.time() - DRAFT_TTL,)):
        store.delete(r["blob_key"])
        c.execute("delete from items where id=?", (r["id"],))


def content_of(it) -> str:
    return storage.get_text(store, it["blob_key"])


def public_url(key: str) -> str:
    pre = getattr(store, "prefix", "")
    return f"{PUBLIC_URL}/{pre + '/' if pre else ''}{key}"


def trace_src(it) -> str:
    """Where the browser reads a trace from: the bucket if it's public and published, else this server."""
    if PUBLIC_URL and it["published"] is not None and not it["dead"]:
        return public_url(it["blob_key"])
    return f"/item/{it['id']}.jsonl"


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def front(request: Request, p: int = 1):
    with db() as c:
        rows = c.execute(item_row_sql("i.published is not null and i.dead=0")).fetchall()
        now = time.time()
        # Recent traces rise, and feedback keeps them up a little longer.
        rows = sorted(rows, key=lambda r: -(r["n_comments"] + 1) / ((now - r["published"]) / 3600 + 2) ** 1.5)
        return render(request, "list.html", c, items=rows[(p - 1) * 30:p * 30], page=p, more=len(rows) > p * 30, start=(p - 1) * 30)


@app.get("/new", response_class=HTMLResponse)
def newest(request: Request, p: int = 1):
    with db() as c:
        rows = c.execute(item_row_sql("i.published is not null and i.dead=0") + " order by i.published desc limit 31 offset ?", ((p - 1) * 30,)).fetchall()
        return render(request, "list.html", c, items=rows[:30], page=p, more=len(rows) > 30, start=(p - 1) * 30, newest=True)


@app.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = "", p: int = 1):
    q = q.strip()[:200]
    rows = []
    with db() as c:
        if q:
            live = "i.published is not null and i.dead=0"
            if db.pg:
                rows = c.execute(item_row_sql(f"{live} and i.tsv @@ websearch_to_tsquery('english', ?)") +
                                 " order by ts_rank(i.tsv, websearch_to_tsquery('english', ?)) desc limit 31 offset ?",
                                 (q, q, (p - 1) * 30)).fetchall()
            else:
                like = f"%{q}%"
                rows = c.execute(item_row_sql(f"{live} and (i.title like ? or i.notes like ? or i.model like ? or i.search_text like ?)") +
                                 " order by i.published desc limit 31 offset ?", (like, like, like, like, (p - 1) * 30)).fetchall()
        return render(request, "list.html", c, items=rows[:30], page=p, more=len(rows) > 30, start=(p - 1) * 30, q=q, searched=True)


def load_item(c, iid: int, request: Request):
    it = c.execute(item_row_sql("i.id=?").replace("i.dead, i.user_id", "i.dead, i.user_id, i.notes, i.blob_key, i.flags"), (iid,)).fetchone()
    if not it:
        raise HTTPException(404)
    me = current_user(request, c)
    owner = me and me["id"] == it["user_id"]
    if it["published"] is None and not owner:
        raise HTTPException(404)
    if it["dead"] and not (owner or (me and me["is_admin"])):
        raise HTTPException(404)
    return it, me, owner


@app.get("/item/{iid:int}", response_class=HTMLResponse)
def item(request: Request, iid: int):
    with db() as c:
        it, me, owner = load_item(c, iid, request)
        # The trace itself is loaded by the browser (static/trace.js), so pages stay small.
        comments = c.execute("""select c.*, u.name as by from comments c join users u on u.id=c.user_id
            where c.item_id=? and c.dead=0 order by c.created""", (iid,)).fetchall()
        return render(request, "item.html", c, it=it, src=trace_src(it), comments=comments, owner=owner,
                      draft=it["published"] is None)


@app.get("/item/{iid:int}.jsonl")
def raw(request: Request, iid: int):
    with db() as c:
        it, _, _ = load_item(c, iid, request)
        if PUBLIC_URL and it["published"] is not None and not it["dead"]:
            return RedirectResponse(public_url(it["blob_key"]), 302)
        return PlainTextResponse(content_of(it), media_type="application/x-ndjson",
                                 headers={"Content-Disposition": f'attachment; filename="{SITE_NAME}-{iid}.jsonl"'})


def dump_lines():
    """Every published trace with its feedback, one JSON object per line."""
    with db() as c:
        items = c.execute("""select i.id, i.kind, i.title, i.notes, i.outcome, i.harness, i.model, i.blob_key, i.published,
            case when u.show_traces=1 then u.name end as author
            from items i join users u on u.id=i.user_id where i.published is not null and i.dead=0 order by i.id""").fetchall()
    for it in items:
        with db() as c:
            fb = [dict(step=r["step"], verdict=r["verdict"], text=r["text"]) for r in
                  c.execute("select step, verdict, text from comments where item_id=? and dead=0", (it["id"],))]
        d = dict(it)
        d["content"] = content_of(it)
        del d["blob_key"]
        if d["author"] is None:
            del d["author"]
        d["url"] = f"/item/{d['id']}"
        d["license"] = "CC0-1.0"
        d["feedback"] = fb
        yield json.dumps(d, ensure_ascii=False) + "\n"


@app.get("/dump.jsonl")
def dump():
    if PUBLIC_URL:  # the nightly export.py file, served by the bucket
        return RedirectResponse(public_url(EXPORT_KEY), 302)
    return StreamingResponse(dump_lines(), media_type="application/x-ndjson")


@app.get("/user/{name}", response_class=HTMLResponse)
def user(request: Request, name: str):
    with db() as c:
        u = c.execute("select * from users where name=?", (name,)).fetchone()
        if not u:
            raise HTTPException(404)
        me = current_user(request, c)
        own = bool(me and me["id"] == u["id"])
        # Traces are listed only to their owner, unless the owner chose to show them.
        if own:
            items = c.execute(item_row_sql("i.user_id=? and i.dead=0") + " order by i.created desc limit 200", (u["id"],)).fetchall()
        elif u["show_traces"]:
            items = c.execute(item_row_sql("i.user_id=? and i.dead=0 and i.published is not null") +
                              " order by i.published desc limit 200", (u["id"],)).fetchall()
        else:
            items = []
        stats = contributions(c, u["id"]) if own or u["show_stats"] else None
        return render(request, "user.html", c, u=u, items=items, stats=stats, own=own)


@app.post("/user/token")
def new_token(request: Request, csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        c.execute("update users set api_token=? where id=?", ("cpl_" + secrets.token_urlsafe(24), u["id"]))
        return RedirectResponse(f"/user/{u['name']}", 303)


@app.post("/user/about")
def set_about(request: Request, about: str = Form(""), csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        c.execute("update users set about=? where id=?", (about[:500], u["id"]))
        return RedirectResponse(f"/user/{u['name']}", 303)


@app.post("/user/privacy")
def set_privacy(request: Request, show_stats: str = Form(""), show_traces: str = Form(""), csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        c.execute("update users set show_stats=?, show_traces=? where id=?",
                  (int(show_stats == "yes"), int(show_traces == "yes"), u["id"]))
        return RedirectResponse(f"/user/{u['name']}", 303)


@app.get("/faq", response_class=HTMLResponse)
def faq(request: Request):
    with db() as c:
        return render(request, "faq.html", c)


@app.get("/submit", response_class=HTMLResponse)
def submit_page(request: Request):
    with db() as c:
        if not current_user(request, c):
            return RedirectResponse("/login?next=/submit", 303)
        return render(request, "submit.html", c)


@app.get("/rules.json")
def rules():
    return JSONResponse(ct.rules_json())


@app.get("/commontraces.py")
def cli_file():
    return FileResponse(ROOT.parent / "cli" / "commontraces.py", media_type="text/x-python")


# ---------------------------------------------------------------------------
# accounts
# ---------------------------------------------------------------------------
NAME_RX = re.compile(r"^[A-Za-z0-9_\-]{2,20}$")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/", err: str = ""):
    with db() as c:
        return render(request, "login.html", c, next=next if next.startswith("/") else "/", err=err)


def start_session(c, uid: int, next: str):
    tok = secrets.token_urlsafe(32)
    c.execute("insert into sessions values(?,?,?)", (tok, uid, time.time()))
    r = RedirectResponse(next if next.startswith("/") and not next.startswith("//") else "/", 303)
    r.set_cookie("s", tok, httponly=True, samesite="lax", max_age=365 * 86400,
                 secure=os.environ.get("CP_SECURE") == "1")
    return r


@app.post("/login")
def login(request: Request, name: str = Form(...), pw: str = Form(...), next: str = Form("/")):
    ip = client_ip(request)
    if limited("login:" + ip, 20, 3600):
        return RedirectResponse("/login?err=too+many+tries,+wait+an+hour", 303)
    with db() as c:
        u = c.execute("select * from users where name=?", (name,)).fetchone()
        if not u or not check_pw(pw, u["pw"]):
            return RedirectResponse("/login?err=wrong+name+or+password", 303)
        return start_session(c, u["id"], next)


def human(token: str, ip: str) -> bool:
    """Ask Cloudflare Turnstile whether the sign-up form was filled in by a person."""
    if not TURNSTILE_SECRET:
        return True
    import urllib.parse
    import urllib.request
    data = urllib.parse.urlencode({"secret": TURNSTILE_SECRET, "response": token, "remoteip": ip}).encode()
    try:
        with urllib.request.urlopen("https://challenges.cloudflare.com/turnstile/v0/siteverify", data, timeout=10) as r:
            return bool(json.load(r).get("success"))
    except (OSError, ValueError):
        return False


@app.post("/signup")
def signup(request: Request, name: str = Form(...), pw: str = Form(...), next: str = Form("/"),
           cf_turnstile_response: str = Form("", alias="cf-turnstile-response")):
    ip = client_ip(request)
    if not NAME_RX.match(name):
        return RedirectResponse("/login?err=names+are+2-20+letters,+digits,+-+or+_", 303)
    if len(pw) < 8:
        return RedirectResponse("/login?err=use+at+least+8+characters+for+the+password", 303)
    if limited("signup:" + ip, 5, 86400):
        return RedirectResponse("/login?err=too+many+new+accounts+from+here+today", 303)
    if not human(cf_turnstile_response, ip):
        return RedirectResponse("/login?err=the+bot+check+didn't+pass,+try+again", 303)
    with db() as c:
        if c.execute("select 1 from users where lower(name)=lower(?)", (name,)).fetchone():
            return RedirectResponse("/login?err=that+name+is+taken", 303)
        first = c.execute("select count(*) from users").fetchone()[0] == 0
        uid = c.execute("insert into users(name, pw, created, is_admin) values(?,?,?,?) returning id",
                        (name, hash_pw(pw), time.time(), int(first))).fetchone()["id"]
        return start_session(c, uid, next)


@app.get("/logout")
def logout(request: Request):
    with db() as c:
        c.execute("delete from sessions where token=?", (request.cookies.get("s", ""),))
    r = RedirectResponse("/", 303)
    r.delete_cookie("s")
    return r


# ---------------------------------------------------------------------------
# contributing
# ---------------------------------------------------------------------------
NEW_ACCOUNT = 7 * 86400


def daily_cap(u) -> int:
    return 3 if time.time() - u["created"] < NEW_ACCOUNT else 30


UPLOAD_TYPE = "application/x-ndjson"


@app.post("/api/upload")
async def api_upload(request: Request):
    """Step one of a direct upload: hand out a short-lived URL for the bucket.

    The browser (or the cli) PUTs the cleaned file straight to the bucket, then calls
    /api/draft with the key. The file never passes through this server on the way in.
    Without a bucket, this returns 404 and clients send the file to /api/draft instead.
    """
    if not hasattr(store, "presign_put"):
        raise HTTPException(404, "direct uploads need a bucket")
    with db() as c:
        u = require_user(request, c)
    try:
        n = int((await request.json()).get("bytes") or 0)
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, "send JSON with the file's size in bytes")
    if not 0 < n <= MAX_BYTES:
        raise HTTPException(413, "traces are capped at 10 MB")
    if limited(f"upload:{u['id']}", 60, 3600):
        raise HTTPException(429, "slow down a little: 60 uploads an hour")
    key = f"incoming/{u['id']}/{secrets.token_urlsafe(18)}.jsonl"
    return {"key": key, "url": store.presign_put(key, n, UPLOAD_TYPE), "headers": {"Content-Type": UPLOAD_TYPE}}


def take_upload(u, key: str) -> str:
    """Read a file the client put in the bucket, then remove it. Reading from R2 is free."""
    if not re.fullmatch(rf"incoming/{u['id']}/[A-Za-z0-9_\-]+\.jsonl", key or ""):
        raise HTTPException(400, "that upload isn't yours")
    try:
        if store.size(key) > MAX_BYTES:
            raise HTTPException(413, "traces are capped at 10 MB")
        data = store.get(key)
    except HTTPException:
        store.delete(key)
        raise
    except Exception:
        raise HTTPException(400, "couldn't find that upload; try again")
    store.delete(key)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "the file isn't UTF-8 text")


@app.post("/api/draft")
async def api_draft(request: Request):
    body = await request.body()
    if len(body) > MAX_BYTES + 100_000:
        raise HTTPException(413, "traces are capped at 10 MB")
    with db() as c:
        u = require_user(request, c)
        cleanup(c)
        try:
            d = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(400, "send JSON")
        title = (d.get("title") or "").strip()[:120]
        if len(title) < 4:
            raise HTTPException(400, "give it a title")
        content = take_upload(u, d["key"]) if d.get("key") else (d.get("content") or "")
        kind = "artifact" if d.get("kind") == "artifact" else "trace"
        outcome = d.get("outcome") if d.get("outcome") in ("worked", "partly", "failed", "unsure") else "unsure"
        leftover = ct.scan_secrets(content)
        if leftover:
            lines = sorted({h["line"] for h in leftover})[:10]
            raise HTTPException(422, f"this still looks like it has secrets ({', '.join(sorted({h['rule'] for h in leftover}))}) on lines {lines}. Redact them and try again.")
        harness = model = None
        n_msgs = n_tools = 0
        search_text = content[:100_000]
        if kind == "trace":
            try:
                harness, model, msgs = ct.detect_and_convert(content)
            except ValueError as e:
                raise HTTPException(400, f"couldn't read this as a trace: {e}. Upload it as an artifact instead.")
            n_msgs = len(msgs)
            n_tools = sum(len(m.get("toolCalls") or []) for m in msgs)
            if n_msgs < 2 or not any(m["role"] == "assistant" for m in msgs):
                raise HTTPException(400, "a trace needs at least one user message and one model reply")
            harness = d.get("harness") or harness
            content = ct.to_sts(harness, model, msgs, title)
            search_text = "\n".join(m.get("content") or "" for m in msgs if m["role"] in ("user", "assistant"))[:100_000]
            if ct.scan_secrets(content):  # conversion can join split strings
                raise HTTPException(422, "secrets found after conversion; redact and try again")
        sha = hashlib.sha256(re.sub(r'"id":\s*"[0-9a-f]+"', "", content).encode()).hexdigest()
        if c.execute("select 1 from items where sha=?", (sha,)).fetchone():
            raise HTTPException(409, "this exact trace is already here")
        # Drafts get an unguessable key; the file moves to traces/ when it's published.
        key = f"drafts/{secrets.token_urlsafe(24)}.jsonl.gz"
        storage.put_text(store, key, content)
        iid = c.execute("""insert into items(user_id, kind, title, notes, outcome, harness, model, blob_key, bytes, search_text,
            n_msgs, n_tools, sha, created) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?) returning id""",
            (u["id"], kind, title, (d.get("notes") or "")[:4000], outcome, harness, model, key, len(content.encode()),
             search_text.replace("\x00", ""), n_msgs, n_tools, sha, time.time())).fetchone()["id"]
        return {"id": iid, "review_url": f"/item/{iid}"}


@app.post("/item/{iid}/publish")
def publish(request: Request, iid: int, csrf: str = Form(""), ack: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        it = c.execute("select * from items where id=? and user_id=?", (iid, u["id"])).fetchone()
        if not it or it["published"]:
            raise HTTPException(404)
        if ack != "yes":
            raise HTTPException(400, "tick the box to confirm this becomes public")
        today = c.execute("select count(*) from items where user_id=? and published > ?", (u["id"], time.time() - 86400)).fetchone()[0]
        if today >= daily_cap(u):
            raise HTTPException(429, f"you've published {today} today, which is the limit for now. Accounts get more room after their first week.")
        key = f"traces/{it['sha'][:2]}/{it['sha']}.jsonl.gz"
        if it["blob_key"] != key:
            store.copy(it["blob_key"], key)
            store.delete(it["blob_key"])
        c.execute("update items set published=?, blob_key=? where id=?", (time.time(), key, iid))
        return RedirectResponse(f"/item/{iid}", 303)


@app.post("/item/{iid}/delete")
def delete(request: Request, iid: int, csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        it = c.execute("select * from items where id=?", (iid,)).fetchone()
        if not it or (it["user_id"] != u["id"] and not u["is_admin"]):
            raise HTTPException(404)
        c.execute("delete from comments where item_id=?", (iid,))
        c.execute("delete from items where id=?", (iid,))
        store.delete(it["blob_key"])
        return RedirectResponse(f"/user/{u['name']}", 303)


@app.post("/item/{iid}/comment")
def comment(request: Request, iid: int, text: str = Form(...), step: str = Form(""), verdict: str = Form(""),
            csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        it = c.execute("select id from items where id=? and published is not null and dead=0", (iid,)).fetchone()
        if not it:
            raise HTTPException(404)
        text = text.strip()[:5000]
        if not text:
            return RedirectResponse(f"/item/{iid}", 303)
        if limited(f"comment:{u['id']}", 20, 3600):
            raise HTTPException(429, "slow down a little: 20 comments an hour")
        if ct.scan_secrets(text):
            raise HTTPException(422, "that comment looks like it contains a secret")
        st = int(step) if step.isdigit() else None
        vd = verdict if verdict in ("good", "bad", "fix") else None
        c.execute("insert into comments(item_id, user_id, step, verdict, text, created) values(?,?,?,?,?,?)",
                  (iid, u["id"], st, vd, text, time.time()))
        return RedirectResponse(f"/item/{iid}#comments", 303)


@app.post("/item/{iid}/flag")
def flag(request: Request, iid: int, csrf: str = Form("")):
    with db() as c:
        u = require_user(request, c, csrf)
        if time.time() - u["created"] < 86400 and not u["is_admin"]:
            raise HTTPException(403, "accounts can flag once they're a day old")
        if c.execute("insert into flags values(?,?) on conflict do nothing", (u["id"], iid)).rowcount:
            c.execute("update items set flags=flags+1 where id=?", (iid,))
        if u["is_admin"]:
            c.execute("update items set dead=1 where id=?", (iid,))
        else:
            c.execute("update items set dead=1 where id=? and flags>=?", (iid, FLAGS_TO_HIDE))
        it = c.execute("select dead, blob_key from items where id=?", (iid,)).fetchone()
        if it and it["dead"] and it["blob_key"].startswith("traces/"):
            # Move a hidden trace off its public address in the bucket.
            key = f"hidden/{secrets.token_urlsafe(24)}.jsonl.gz"
            store.copy(it["blob_key"], key)
            store.delete(it["blob_key"])
            c.execute("update items set blob_key=? where id=?", (key, iid))
        return RedirectResponse("/", 303)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    if exc.status_code == 303:
        return RedirectResponse(exc.headers["Location"], 303)
    if request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    msg = exc.detail if isinstance(exc.detail, str) and exc.detail not in ("Not Found",) else "Not found."
    return HTMLResponse(f'<!doctype html><meta name=viewport content="width=device-width"><link rel=stylesheet href="/static/style.css">'
                        f'<main><p><a href="/">{SITE_NAME}</a></p><p>{_esc(msg)}</p><p><a href="javascript:history.back()">back</a></p></main>',
                        status_code=exc.status_code)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
