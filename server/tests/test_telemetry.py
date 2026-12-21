"""What the site counts and sends to PostHog, and what it must never send."""
import json, os, re, sys, tempfile, uuid
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("CP_DATA_DIR", tempfile.mkdtemp())
import pytest
from fastapi.testclient import TestClient
import app as A
import telemetry as T

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


def trace(extra=""):
    rows = [{"type": "user", "sessionId": "s", "uuid": "1", "cwd": "/Users/jane/p", "message": {"role": "user", "content": "count the rows " + extra}},
            {"type": "assistant", "sessionId": "s", "uuid": "2", "message": {"id": "m", "model": "claude-x", "role": "assistant", "content": [{"type": "text", "text": "done"}]}}]
    return "\n".join(json.dumps(r) for r in rows)


@pytest.fixture
def sent(monkeypatch):
    """Counting on, with no thread and no network: a test reads what was queued."""
    monkeypatch.setattr(T, "KEY", "phc_test")
    monkeypatch.setattr(T, "_start", lambda: None)
    T._queue.clear(); T._sessions.clear(); A._hits.clear()
    yield lambda: [T._queue.popleft() for _ in range(len(T._queue))]
    T._queue.clear()


def signed_up(name):
    A._hits.clear()
    c = TestClient(A.app, headers={"User-Agent": FIREFOX})
    assert c.post("/signup", data={"terms": "yes", "name": name, "pw": "password123"}, follow_redirects=False).status_code == 303
    return c, re.search(r'data-csrf="([0-9a-f]+)"', c.get("/contribute").text).group(1)


def test_nothing_is_counted_without_a_key():
    assert not T.on()
    T._queue.clear()
    c = TestClient(A.app, headers={"User-Agent": FIREFOX})
    page = c.get("/").text
    assert c.get("/install.sh").status_code == 200 and c.post("/e", data={"n": "copied", "what": "prompt"}).status_code == 204
    assert len(T._queue) == 0 and T._thread is None
    assert "data-counting" not in page  # so the copy button tells the server nothing


def test_a_page_view(sent):
    c = TestClient(A.app, headers={"User-Agent": FIREFOX})
    r = c.get("/?utm_source=hn&token=SECRET123", headers={"Referer": "https://news.ycombinator.com/item?id=4242", "CF-IPCountry": "ca"})
    assert r.status_code == 200 and "<body data-counting>" in r.text
    [e] = sent()
    p = e["properties"]
    assert e["event"] == "$pageview" and p["$pathname"] == "/" and p["$current_url"].endswith("/?utm_source=hn")
    assert p["utm_source"] == "hn" and p["$geoip_country_code"] == "CA" and p["client"] == "browser" and p["signed_in"] is False
    assert p["$referring_domain"] == "news.ycombinator.com" and p["$referrer"] == "https://news.ycombinator.com/item"
    # no profile of the visitor is kept, and PostHog doesn't look up where the server is
    assert p["$process_person_profile"] is False and p["$geoip_disable"] is True
    assert uuid.UUID(p["$session_id"]).version == 7
    # the visitor is a hash; the address, and anything else in the query string, isn't sent
    assert re.fullmatch(r"v_[0-9a-f]{24}", e["distinct_id"])
    assert "SECRET123" not in json.dumps(e) and "4242" not in json.dumps(e) and "testclient" not in json.dumps(e)
    # a visit with no referrer is a direct one, and one page to the next on this site says nothing
    c.get("/faq"); c.get("/faq", headers={"Referer": "http://testserver/"})
    direct, inside = sent()
    assert direct["properties"]["$referrer"] == direct["properties"]["$referring_domain"] == "$direct"
    assert "$referrer" not in inside["properties"]
    assert direct["properties"]["$session_id"] == p["$session_id"] and direct["distinct_id"] == e["distinct_id"]


def test_what_is_not_a_page_view(sent):
    c = TestClient(A.app)
    for ua in ("curl/8.5.0", GOOGLEBOT, "Twitterbot/1.0", "commontraces-check/1", ""):
        assert c.get("/", headers={"User-Agent": ua}).status_code == 200
    human = {"User-Agent": FIREFOX}
    assert c.head("/", headers=human).status_code == 200                       # an uptime check
    assert c.get("/", headers={**human, "Sec-Purpose": "prefetch;prerender"}).status_code == 200  # a page the browser fetched ahead
    assert c.get("/no-such-page", headers=human).status_code == 404
    assert c.get("/static/style.css", headers=human).status_code == 200
    assert c.get("/rules.json", headers=human).status_code == 200              # not a page
    assert c.get("/new", headers=human, follow_redirects=False).status_code in (301, 302, 307)
    assert sent() == []


def test_the_steps_between_a_visit_and_a_trace(sent):
    c = TestClient(A.app)
    c.get("/install.sh", headers={"User-Agent": "curl/8.5.0"})
    c.get("/install.ps1", headers={"User-Agent": "Mozilla/5.0 (Windows NT; Windows NT 10.0; en-US) WindowsPowerShell/5.1.26100.2161"})
    c.get("/skill.md", headers={"User-Agent": "Claude-User/1.0"})
    c.get("/api/cli", headers={"User-Agent": "commontraces/0.4.7"})
    c.head("/install.sh", headers={"User-Agent": "curl/8.5.0"})  # `curl -I` isn't an install
    c.get("/install.sh", headers={"User-Agent": GOOGLEBOT})      # nor is a search engine reading the script
    got = sent()
    assert [(e["event"], e["properties"].get("script")) for e in got] == [
        ("installer_fetched", "sh"), ("installer_fetched", "ps1"), ("skill_read", None), ("cli_update_check", None)]
    assert got[0]["properties"]["client"] == "other" and got[0]["properties"]["$pathname"] == "/install.sh"
    assert got[3]["properties"]["client"] == "cli" and got[3]["properties"]["cli_version"] == "0.4.7"
    # a browser and a cli at one address are one visitor, in one visit
    c.get("/", headers={"User-Agent": FIREFOX})
    [view] = sent()
    assert view["distinct_id"] == got[3]["distinct_id"] and view["properties"]["$session_id"] == got[3]["properties"]["$session_id"]


def test_no_name_and_no_trace_id_is_sent(sent):
    c, csrf = signed_up("telemetry-ann")
    r = c.post("/api/draft", json={"title": "count the rows", "content": trace("of a table")}, headers={"X-CSRF": csrf})
    assert r.status_code == 200, r.text
    iid = r.json()["id"]
    assert c.get(f"/item/{iid}").status_code == 200 and c.get("/user/telemetry-ann").status_code == 200
    assert c.post(f"/item/{iid}/publish", data={"csrf": csrf, "ack": "yes"}, follow_redirects=False).status_code == 303
    c.post(f"/item/{iid}/comment", data={"csrf": csrf, "text": "it never ran the query", "step": "2", "verdict": "bad"})
    assert c.post(f"/item/{iid}/delete", data={"csrf": csrf}, follow_redirects=False).status_code == 303
    got = sent()
    names = [e["event"] for e in got]
    assert [n for n in names if n != "$pageview"] == ["signed_up", "draft_saved", "published", "feedback_left", "deleted"]
    by = {e["event"]: e["properties"] for e in got}
    assert by["signed_up"]["gave_email"] is False and by["signed_up"]["signed_in"] is False
    assert by["draft_saved"]["kind"] == "trace" and by["draft_saved"]["harness"] and by["draft_saved"]["signed_in"] is True
    assert by["draft_saved"]["anonymous"] is False and by["published"]["anonymous"] is False
    assert by["feedback_left"]["verdict"] == "bad" and by["feedback_left"]["on_a_step"] is True and by["deleted"]["was"] == "published"
    # pages are sent as their routes
    assert {"/item/{iid}", "/user/{name}"} <= {e["properties"]["$pathname"] for e in got}
    everything = json.dumps(got)
    for private in ("telemetry-ann", str(iid), "count the rows", "it never ran the query", "password123", "testclient", csrf):
        assert private not in everything, private
    # one day's visitor, whatever the account
    assert len({e["distinct_id"] for e in got}) == 1


def test_an_upload_the_site_refused(sent):
    c, csrf = signed_up("telemetry-bo")
    sent()
    r = c.post("/api/draft", json={"title": "count the rows", "content": trace("key sk-ant-api03-AbCdEf1234567890XyZabc")}, headers={"X-CSRF": csrf})
    assert r.status_code == 422
    assert c.post("/api/draft", json={"title": "count the rows", "content": trace()}).status_code == 403  # no csrf
    got = sent()
    assert [(e["event"], e["properties"]["status"], e["properties"].get("why")) for e in got] == [
        ("api_refused", 422, "secrets (rules)"), ("api_refused", 403, None)]
    assert got[0]["properties"]["$pathname"] == "/api/draft" and "sk-ant" not in json.dumps(got)
    # a cli that asks every two seconds whether its login was approved isn't refused
    code = c.post("/api/device", json={"label": "laptop"}).json()["device_code"]
    assert c.post("/api/device/token", json={"device_code": code}).status_code == 428
    assert c.post("/api/device/token", json={"device_code": "nope"}).status_code == 410
    assert [(e["event"], e["properties"]["status"]) for e in sent()] == [("api_refused", 410)]


def test_an_anonymous_trace_is_tied_to_no_visitor(sent):
    c, csrf = signed_up("telemetry-cy")
    sent()
    r = c.post("/api/draft", json={"title": "count the rows", "content": trace("anonymously"), "anonymous": True}, headers={"X-CSRF": csrf})
    assert r.status_code == 200, r.text
    assert c.post(f"/item/{r.json()['id']}/publish", data={"csrf": csrf, "ack": "yes", "anonymous": "yes"}, follow_redirects=False).status_code == 303
    got = [e for e in sent() if e["event"] != "$pageview"]
    assert [e["event"] for e in got] == ["draft_saved", "published"]
    for e in got:
        # no visitor id, no browser or address details, and the hour, which is what the trace's page shows
        assert e["distinct_id"] == "anonymous" and e["properties"]["anonymous"] is True
        assert not {"$raw_user_agent", "$pathname", "$current_url", "$geoip_country_code", "signed_in"} & set(e["properties"])
        assert e["timestamp"].endswith(":00:00+00:00")


def test_a_copy_button(sent):
    c = TestClient(A.app, headers={"User-Agent": FIREFOX})
    assert c.post("/e", data={"n": "copied", "what": "prompt"}).status_code == 204
    assert c.post("/e", data={"n": "copied", "what": "tab-uv"}).status_code == 204
    assert c.post("/e", data={"n": "copied", "what": "<script>"}).status_code == 204
    assert c.post("/e", data={"n": "anything else", "what": "prompt"}).status_code == 204
    assert c.post("/e").status_code == 204
    assert [(e["event"], e["properties"]["what"]) for e in sent()] == [("copied", "prompt"), ("copied", "install (uv)"), ("copied", "other")]
    # the blocks on the page carry the ids the server knows
    page = c.get("/").text
    assert all(f'id="{i}"' in page for i in A.COPIED)
    js = open(os.path.join(os.path.dirname(A.__file__), "static", "copy.js")).read()
    assert '"counting" in document.body.dataset' in js and 'sendBeacon("/e"' in js


def test_one_address_in_a_loop_stops_being_counted(sent):
    c = TestClient(A.app, headers={"User-Agent": "curl/8.5.0"})
    for _ in range(605):
        assert c.get("/install.sh").status_code == 200  # still answered
    assert len(sent()) == 600


def test_counting_never_breaks_a_page(sent, monkeypatch, capsys):
    def broken(*a, **k):
        raise RuntimeError("PostHog client fell over")
    monkeypatch.setattr(T, "capture", broken)
    r = TestClient(A.app, headers={"User-Agent": FIREFOX}).get("/")
    assert r.status_code == 200 and "Contribute" in r.text
    assert "telemetry: RuntimeError" in capsys.readouterr().err


def test_the_visitor_id():
    a = T.visitor("s3cret", "203.0.113.7", now=1_800_000_000)
    assert a == T.visitor("s3cret", "203.0.113.7", now=1_800_000_000 + 60)           # the same day
    assert a != T.visitor("s3cret", "203.0.113.7", now=1_800_000_000 + 86400)        # the day after
    assert a != T.visitor("s3cret", "203.0.113.8", now=1_800_000_000)                # someone else
    assert a != T.visitor("another", "203.0.113.7", now=1_800_000_000)               # not a plain hash anyone could redo
    assert "203" not in a and re.fullmatch(r"v_[0-9a-f]{24}", a)


def test_a_visit_ends_after_half_an_hour(sent):
    first = T.session("v_x", 1000.0)
    assert T.session("v_x", 1000.0 + 29 * 60) == first
    assert T.session("v_x", 1000.0 + 29 * 60 + 31 * 60) != first
    # the id is a UUIDv7 whose time is when the visit started, which PostHog requires
    u = uuid.UUID(T.session("v_y", 1_800_000_000.5))
    assert u.version == 7 and u.int >> 80 == 1_800_000_000_500


def test_sending(sent, monkeypatch, capsys):
    bodies = []
    monkeypatch.setattr(T, "_post", lambda body: bodies.append(json.loads(body)) or True)
    T.capture("installer_fetched", "v_1", {"script": "sh", "empty": "", "none": None}, now=1_800_000_000)
    T.capture("published", "v_1", {"anonymous": False})
    assert T.flush() == 2 and T.flush() == 0 and len(bodies) == 1
    assert bodies[0]["api_key"] == "phc_test" and [e["event"] for e in bodies[0]["batch"]] == ["installer_fetched", "published"]
    first = bodies[0]["batch"][0]
    assert first["timestamp"] == "2027-01-15T08:00:00+00:00" and first["properties"]["script"] == "sh"
    assert "empty" not in first["properties"] and "none" not in first["properties"] and bodies[0]["batch"][1]["properties"]["anonymous"] is False
    # PostHog being down costs the counts and nothing else: no exception, and no key in the log
    monkeypatch.undo()
    monkeypatch.setattr(T, "KEY", "phc_test"); monkeypatch.setattr(T, "_start", lambda: None)
    monkeypatch.setattr(T, "HOST", "http://127.0.0.1:9")
    T.capture("published", "v_1")
    assert T.flush() == 1 and len(T._queue) == 0
    err = capsys.readouterr().err
    assert "telemetry:" in err and "phc_test" not in err
    # and the queue has a limit, so it can't grow while PostHog is away
    assert T._queue.maxlen == 10_000
