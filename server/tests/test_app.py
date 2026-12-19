import json, os, re, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ["CP_DATA_DIR"] = tempfile.mkdtemp()
from fastapi.testclient import TestClient
import app as A, cpl

def trace(extra=""):
    rows = [{"type":"user","sessionId":"s","uuid":"1","cwd":"/Users/jane/p","message":{"role":"user","content":"fix the bug "+extra}},
            {"type":"assistant","sessionId":"s","uuid":"2","message":{"id":"m","model":"claude-x","role":"assistant","content":[{"type":"text","text":"done"}]}}]
    return "\n".join(json.dumps(r) for r in rows)

def client(name):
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
    c.post("/user/token", data={"csrf": cc})
    tok = re.search(r"<code>(cpl_[^<]+)</code>", c.get("/user/carol").text).group(1)
    anon = TestClient(A.app)
    sts = cpl.to_sts("pi", "m", [{"role":"user","content":"a"},{"role":"assistant","content":"b"}])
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
    assert r.headers["location"] == "/"
