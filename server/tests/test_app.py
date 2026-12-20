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
    d = [json.loads(l) for l in b.get("/dump.jsonl").text.splitlines()]
    assert d[0]["feedback"][0]["verdict"] == "bad" and d[0]["license"] == "CC0-1.0"
    r = a.post("/api/draft", json={"title": "fix a bug", "content": trace()}, headers={"X-CSRF": ca})
    assert r.status_code == 409  # duplicate
    # traces are never linked to their submitter in public
    assert "fix a bug" not in b.get("/user/alice").text and "fix a bug" in a.get("/user/alice").text
    assert "alice" not in b.get(f"/item/{iid}").text and "alice" not in b.get("/").text
    assert "alice" not in b.get("/dump.jsonl").text
    a.post(f"/item/{iid}/comment", data={"csrf": ca, "text": "my own note"})
    assert "submitter" in b.get(f"/item/{iid}").text and "alice" not in b.get(f"/item/{iid}").text
    assert "fix a bug" in b.get("/search?q=bug").text and "fix a bug" not in b.get("/search?q=zebra").text
    assert b.get("/leaders").status_code == 404
    # stats and trace list stay private until alice turns them on
    assert "1 trace" not in b.get("/user/alice").text and "1 trace" in a.get("/user/alice").text
    assert "1 note" in b.get("/user/bob").text and "1 note" not in a.get("/user/bob").text
    a.post("/user/privacy", data={"csrf": ca, "show_stats": "yes"})
    assert "1 trace" in b.get("/user/alice").text and "fix a bug" not in b.get("/user/alice").text
    assert "alice" not in b.get(f"/item/{iid}").text
    a.post("/user/privacy", data={"csrf": ca, "show_stats": "yes", "show_traces": "yes"})
    assert "fix a bug" in b.get("/user/alice").text
    assert "by <a href=\"/user/alice\">" in b.get(f"/item/{iid}").text and "/user/alice" in b.get("/").text
    assert json.loads(b.get("/dump.jsonl").text.splitlines()[0])["author"] == "alice"
    a.post("/user/privacy", data={"csrf": ca})
    assert "fix a bug" not in b.get("/user/alice").text and "alice" not in b.get(f"/item/{iid}").text
    assert "author" not in b.get("/dump.jsonl").text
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
    r = anon.get("/dump.jsonl", follow_redirects=False)
    assert r.headers["location"] == "https://files.example.org/exports/all.jsonl.gz"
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
