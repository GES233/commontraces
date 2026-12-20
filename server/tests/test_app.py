import json, os, re, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ["CP_DATA_DIR"] = tempfile.mkdtemp()
from fastapi.testclient import TestClient
import app as A
import commontraces as ct

def trace(extra=""):
    rows = [{"type":"user","sessionId":"s","uuid":"1","cwd":"/Users/jane/p","message":{"role":"user","content":"fix the bug "+extra}},
            {"type":"assistant","sessionId":"s","uuid":"2","message":{"id":"m","model":"claude-x","role":"assistant","content":[{"type":"text","text":"done"}]}}]
    return "\n".join(json.dumps(r) for r in rows)

def client(name):
    A._hits.clear()  # every test signs up from the same address
    c = TestClient(A.app)
    r = c.post("/signup", data={"name": name, "pw": "password123"}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get("/submit").text
    csrf = re.search(r'data-csrf="([0-9a-f]+)"', page).group(1)
    return c, csrf

def test_flow():
    a, ca = client("alice")
    b, cb = client("bob")
    r = a.post("/api/draft", json={"title": "fix a bug", "content": trace()})  # no csrf
    assert r.status_code == 403
    r = a.post("/api/draft", json={"title": "fix a bug", "content": trace("key sk-ant-api03-AbCdEf1234567890XyZabc")}, headers={"X-CSRF": ca})
    assert r.status_code == 422, r.text
    r = a.post("/api/draft", json={"title": "fix a bug", "content": trace(), "outcome": "failed", "notes": "went wrong at 2"}, headers={"X-CSRF": ca})
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    assert b.get(f"/item/{iid}").status_code == 404     # drafts are private
    assert "only you can see it" in a.get(f"/item/{iid}").text
    dl = a.get(f"/item/{iid}.jsonl"); assert dl.status_code == 200 and '"type": "session"' in dl.text and "/Users/jane" not in dl.text
    assert a.post(f"/item/{iid}/publish", data={"csrf": ca}, follow_redirects=False).status_code == 400
    assert a.post(f"/item/{iid}/publish", data={"csrf": ca, "ack": "yes"}, follow_redirects=False).status_code == 303
    assert "fix a bug" in b.get("/").text and "fix a bug" in b.get("/new").text
    assert b.post(f"/vote/i/{iid}", data={"csrf": cb}).status_code in (404, 405)  # no voting
    b.post(f"/item/{iid}/comment", data={"csrf": cb, "text": "step 2 skipped the tests", "step": "2", "verdict": "bad"})
    page = b.get(f"/item/{iid}").text
    assert "step 2 skipped the tests" in page and "points" not in page
    # everything is listed in an index, one line a trace, with where its file is
    d = [json.loads(l) for l in b.get("/data/index.jsonl").text.splitlines()]
    assert d[0]["feedback"][0]["verdict"] == "bad" and d[0]["license"] == "CC0-1.0" and d[0]["steps"] == 2
    assert d[0]["file"].endswith(f"/item/{iid}.jsonl") and "content" not in d[0]
    assert TestClient(A.app).get(d[0]["file"]).status_code == 200
    assert "/data/index.jsonl" in b.get("/data").text and "1 trace so far" in b.get("/data").text
    assert b.get("/dump.jsonl", follow_redirects=False).headers["location"] == "/data"
    r = a.post("/api/draft", json={"title": "fix a bug", "content": trace()}, headers={"X-CSRF": ca})
    assert r.status_code == 409  # duplicate
    # traces are never linked to their submitter in public
    assert "fix a bug" not in b.get("/user/alice").text and "fix a bug" in a.get("/user/alice").text
    assert "alice" not in b.get(f"/item/{iid}").text and "alice" not in b.get("/").text
    assert "alice" not in b.get("/data/index.jsonl").text
    a.post(f"/item/{iid}/comment", data={"csrf": ca, "text": "my own note"})
    assert "submitter" in b.get(f"/item/{iid}").text and "alice" not in b.get(f"/item/{iid}").text
    assert "fix a bug" in b.get("/search?q=bug").text and "fix a bug" not in b.get("/search?q=zebra").text
    assert b.get("/leaders").status_code == 404
    # what someone has shared is for them alone, and there's no way to turn that off
    assert "1 trace" not in b.get("/user/alice").text and "1 trace" in a.get("/user/alice").text
    assert "1 note" in b.get("/user/bob").text and "1 note" not in a.get("/user/bob").text
    assert "fix a bug" in a.get("/user/alice").text and "fix a bug" not in b.get("/user/alice").text
    assert a.post("/user/privacy", data={"csrf": ca, "show_stats": "yes", "show_traces": "yes"}).status_code in (404, 405)
    assert "fix a bug" not in b.get("/user/alice").text and "alice" not in b.get(f"/item/{iid}").text
    assert "/user/alice" not in b.get("/").text and "show_traces" not in a.get("/user/alice").text
    # new accounts can't flag yet
    assert b.post(f"/item/{iid}/flag", data={"csrf": cb}).status_code == 403
    assert b.get("/faq").status_code == 200 and b.get("/rules.json").json()

def test_daily_cap_and_token():
    c, cc = client("carol")
    ids = [c.post("/api/draft", json={"title": f"task {i}", "content": trace(str(i))}, headers={"X-CSRF": cc}).json()["id"] for i in range(4)]
    codes = [c.post(f"/item/{i}/publish", data={"csrf": cc, "ack": "yes"}, follow_redirects=False).status_code for i in ids]
    assert codes == [303, 303, 303, 429]
    tok = re.search(r'<code class="code">(ct_[^<]+)</code>', c.post("/user/token", data={"csrf": cc}).text).group(1)
    assert tok not in c.get("/account").text  # shown once
    anon = TestClient(A.app)
    sts = ct.to_sts("pi", "m", [{"role":"user","content":"a"},{"role":"assistant","content":"b"}])
    r = anon.post("/api/draft", json={"title": "via cli", "content": sts}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text

def test_public_bucket(monkeypatch):
    monkeypatch.setattr(A, "PUBLIC_URL", "https://files.example.org")
    d, cd = client("dana")
    iid = d.post("/api/draft", json={"title": "public bucket", "content": trace("bucket")}, headers={"X-CSRF": cd}).json()["id"]
    with A.db() as c:
        draft_key = c.execute("select blob_key from items where id=?", (iid,)).fetchone()["blob_key"]
    assert draft_key.startswith("drafts/")
    assert 'data-src="/item/%d.jsonl"' % iid in d.get(f"/item/{iid}").text      # drafts come from the server
    assert d.get(f"/item/{iid}.jsonl").status_code == 200
    d.post(f"/item/{iid}/publish", data={"csrf": cd, "ack": "yes"})
    with A.db() as c:
        key = c.execute("select blob_key from items where id=?", (iid,)).fetchone()["blob_key"]
    assert key.startswith("traces/") and A.storage.get_text(A.store, key).startswith('{"type": "session"')
    import pytest
    with pytest.raises(FileNotFoundError):
        A.store.get(draft_key)
    anon = TestClient(A.app)
    assert f'data-src="https://files.example.org/{key}"' in anon.get(f"/item/{iid}").text
    r = anon.get(f"/item/{iid}.jsonl", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"https://files.example.org/{key}"
    r = anon.get("/data/index.jsonl", follow_redirects=False)
    assert r.headers["location"] == "https://files.example.org/exports/index.jsonl.gz"
    import gzip
    assert A.write_export() >= 1
    line = [json.loads(l) for l in gzip.decompress(A.store.get("exports/index.jsonl.gz")).decode().splitlines()
            if "public bucket" in l][0]
    assert line["file"] == f"https://files.example.org/{key}"
    assert "https://files.example.org/exports/index.jsonl.gz | gunzip" in anon.get("/data").text
    # an admin hiding it moves the file off its public address
    with A.db() as c:
        c.execute("update users set is_admin=1 where name='dana'")
    d.post(f"/item/{iid}/flag", data={"csrf": cd})
    with A.db() as c:
        hidden = c.execute("select blob_key, dead from items where id=?", (iid,)).fetchone()
    assert hidden["dead"] and hidden["blob_key"].startswith("hidden/")
    with pytest.raises(FileNotFoundError):
        A.store.get(key)
    assert 'data-src="/item/%d.jsonl"' % iid in d.get(f"/item/{iid}").text


def test_turnstile(monkeypatch):
    import io
    monkeypatch.setattr(A, "TURNSTILE_SECRET", "secret")
    monkeypatch.setattr(A, "TURNSTILE_SITEKEY", "site")
    answers = []
    def fake(url, data, timeout):
        answers.append(data)
        return io.BytesIO(json.dumps({"success": b"good" in data}).encode())
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    A._hits.clear()  # the signup rate limit is per IP, and every test shares one
    c = TestClient(A.app)
    assert 'data-sitekey="site"' in c.get("/login").text
    r = c.post("/signup", data={"name": "bot1", "pw": "password123", "cf-turnstile-response": "bad"}, follow_redirects=False)
    assert "bot+check" in r.headers["location"]
    r = c.post("/signup", data={"name": "person1", "pw": "password123", "cf-turnstile-response": "good"}, follow_redirects=False)
    assert r.headers["location"] == "/account"


def test_direct_upload(monkeypatch):
    import pytest, boto3, storage
    moto = pytest.importorskip("moto")
    os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="cp-up")
        s3 = storage.S3Store("cp-up")
        monkeypatch.setattr(A, "store", s3)
        e, ce = client("erin")
        h = {"X-CSRF": ce}
        body = trace("direct upload")
        up = e.post("/api/upload", json={"bytes": len(body.encode())}, headers=h).json()
        assert up["key"].startswith("incoming/") and "Signature" in up["url"] and "incoming" in up["url"]
        assert e.post("/api/upload", json={"bytes": 50_000_000}, headers=h).status_code == 413
        s3.put(up["key"], body.encode())  # stands in for the browser's PUT to the bucket
        f, cf = client("frank")
        assert f.post("/api/draft", json={"title": "not mine", "key": up["key"]}, headers={"X-CSRF": cf}).status_code == 400
        r = e.post("/api/draft", json={"title": "direct upload", "key": up["key"]}, headers=h)
        assert r.status_code == 200, r.text
        keys = [o["Key"] for o in boto3.client("s3").list_objects_v2(Bucket="cp-up").get("Contents", [])]
        assert not any(k.startswith("incoming/") for k in keys) and any(k.startswith("drafts/") for k in keys)
        assert e.post("/api/draft", json={"title": "again", "key": up["key"]}, headers=h).status_code == 400


def test_upload_needs_bucket():
    g, cg = client("gwen")
    assert g.post("/api/upload", json={"bytes": 10}, headers={"X-CSRF": cg}).status_code == 404


def test_proxy_settings(monkeypatch):
    c = TestClient(A.app)
    monkeypatch.setattr(A, "ORIGIN_SECRET", "s3cret")
    assert c.get("/faq").status_code == 404
    assert c.get("/faq", headers={"X-Origin-Auth": "s3cret"}).status_code == 200
    monkeypatch.setattr(A, "ORIGIN_SECRET", "")
    from starlette.requests import Request
    req = lambda h: Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in h.items()], "client": ("10.0.0.1", 1)})
    assert A.client_ip(req({"X-Forwarded-For": "203.0.113.9"})) == "10.0.0.1"  # never trusted
    monkeypatch.setattr(A, "CLIENT_IP_HEADER", "CF-Connecting-IP")
    assert A.client_ip(req({"CF-Connecting-IP": "198.51.100.7"})) == "198.51.100.7"


def test_device_login_and_api_publish():
    A._hits.clear()
    e, ce = client("devuser")
    anon = TestClient(A.app)
    d = anon.post("/api/device", json={"label": "commontraces cli on box<script>"}).json()
    assert re.fullmatch(r"[A-Z]{4}-[A-Z]{4}", d["user_code"])
    assert anon.post("/api/device/token", json={"device_code": d["device_code"]}).status_code == 428
    # the page asks you to log in first, and comes back to the code
    r = anon.get(d["verification_path_complete"], follow_redirects=False)
    assert r.status_code == 303 and "next=%2Fdevice%3Fcode%3D" in r.headers["location"]
    page = e.get("/device?code=" + d["user_code"].lower().replace("-", "")).text
    assert d["user_code"] in page and "<script>" not in page and "commontraces cli on boxscript" in page
    assert e.post("/device", data={"code": d["user_code"], "action": "approve"}).status_code == 403  # csrf
    assert "Done" in e.post("/device", data={"code": d["user_code"], "action": "approve", "csrf": ce}).text
    got = anon.post("/api/device/token", json={"device_code": d["device_code"]}).json()
    assert got["name"] == "devuser" and got["token"].startswith("ct_")
    assert anon.post("/api/device/token", json={"device_code": d["device_code"]}).status_code == 410  # once only
    h = {"Authorization": f"Bearer {got['token']}"}
    assert anon.get("/api/me", headers=h).json()["name"] == "devuser"
    iid = anon.post("/api/draft", json={"title": "from device", "content": trace("dev")}, headers=h).json()["id"]
    assert anon.post(f"/api/item/{iid}/publish", json={}, headers=h).status_code == 400
    assert anon.post(f"/api/item/{iid}/publish", json={"confirm": "public"}, headers=h).status_code == 200
    assert "from device" in anon.get("/").text
    # a token uploads and publishes; it can't run the rest of the account
    d3 = anon.post("/api/device", json={}).json()
    assert anon.post("/device", data={"code": d3["user_code"], "action": "approve"}, headers=h).status_code == 403
    assert anon.post("/user/token", headers=h, follow_redirects=False).status_code == 403
    assert anon.post(f"/item/{iid}/delete", headers=h, follow_redirects=False).status_code == 403
    assert anon.get(f"/item/{iid}").status_code == 200
    # a denied code can't be used
    d2 = anon.post("/api/device", json={}).json()
    e.post("/device", data={"code": d2["user_code"], "action": "deny", "csrf": ce})
    assert anon.post("/api/device/token", json={"device_code": d2["device_code"]}).status_code == 403
    # removing the device stops its token
    tid = re.search(r'/user/token/(\d+)/revoke', e.get("/account").text).group(1)
    e.post(f"/user/token/{tid}/revoke", data={"csrf": ce})
    assert anon.get("/api/me", headers=h).status_code == 401


def test_install_files():
    c = TestClient(A.app)
    sh = c.get("/install.sh")
    assert sh.status_code == 200 and "__SITE__" not in sh.text and A.WHEEL_NAME in sh.text
    assert "__WHEEL__" not in c.get("/install.ps1").text
    assert "name: commontraces" in c.get("/skill.md").text
    import io, zipfile
    w = c.get("/dl/" + A.WHEEL_NAME)
    names = zipfile.ZipFile(io.BytesIO(w.content)).namelist()
    assert "commontraces.py" in names and any(n.endswith("entry_points.txt") for n in names)
    assert "Contribute your own traces" in c.get("/").text


def old(name, days=2):
    with A.db() as c:
        c.execute("update users set created=? where name=?", (A.time.time() - days * 86400, name))


def test_login_keeps_where_you_were_going():
    A._hits.clear()
    c, _ = client("Nextuser")
    anon = TestClient(A.app)
    nxt = "/device?code=ABCD-EFGH"
    r = anon.post("/login", data={"name": "nextuser", "pw": "wrong-password", "next": nxt}, follow_redirects=False)
    assert "next=%2Fdevice%3Fcode%3DABCD-EFGH" in r.headers["location"] and "err=" in r.headers["location"]
    assert 'name="next" value="/device?code=ABCD-EFGH"' in anon.get(r.headers["location"]).text
    r = anon.post("/signup", data={"name": "nextuser", "pw": "password123", "next": nxt}, follow_redirects=False)
    assert "taken" in r.headers["location"] and "next=%2Fdevice" in r.headers["location"]
    # names log in whatever their case, and next never leaves the site
    r = anon.post("/login", data={"name": "nextUSER", "pw": "password123", "next": nxt}, follow_redirects=False)
    assert r.headers["location"] == nxt
    for bad in ("//evil.example", "https://evil.example", "/\\evil.example"):
        r = anon.post("/login", data={"name": "nextuser", "pw": "password123", "next": bad}, follow_redirects=False)
        assert r.headers["location"] == "/"


def test_same_trace_new_title_is_a_duplicate():
    a, ca = client("dupa")
    b, cb = client("dupb")
    r = a.post("/api/draft", json={"title": "first title", "content": trace("dup")}, headers={"X-CSRF": ca})
    iid = r.json()["id"]
    r = a.post("/api/draft", json={"title": "another title", "content": trace("dup")}, headers={"X-CSRF": ca})
    assert r.status_code == 409 and f"/item/{iid}" in r.json()["error"]       # yours: here it is
    r = b.post("/api/draft", json={"title": "third title", "content": trace("dup")}, headers={"X-CSRF": cb})
    assert r.status_code == 409 and "/item/" not in r.json()["error"]         # someone else's: no link
    for body in ([1, 2], "text", {"title": "no content"}, {"title": "empty one", "content": "  "}):
        assert a.post("/api/draft", json=body, headers={"X-CSRF": ca}).status_code == 400


def test_flags_hide_and_an_admin_restores():
    A._hits.clear()
    with A.db() as c:
        c.execute("update users set is_admin=0")
    o, co = client("owner1")
    iid = o.post("/api/draft", json={"title": "to be flagged", "content": trace("flagme")}, headers={"X-CSRF": co}).json()["id"]
    f1, c1 = client("flag1"); old("flag1"); old("owner1")
    assert f1.post(f"/item/{iid}/flag", data={"csrf": c1}).status_code == 404          # a draft can't be flagged
    assert f1.post("/item/99999/flag", data={"csrf": c1}).status_code == 404
    o.post(f"/item/{iid}/publish", data={"csrf": co, "ack": "yes"})
    assert o.post(f"/item/{iid}/flag", data={"csrf": co}).status_code == 404           # nor your own
    f1.post(f"/item/{iid}/comment", data={"csrf": c1, "text": "spam spam spam"})
    cid = int(re.search(r"/comment/(\d+)/delete", f1.get(f"/item/{iid}").text).group(1))
    assert o.post(f"/comment/{cid}/delete", data={"csrf": co}).status_code == 404      # only its author or an admin
    assert "/comment/" not in o.get(f"/item/{iid}").text
    flaggers = [(f1, c1)]
    for n in ("flag2", "flag3"):
        A._hits.clear()
        flaggers.append(client(n)); old(n)
    for f, cf in flaggers:
        f.post(f"/item/{iid}/flag", data={"csrf": cf})
        f.post(f"/item/{iid}/flag", data={"csrf": cf})      # twice counts once
    anon = TestClient(A.app)
    assert anon.get(f"/item/{iid}").status_code == 404 and "to be flagged" not in anon.get("/").text
    assert "This trace is hidden" in o.get(f"/item/{iid}").text and "Put it back" not in o.get(f"/item/{iid}").text
    assert A._export_due.is_set()
    A._hits.clear()
    adm, cadm = client("boss")
    with A.db() as c:
        c.execute("update users set is_admin=1 where name='boss'")
    assert "to be flagged" in adm.get("/account").text and "Flagged and hidden" in adm.get("/account").text
    assert "Flagged and hidden" not in o.get("/account").text
    assert o.post(f"/item/{iid}/restore", data={"csrf": co}).status_code == 404
    assert adm.post(f"/item/{iid}/restore", data={"csrf": cadm}, follow_redirects=False).status_code == 303
    assert anon.get(f"/item/{iid}").status_code == 200 and anon.get(f"/item/{iid}.jsonl").status_code == 200
    for f, cf in flaggers:                                   # the same three can't hide it again
        f.post(f"/item/{iid}/flag", data={"csrf": cf})
    assert anon.get(f"/item/{iid}").status_code == 200
    assert adm.post(f"/comment/{cid}/delete", data={"csrf": cadm}, follow_redirects=False).status_code == 303
    assert "spam spam spam" not in anon.get(f"/item/{iid}").text
    # admins aren't held to the new-account publishing limit
    ids = [adm.post("/api/draft", json={"title": f"seed {i}", "content": trace(f"seed{i}")}, headers={"X-CSRF": cadm}).json()["id"] for i in range(5)]
    assert [adm.post(f"/item/{i}/publish", data={"csrf": cadm, "ack": "yes"}, follow_redirects=False).status_code for i in ids] == [303] * 5


def test_head_and_headers():
    c = TestClient(A.app)
    r = c.head("/faq")
    assert r.status_code == 200 and r.content == b"" and r.headers["x-frame-options"] == "DENY"
    assert c.head("/install.sh").status_code == 200 and c.head("/static/style.css").status_code == 200
    assert c.head("/nope").status_code == 404
    assert c.get("/faq").headers["x-content-type-options"] == "nosniff"


def test_export_file():
    import gzip
    a, ca = client("exporter")
    iid = a.post("/api/draft", json={"title": "goes in the export", "content": trace("export")}, headers={"X-CSRF": ca}).json()["id"]
    a.post(f"/item/{iid}/publish", data={"csrf": ca, "ack": "yes"})
    n = A.write_export()
    rows = [json.loads(l) for l in gzip.decompress(A.store.get(A.INDEX_KEY)).decode().splitlines()]
    assert n == len(rows) and any(r["title"] == "goes in the export" and r["license"] == "CC0-1.0" for r in rows)
    A._export_due.clear()
    a.post(f"/item/{iid}/delete", data={"csrf": ca})
    assert A._export_due.is_set()                          # deleting a published trace asks for a fresh index
    A.write_export()
    assert "goes in the export" not in gzip.decompress(A.store.get(A.INDEX_KEY)).decode()


def test_drafts_come_straight_from_the_bucket(monkeypatch):
    import pytest, boto3, storage
    moto = pytest.importorskip("moto")
    os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="cp-drafts")
        monkeypatch.setattr(A, "store", storage.S3Store("cp-drafts"))
        monkeypatch.setattr(A, "PUBLIC_URL", "https://files.example.org")
        d, cd = client("drafty")
        iid = d.post("/api/draft", json={"title": "a private draft", "content": trace("presign")}, headers={"X-CSRF": cd}).json()["id"]
        src = re.search(r'data-src="([^"]+)"', d.get(f"/item/{iid}").text).group(1).replace("&amp;", "&")
        assert "/drafts/" in src and "X-Amz-Signature=" in src and "X-Amz-Expires=600" in src
        r = d.get(f"/item/{iid}.jsonl", follow_redirects=False)
        assert r.status_code == 302 and "response-content-disposition=attachment" in r.headers["location"]
        assert TestClient(A.app).get(f"/item/{iid}.jsonl", follow_redirects=False).status_code == 404   # still private
        d.post(f"/item/{iid}/publish", data={"csrf": cd, "ack": "yes"})
        assert 'data-src="https://files.example.org/traces/' in d.get(f"/item/{iid}").text
        assert A.write_export() >= 1 and boto3.client("s3").head_object(Bucket="cp-drafts", Key=A.INDEX_KEY)["ContentLength"] > 0
        # an upload that never became a draft is swept once it's a day old, and nothing else is
        A.store.put("incoming/7/abandoned.jsonl", b"{}")
        assert A.store.sweep("incoming/", 86400) == 0 and A.store.size("incoming/7/abandoned.jsonl") == 2
        keys = lambda: {o["Key"] for o in boto3.client("s3").list_objects_v2(Bucket="cp-drafts").get("Contents", [])}
        before = keys()
        assert A.store.sweep("incoming/", -60) == 1 and before - keys() == {"incoming/7/abandoned.jsonl"}


def test_change_password():
    A._hits.clear()
    a, ca = client("pwuser")
    other = TestClient(A.app)                                   # the same person in a second browser
    other.post("/login", data={"name": "pwuser", "pw": "password123"})
    assert "pwuser" in other.get("/account").text
    assert a.post("/user/password", data={"old": "password123", "new": "new-password-1"}).status_code == 403   # no csrf
    assert a.post("/user/password", data={"csrf": ca, "old": "wrong-one", "new": "new-password-1"}).status_code == 400
    assert a.post("/user/password", data={"csrf": ca, "old": "password123", "new": "short"}).status_code == 400
    r = a.post("/user/password", data={"csrf": ca, "old": "password123", "new": "new-password-1"}, follow_redirects=False)
    assert r.status_code == 303 and "Password changed" in a.get(r.headers["location"]).text
    assert other.get("/account", follow_redirects=False).status_code == 303      # the other browser is logged out
    fresh = TestClient(A.app)
    assert "wrong" in fresh.post("/login", data={"name": "pwuser", "pw": "password123"}, follow_redirects=False).headers["location"]
    assert fresh.post("/login", data={"name": "pwuser", "pw": "new-password-1"}, follow_redirects=False).headers["location"] == "/"


def test_static_files_are_versioned():
    a, _ = client("staticv")
    page = a.get("/submit").text
    v = re.search(r'/static/submit\.js\?v=([0-9a-f]{10})"', page).group(1)
    assert v == A.STATIC_V and f"/static/style.css?v={v}" in page
    assert a.get(f"/static/submit.js?v={v}").status_code == 200
    assert f"style.css?v={v}" in a.get("/item/999999").text          # the error page too


def test_draft_page_keeps_the_clis_rating():
    a, ca = client("rated")
    post = lambda extra, **kw: a.post("/api/draft", json={"title": "rated draft", "content": trace(extra), **kw}, headers={"X-CSRF": ca}).json()["id"]
    plain, high, junk = post("r1"), post("r2", privacy="high"), post("r3", privacy={"level": "<b>"})
    assert "Nothing stood out" in a.get(f"/item/{plain}").text and "Nothing stood out" in a.get(f"/item/{junk}").text
    page = a.get(f"/item/{high}").text
    assert '<b class="err">high</b>' in page and "commontraces check" in page and "Nothing stood out" not in page
    a.post(f"/item/{high}/publish", data={"csrf": ca, "ack": "yes"})
    with A.db() as c:                                           # the rating was for the draft page only
        assert c.execute("select cli_privacy from items where id=?", (high,)).fetchone()["cli_privacy"] is None


def test_publish_anonymously():
    a, ca = client("anna")
    b, cb = client("ben")
    h = {"X-CSRF": ca}
    # marked when it's uploaded: the draft still belongs to anna, or she couldn't read it
    iid = a.post("/api/draft", json={"title": "anonymous one", "content": trace("anon 1"), "anonymous": True}, headers=h).json()["id"]
    page = a.get(f"/item/{iid}").text
    assert 'name="anonymous" value="yes" checked' in page and b.get(f"/item/{iid}").status_code == 404
    me = a.get("/api/me").json()
    assert me["drafts"][0]["anonymous"] is True and me["daily_limit"] == 3
    assert a.post(f"/item/{iid}/publish", data={"csrf": ca, "ack": "yes", "anonymous": "yes"}, follow_redirects=False).status_code == 303
    with A.db() as c:
        row = c.execute("select user_id, anonymous, published, created from items where id=?", (iid,)).fetchone()
    assert row["user_id"] is None and row["anonymous"] == 1
    assert row["published"] % 3600 == 0 and row["created"] == row["published"]     # no exact time to match against
    # it's public, and nothing ties it to anna: not her page, her counts, the download, or "yours"
    assert "anonymous one" in b.get("/").text and b.get(f"/item/{iid}").status_code == 200
    mine = a.get("/user/anna").text
    assert "anonymous one" not in mine and "0 traces" in mine
    assert "yours" not in a.get(f"/item/{iid}").text and "yours" not in a.get("/").text
    line = [json.loads(l) for l in b.get("/data/index.jsonl").text.splitlines() if "anonymous one" in l][0]
    assert "author" not in line and "anna" not in json.dumps(line)
    assert a.get("/api/me").json()["traces"] == 0
    # so she can't delete it; an admin can
    assert a.post(f"/item/{iid}/delete", data={"csrf": ca}, follow_redirects=False).status_code == 404
    assert b.get(f"/item/{iid}").status_code == 200
    # feedback on it counts as feedback on someone else's trace
    b.post(f"/item/{iid}/comment", data={"csrf": cb, "text": "step 1 is fine"})
    assert "1 note" in b.get("/user/ben").text and "submitter" not in b.get(f"/item/{iid}").text
    # the same trace can't be uploaded again, by her or anyone
    assert a.post("/api/draft", json={"title": "again", "content": trace("anon 1")}, headers=h).json()["error"] == "this exact trace is already here"
    # unticking the box on a draft marked anonymous publishes it under the account after all
    i2 = a.post("/api/draft", json={"title": "named after all", "content": trace("anon 2"), "anonymous": True}, headers=h).json()["id"]
    a.post(f"/item/{i2}/publish", data={"csrf": ca, "ack": "yes"}, follow_redirects=False)
    assert "named after all" in a.get("/user/anna").text
    # anonymous ones count toward the day's limit too: 1 anonymous + 1 named, so one more and then no
    ids = [a.post("/api/draft", json={"title": f"more {i}", "content": trace(f"anon more {i}")}, headers=h).json()["id"] for i in range(2)]
    codes = [a.post(f"/item/{i}/publish", data={"csrf": ca, "ack": "yes", "anonymous": "yes"}, follow_redirects=False).status_code for i in ids]
    assert codes == [303, 429]
    with A.db() as c:
        assert c.execute("select user_id from items where id=?", (ids[1],)).fetchone()["user_id"] is not None   # still her draft
        admin = c.execute("select name from users where is_admin=1").fetchone()["name"]
        c.execute("update users set is_admin=1 where name='ben'")
    assert b.post(f"/item/{iid}/delete", data={"csrf": cb}, follow_redirects=False).status_code == 303
    assert b.get(f"/item/{iid}").status_code == 404
    with A.db() as c:
        c.execute("update users set is_admin=0 where name='ben' and name<>?", (admin,))


def test_the_cli_publishes_anonymously():
    A._hits.clear()
    e, ce = client("cliuser")
    tok = re.search(r'<code class="code">(ct_[^<]+)</code>', e.post("/user/token", data={"csrf": ce}).text).group(1)
    h = {"Authorization": f"Bearer {tok}"}
    api = TestClient(A.app)
    marked = api.post("/api/draft", json={"title": "marked at upload", "content": trace("cli anon 1"), "anonymous": True}, headers=h).json()["id"]
    plain = api.post("/api/draft", json={"title": "asked at publish", "content": trace("cli anon 2")}, headers=h).json()["id"]
    named = api.post("/api/draft", json={"title": "kept under the account", "content": trace("cli anon 3")}, headers=h).json()["id"]
    # left unsaid, a draft goes up the way it was marked
    assert api.post(f"/api/item/{marked}/publish", json={"confirm": "public"}, headers=h).json()["anonymous"] is True
    assert api.post(f"/api/item/{plain}/publish", json={"confirm": "public", "anonymous": True}, headers=h).json()["anonymous"] is True
    assert api.post(f"/api/item/{named}/publish", json={"confirm": "public"}, headers=h).json()["anonymous"] is False
    with A.db() as c:
        owners = [c.execute("select user_id from items where id=?", (i,)).fetchone()["user_id"] for i in (marked, plain, named)]
    assert owners[0] is None and owners[1] is None and owners[2] is not None
    assert api.get("/api/me", headers=h).json()["traces"] == 1


def test_an_older_database_lets_traces_lose_their_account(tmp_path):
    import sqlite3, db as D
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("""
        create table users(id integer primary key, name text unique not null, pw text not null, created real not null,
          about text default '', is_admin integer default 0, api_token text unique);
        create table items(id integer primary key, user_id integer not null, kind text not null, title text not null,
          notes text default '', outcome text default 'unsure', harness text, model text, blob_key text not null,
          bytes integer default 0, search_text text default '', n_msgs integer default 0, n_tools integer default 0,
          sha text unique, created real not null, published real, flags integer default 0, dead integer default 0,
          points integer default 0);
        create index items_pub on items(published);
        create index items_user on items(user_id);
        insert into users(name, pw, created) values('old', 'x', 1);
        insert into items(user_id, kind, title, blob_key, sha, created, published) values(1, 'trace', 'kept', 'k', 's', 1, 2);
    """)
    con.commit(); con.close()
    d = D.DB(path)
    d.init()
    d.init()  # and again changes nothing
    with d() as c:
        it = c.execute("select * from items").fetchone()
        assert it["title"] == "kept" and it["user_id"] == 1 and it["anonymous"] == 0
        c.execute("update items set user_id=null where id=?", (it["id"],))
        cols = {r["name"]: r["notnull"] for r in c.execute("pragma table_info(items)").fetchall()}
        assert cols["user_id"] == 0 and "points" not in cols
        names = {r["name"] for r in c.execute("select name from sqlite_master where type='index' and tbl_name='items'").fetchall()}
        assert {"items_pub", "items_user"} <= names
        assert not c.execute("select 1 from sqlite_master where name='items_old'").fetchall()


def test_a_copy_is_refused_before_it_is_sent(monkeypatch):
    import pytest, boto3, storage
    moto = pytest.importorskip("moto")
    os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="cp-copy")
        monkeypatch.setattr(A, "store", storage.S3Store("cp-copy"))
        e, ce = client("copier")
        f, cf = client("other")
        body = ct.to_sts("pi", "m", [{"role": "user", "content": "a copy"}, {"role": "assistant", "content": "ok"}])
        sha = ct.msgs_sha(ct.detect_and_convert(body)[2])
        ask = {"bytes": len(body.encode()), "sha": sha}
        assert e.post("/api/upload", json=ask, headers={"X-CSRF": ce}).status_code == 200     # nothing there yet
        iid = e.post("/api/draft", json={"title": "the first copy", "content": body}, headers={"X-CSRF": ce}).json()["id"]
        r = e.post("/api/upload", json=ask, headers={"X-CSRF": ce})
        assert r.status_code == 409 and f"/item/{iid}" in r.json()["error"]
        assert f.post("/api/upload", json=ask, headers={"X-CSRF": cf}).json()["error"] == "this exact trace is already here"
        # asking doesn't use up the hour's uploads
        for _ in range(70):
            assert e.post("/api/upload", json=ask, headers={"X-CSRF": ce}).status_code == 409
        assert e.post("/api/upload", json={"bytes": 10}, headers={"X-CSRF": ce}).status_code == 200


def test_the_prompt_for_agents():
    c = TestClient(A.app)
    p = c.get("/prompt.txt")
    assert p.status_code == 200 and "__SITE__" not in p.text and "/skill.md" in p.text and "wait for my OK" in p.text
    import html
    front = html.unescape(c.get("/").text)
    assert p.text.strip() in front and "works over ssh" not in front
    # the README carries the same prompt, with the public address
    readme = open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "README.md")).read()
    want = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "install", "prompt.txt")).read().replace("__SITE__", "https://commontraces.org").strip()
    assert want in readme


def test_the_site_reads_a_draft_again_before_it_goes_public(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    asked = []

    def model(text, session=True):
        asked.append(text)
        if "Dana Whitfield" in text:
            return {"hold": True, "session": True, "findings": [
                {"step": 1, "kind": "person", "text": "Dana Whitfield", "why": "A named person and what she owes."}]}
        return {"hold": False, "session": True, "findings": []}
    monkeypatch.setattr(A.check, "read", model)
    a, ca = client("cora")
    b, _ = client("carl")
    h = {"X-CSRF": ca}
    assert "read my trace again when I publish" in a.get("/faq").text and "use-model" not in a.get("/submit").text
    iid = a.post("/api/draft", json={"title": "chase an invoice", "content": trace("and ask Dana Whitfield what she owes")},
                 headers=h).json()["id"]
    # held: it stays a draft, and its page says what was found and where
    r = a.post(f"/item/{iid}/publish", data={"csrf": ca, "ack": "yes"}, follow_redirects=False)
    assert r.status_code == 303 and b.get(f"/item/{iid}").status_code == 404
    page = a.get(f"/item/{iid}").text
    assert "Not published" in page and "Dana Whitfield" in page and "Replace these with placeholders" in page
    assert 'name="ack"' not in page and len(asked) == 1 and "step 1 (user)" in asked[0]
    # asking again gets the same answer without paying for another read
    r = a.post(f"/api/item/{iid}/publish", json={"confirm": "public"}, headers=h)
    assert r.status_code == 422 and "step 1: A named person" in r.json()["error"] and len(asked) == 1
    assert a.get("/api/me").json()["drafts"][0]["held"] is True
    # one click swaps what it found for a placeholder, in the draft itself
    assert b.post(f"/item/{iid}/replace", data={"csrf": ca}).status_code in (403, 404)
    r = a.post(f"/item/{iid}/replace", data={"csrf": ca}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("replaced=1")
    text = a.get(f"/item/{iid}.jsonl").text
    assert "Dana Whitfield" not in text and "[NAME_1]" in text
    assert "Replaced 1 value." in a.get(r.headers["location"]).text
    # then it's read afresh, and goes out
    assert a.post(f"/api/item/{iid}/publish", json={"confirm": "public"}, headers=h).status_code == 200
    assert len(asked) == 2 and b.get(f"/item/{iid}").status_code == 200
    # if the model can't be reached, nothing goes out, and the try isn't used up
    def down(text, session=True):
        raise A.check.Unavailable("no route")
    monkeypatch.setattr(A.check, "read", down)
    two = a.post("/api/draft", json={"title": "second one", "content": trace("something else")}, headers=h).json()["id"]
    r = a.post(f"/api/item/{two}/publish", json={"confirm": "public"}, headers=h)
    assert r.status_code == 503 and b.get(f"/item/{two}").status_code == 404
    with A.db() as c:
        uid = c.execute("select id from users where name='cora'").fetchone()["id"]
    assert len(A._hits[f"check:{uid}"]) == 2 and len(A._hits["check:all"]) == 2
    # an account gets twice its daily publishes in checks, then waits
    monkeypatch.setattr(A.check, "read", model)
    A._hits[f"check:{uid}"] = [__import__("time").time()] * 6
    r = a.post(f"/api/item/{two}/publish", json={"confirm": "public"}, headers=h)
    assert r.status_code == 429 and "checked today" in r.json()["error"]
    # and the whole site has a ceiling for the day
    A._hits[f"check:{uid}"] = []
    monkeypatch.setattr(A, "CHECK_DAILY", 2)
    assert a.post(f"/api/item/{two}/publish", json={"confirm": "public"}, headers=h).status_code == 503
    assert A._hits[f"check:{uid}"] == []


def test_what_the_model_is_shown():
    msgs = [{"role": "user", "content": "read the customers table"},
            {"role": "assistant", "content": "ok", "reasoningContent": "they want the list",
             "toolCalls": [{"id": "1", "function": {"name": "sql", "arguments": "select * from customers"}}]},
            {"role": "tool", "content": "row " * 5000 + "LAST ROW"}, {"role": "assistant", "content": "done"}]
    d = A.check.digest(msgs, "a title", "some notes", budget=2000)
    assert "Title: a title" in d and "Notes: some notes" in d and "--- step 1 (user)\nread the customers table" in d
    assert "[calls sql] select * from customers" in d and "[the agent's reasoning] they want the list" in d
    assert "characters left out" in d and d.rstrip().endswith("done") and "LAST ROW" in d and len(d) < 3000
    # what people typed is never shortened to make room for tool output
    long = [{"role": "user", "content": "word " * 300}, {"role": "tool", "content": "x" * 50_000}, {"role": "assistant", "content": "k"}]
    assert "word " * 300 in A.check.digest(long, budget=2000)


def test_not_for_storing_files(monkeypatch):
    a, ca = client("stan")
    h = {"X-CSRF": ca}
    rows = [{"type": "user", "sessionId": "s", "uuid": "1", "message": {"role": "user", "content": "keep this " + "ab" * 150_000}},
            {"type": "assistant", "sessionId": "s", "uuid": "2", "message": {"id": "m", "model": "x", "role": "assistant",
                                                                             "content": [{"type": "text", "text": "ok"}]}}]
    r = a.post("/api/draft", json={"title": "a file in disguise", "content": "\n".join(json.dumps(x) for x in rows)}, headers=h)
    assert r.status_code == 422 and "doesn't read like an agent session" in r.json()["error"]
    r = a.post("/api/draft", json={"title": "big notes", "kind": "artifact", "content": "notes " * 200_000}, headers=h)
    assert r.status_code == 413 and "1 MB" in r.json()["error"]
    # ordinary long sessions pass
    words = "the agent read the file and then ran the tests again because one of them failed on the second assertion\n" * 3000
    assert ct.not_a_session(words) is None and ct.not_a_session("x" * 100) is None
    import hashlib
    packed = " ".join(hashlib.sha256(str(i).encode()).hexdigest() for i in range(5000))
    assert "packed or random" in ct.not_a_session(packed)
    # and an account has so many bytes a day
    monkeypatch.setattr(A, "DAILY_BYTES", 400)
    assert a.post("/api/draft", json={"title": "first of the day", "content": trace("one")}, headers=h).status_code == 200
    r = a.post("/api/draft", json={"title": "second of the day", "content": trace("two")}, headers=h)
    assert r.status_code == 429 and "in the last day" in r.json()["error"]


def test_for_search_engines():
    a, ca = client("sara")
    iid = a.post("/api/draft", json={"title": "teach the parser about tabs", "content": trace("in the parser"),
                                     "notes": "It worked on the second try."}, headers={"X-CSRF": ca}).json()["id"]
    assert '<meta name="robots" content="noindex">' in a.get(f"/item/{iid}").text  # a draft
    a.post(f"/item/{iid}/publish", data={"csrf": ca, "ack": "yes"})
    anon = TestClient(A.app)
    page = anon.get(f"/item/{iid}").text
    assert f'<link rel="canonical" href="http://testserver/item/{iid}">' in page and "noindex" not in page
    assert '<meta name="description" content="It worked on the second try.">' in page
    front = anon.get("/").text
    assert "<title>commontraces: real coding-agent traces in the public domain</title>" in front
    assert "level the playing field" in front and "Everything published here is CC0" in front
    assert "source</a>" not in front and "open source" not in front  # only once the repository is public
    robots = anon.get("/robots.txt").text
    assert "Disallow: /api/" in robots and "Sitemap: http://testserver/sitemap.xml" in robots
    assert f"<loc>http://testserver/item/{iid}</loc>" in anon.get("/sitemap.xml").text
    assert '"@type": "Dataset"' in anon.get("/data").text
    assert anon.get("/favicon.ico").headers["content-type"] == "image/png" and "favicon.svg" in front
    assert 'content="noindex"' in a.get("/user/sara").text and 'content="noindex"' in anon.get("/search?q=tabs").text
