import json, os, subprocess, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Each test gets its own config and cache, and never asks the network about a repo."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COMMONTRACES_OFFLINE", "1")
    # the model tests here feed the tags a torch model gives, so they name one: the default is read as ONNX
    monkeypatch.setenv("COMMONTRACES_PII_MODEL", "openai/privacy-filter")
    ct._MEMO.clear()


def raw(text, cwd="/home/jane/oss/tool"):
    """A Claude Code session file."""
    rows = [{"type": "user", "sessionId": "s", "uuid": "1", "cwd": cwd, "message": {"role": "user", "content": text}},
            {"type": "assistant", "sessionId": "s", "uuid": "2",
             "message": {"id": "m", "model": "claude-x", "role": "assistant", "content": [{"type": "text", "text": "ok"}]}}]
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def trace(typed, tool="", agent="ok"):
    """The same session after conversion, which is what the privacy check reads."""
    msgs = [{"role": "user", "content": typed}, {"role": "assistant", "content": agent}]
    if tool:
        msgs.append({"role": "tool", "content": tool})
    return ct.to_sts("claude-code", "claude-x", msgs)


def repo(tmp_path, url, license=False, name="proj"):
    d = tmp_path / name
    (d / ".git").mkdir(parents=True)
    (d / ".git" / "config").write_text(f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {url}\n\tfetch = +refs/heads/*\n')
    if license:
        (d / "LICENSE").write_text("MIT")
    return str(d)


def why(pv):
    return " | ".join(r["why"] for r in pv["reasons"])


def test_ordinary_code_is_low():
    code = ('@app.get("/x")\ndef f(): return X@np.linalg.pinv(X)\n+@pytest.fixture\nthreading.local() self.internal = 1\n'
            'the client sends a request to our customers endpoint; icon@2x.png; see https://github.com/python/cpython/issues/1\n'
            'GLM-4 RTX-4090 SHA-256 at work on it; diagnosed the bug; proprietary license; 10.0.0.5; ec2.internal\n'
            'https://api.slack.com/methods https://example.slack.com ubuntu@ec2-1-2-3-4.compute.amazonaws.com')
    pv = ct.privacy_check(trace("fix the failing test in parser.py, then run pytest", tool=code, agent=code))
    assert pv == {"level": "low", "score": 0, "reasons": []}


def test_company_signals():
    pv = ct.privacy_check(trace("This doc is confidential. Deploy to https://api.payments.internal:8443/v1 and email "
                                "bob@acme-corp.com about it. Our customers need it."))
    assert pv["level"] == "high"
    for s in ("confidential", "api.payments.internal", "acme-corp.com", "our customers"):
        assert s in why(pv)
    tools = ct.privacy_check(trace("look at this", tool="see https://bigbank.atlassian.net/browse/PAY-12 and "
                                                         "arn:aws:iam::482910374651:role/deploy on db1.prod.acme.corp"))
    assert tools["level"] == "high" and "atlassian" in why(tools) and "arn:aws" in why(tools) and "db1.prod.acme.corp" in why(tools)
    marked = ct.privacy_check(trace("summarize the file", tool="ACME CORP. STRICTLY CONFIDENTIAL. Internal use only."))
    assert marked["level"] == "medium" and "marked confidential" in why(marked)


def test_personal_signals():
    pv = ct.privacy_check(trace("help me write to my landlord about the lease, and work out my taxes from my salary"))
    assert pv["level"] == "high" and {r["kind"] for r in pv["reasons"]} == {"personal"}
    # the same words in a file the agent read aren't the user's own life
    assert ct.privacy_check(trace("read notes.txt", tool="my landlord and my salary"))["level"] == "low"


def test_where_it_ran(tmp_path, monkeypatch):
    t = trace("fix the build")
    private_host = ct.privacy_check(t, repo(tmp_path, "git@git.acme.io:platform/billing.git", name="a"))
    assert private_host["level"] == "high" and "git.acme.io, which isn't a public git host" in why(private_host)
    # offline, a repo on github is only a question, and a license file answers it
    unlicensed = ct.privacy_check(t, repo(tmp_path, "https://github.com/acme/billing.git", name="b"))
    assert unlicensed["level"] == "medium" and "github.com/acme/billing" in why(unlicensed)
    assert ct.privacy_check(t, repo(tmp_path, "https://github.com/acme/tool", license=True, name="c"))["level"] == "low"
    # online, the repo's page says
    monkeypatch.delenv("COMMONTRACES_OFFLINE")
    asked = []
    monkeypatch.setattr(ct, "repo_public", lambda host, path, cache=None: asked.append((host, path)) or False)
    priv = ct.privacy_check(t, repo(tmp_path, "git@github.com:acme/billing.git", license=True, name="d"))
    assert priv["level"] == "high" and "github.com/acme/billing, which isn't a public repo" in why(priv)
    assert asked == [("github.com", "acme/billing")]
    monkeypatch.setattr(ct, "repo_public", lambda host, path, cache=None: True)
    assert ct.privacy_check(t, repo(tmp_path, "git@github.com:acme/open.git", name="e"))["level"] == "low"
    # a subfolder of the repo, and a worktree whose .git is a pointer
    sub = tmp_path / "a" / "src" / "deep"
    sub.mkdir(parents=True)
    assert ct.privacy_check(t, str(sub))["level"] == "high"
    wt = tmp_path / "wt"
    wt.mkdir()
    (tmp_path / "a" / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {tmp_path / 'a' / '.git' / 'worktrees' / 'wt'}\n")
    assert ct.privacy_check(t, str(wt))["level"] == "high"
    # folder names
    assert "folder name says work" in why(ct.privacy_check(t, "/home/jane/work/api"))
    assert "folder name says internal" in why(ct.privacy_check(t, "/home/jane/acme-internal"))
    assert ct.privacy_check(t, "/home/jane/homework/network-tools")["level"] == "low"


def test_remote_urls(tmp_path, monkeypatch):
    assert ct.parse_remote("git@github.com:acme/billing.git") == ("github.com", "acme/billing")
    assert ct.parse_remote("https://token@gitlab.com/group/sub/repo.git/") == ("gitlab.com", "group/sub/repo")
    assert ct.parse_remote("ssh://git@git.acme.io:2222/platform/billing") == ("git.acme.io", "platform/billing")
    # ssh config aliases, as deploy keys use
    monkeypatch.setattr(ct, "HOME", str(tmp_path))
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text("Host work other\n  HostName git.acme.io\n  User git\n")
    assert ct.parse_remote("work:platform/billing.git") == ("git.acme.io", "platform/billing")
    assert ct.parse_remote("github-deploy:acme/tool.git") == ("github.com", "acme/tool")
    assert ct.parse_remote("/srv/git/local.git") is None


def test_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(ct, "HOME", "/home/jane")
    assert ct.folder_matches("/home/jane/work/acme/api", "/home/jane/work")
    assert not ct.folder_matches("/home/jane/workshop", "/home/jane/work")
    assert ct.folder_matches("/home/jane/src/acme-api", "/home/jane/src/acme-*")
    ct.save_config({"exclude": ["/home/jane/work"]})
    assert not ct.folder_allowed("/home/jane/work/x") and ct.folder_allowed("/home/jane/oss/x") and ct.folder_allowed(None)
    ct.save_config({"include": ["/home/jane/oss"]})
    assert ct.folder_allowed("/home/jane/oss/x") and not ct.folder_allowed("/home/jane/play") and not ct.folder_allowed(None)
    f = tmp_path / "s.jsonl"
    f.write_text(raw("hello", cwd="/home/jane/oss/tool"))
    assert ct.session_folder(str(f)) == "/home/jane/oss/tool"
    if os.name != "nt":
        assert oct(os.stat(ct.config_path()).st_mode & 0o777) == "0o600"


def test_prepare_reports_privacy_before_redaction(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(raw("email carol@bigbank-corp.com about the outage on db1.prod.bigbank.internal"))
    r = ct.prepare(str(f))
    assert "carol@" not in r["text"]                        # redacted in the file
    assert "bigbank-corp.com" in json.dumps(r["privacy"])   # but the check saw it
    assert r["folder"] == "/home/jane/oss/tool" and os.path.exists(r["path"]) and r["messages"] == 2


def test_upload_rules(tmp_path, monkeypatch):
    sent, rated = [], []
    monkeypatch.setattr(ct, "upload_draft", lambda site, tok, content, title, notes="", outcome="unsure", privacy=None, anonymous=False:
                        (rated.append(privacy), sent.append(title))[0] or {"id": len(sent), "review_url": f"{site}/item/{len(sent)}"})
    up = lambda target, **kw: ct.upload_one("http://site", "tok", str(target), interactive=False, out=lambda *_: None, **kw)
    plain = tmp_path / "plain.jsonl"
    plain.write_text(raw("refactor the parser"))
    assert "--yes" in up(plain)["stopped"] and not sent            # scripts must say yes
    assert up(plain, yes=True)["uploaded"] and sent == ["refactor the parser"]
    work_dir = repo(tmp_path, "git@git.acme.io:platform/billing.git")
    work = tmp_path / "work.jsonl"
    work.write_text(raw("refactor the billing parser", cwd=work_dir))
    r = up(work, yes=True)
    assert "privacy check says high" in r["stopped"] and len(sent) == 1
    # editing the cleaned file doesn't make a private repo public
    r2 = up(r["path"], yes=True)
    assert "privacy check says high" in r2["stopped"] and r2["folder"] == work_dir and len(sent) == 1
    assert up(r["path"], yes=True, force=True, title="Refactor a parser")["uploaded"] and sent[-1] == "Refactor a parser"
    assert rated == ["low", "high"]                               # the draft's page gets the rating, one word
    # an excluded folder stops it too
    ct.save_config({"exclude": ["/home/jane/oss"]})
    assert "excluded" in up(plain, yes=True)["stopped"]
    ct.save_config({})
    monkeypatch.setattr(ct, "MAX_UPLOAD", 100)
    assert "MB" in up(plain, yes=True)["stopped"]


def test_numbers_mean_the_last_list(tmp_path, monkeypatch):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_text(raw("first task"))
    b.write_text(raw("second task"))
    order = [("claude-code", str(a), 300, 2.0), ("claude-code", str(b), 300, 1.0)]
    monkeypatch.setattr(ct, "discover", lambda sub=False, with_time=False: order if with_time else [x[:3] for x in order])
    rows = ct.sessions()
    assert [r["n"] for r in rows] == [1, 2] and rows[0]["first"] == "first task" and rows[0]["privacy"]["level"] == "low"
    order.reverse()  # another agent touched b, so it's now the newest
    assert ct.resolve("1") == str(a)
    assert ct.sessions()[0]["path"] == str(b) and ct.resolve("1") == str(b)


def test_mcp_and_json(tmp_path):
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path), COMMONTRACES_SITE="http://127.0.0.1:9")
    f = tmp_path / "s.jsonl"
    f.write_text(raw("refactor the parser"))
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "prepare_session", "arguments": {"session": str(f)}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "upload_draft", "arguments": {"path": "x.cleaned.jsonl", "title": "t"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}]
    cli = [sys.executable, os.path.join(HERE, "commontraces.py")]
    p = subprocess.run(cli + ["mcp"], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, env=env, timeout=60)
    out = [json.loads(l) for l in p.stdout.splitlines()]
    assert [o["id"] for o in out] == [1, 2, 3, 4, 5]
    assert out[0]["result"]["serverInfo"]["name"] == "commontraces"
    assert {t["name"] for t in out[1]["result"]["tools"]} >= {"list_sessions", "prepare_session", "upload_draft", "publish_draft", "folders", "login"}
    prepared = json.loads(out[2]["result"]["content"][0]["text"])
    assert prepared["privacy"]["level"] == "low" and prepared["path"].endswith(".cleaned.jsonl")
    assert "Not logged in" in out[3]["result"]["content"][0]["text"]
    assert out[4]["error"]["code"] == -32602
    j = subprocess.run(cli + ["check", str(f), "--json"], capture_output=True, text=True, env=env)
    assert json.loads(j.stdout)["privacy"]["level"] == "low"
    w = subprocess.run(cli + ["whoami", "--json"], capture_output=True, text=True, env=env)
    assert json.loads(w.stdout) == {"logged_in": False, "site": "http://127.0.0.1:9"}
    u = subprocess.run(cli + ["upload", str(f), "--json"], capture_output=True, text=True, env=env)
    assert u.returncode == 1 and "not logged in" in json.loads(u.stdout)["error"]


def test_login_can_finish_in_a_later_command(monkeypatch, capsys):
    """`login --json` returns the link at once; whichever command runs after the user
    approves it picks the token up. That's what lets an agent log a machine in."""
    site, state = "https://example.test", {"status": 428}

    def fake_call(s, method, path, body=None, token=None, timeout=60):
        if path == "/api/device":
            return {"device_code": "dc", "user_code": "ABCD-EFGH", "verification_path_complete": "/device?code=ABCD-EFGH",
                    "expires_in": 900, "interval": 0}
        if path == "/api/device/token":
            if state["status"] != 200:
                raise ct.SiteError(state["status"], "not yet")
            return {"token": "ct_test", "name": "jane"}
        if path == "/api/me":
            return {"name": "jane", "drafts": [], "traces": 0}
        raise AssertionError(path)
    monkeypatch.setattr(ct, "call", fake_call)
    assert ct.main(["--site", site, "login", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["url"] == site + "/device?code=ABCD-EFGH" and out["code"] == "ABCD-EFGH"
    assert ct.token_of(site) is None and ct.load_config()["pending"]["user_code"] == "ABCD-EFGH"  # still waiting
    assert ct.token_of("https://other.test") is None  # a login for one site isn't tried on another
    state["status"] = 200
    assert ct.main(["--site", site, "whoami", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["logged_in"] is True
    cfg = ct.load_config()
    assert cfg["token"] == "ct_test" and cfg["name"] == "jane" and "pending" not in cfg
    # a code the user turned down is forgotten
    ct.main(["--site", site, "logout"])
    capsys.readouterr()
    ct.main(["--site", site, "login", "--json"])
    state["status"] = 403
    assert ct.token_of(site) is None and "pending" not in ct.load_config()


def test_line_separators_inside_strings():
    # JSON allows U+2028 inside a string, and str.splitlines would cut the line there.
    text = raw("split on \u2028 and \u2029 and \x85 please")
    harness, _model, msgs = ct.detect_and_convert(text)
    assert harness == "claude-code" and "\u2028" in msgs[0]["content"]
    sts = ct.to_sts(harness, "m", msgs)
    assert len(ct._lines(sts)) == 3 and ct.scan_secrets(sts) == []
    assert ct.Redactor().apply_structured(sts).count("\n") == 3


def test_half_written_last_line():
    cut = raw("the agent is still running") + '{"type": "assistant", "mess'
    assert ct._lines(cut) is None                      # the secret scan never skips a line
    assert len(ct.detect_and_convert(cut)[2]) == 2     # reading a session does


def test_folder_patterns(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    here = ct.short_dir(str(tmp_path))
    assert ct.folder_arg("work") == here + "/work"
    assert ct.folder_arg("src/acme-*") == here + "/src/acme-*"      # a relative pattern is under this folder
    assert ct.folder_arg("*/secret-*") == "*/secret-*"               # a leading * matches anywhere
    assert ct.folder_matches(str(tmp_path / "src" / "acme-api" / "x"), ct.folder_arg("src/acme-*"))
    assert not ct.folder_matches(str(tmp_path / "src" / "other"), ct.folder_arg("src/acme-*"))
    monkeypatch.setattr(ct, "HOME", "/home/jane")
    assert ct.short_dir("/home/jane/x") == "~/x" and ct.short_dir("/home/janet/x") == "/home/janet/x"


def test_repos_a_session_touched(tmp_path, monkeypatch):
    # It ran in ~, but its commands and output are full of paths into a company repo.
    import re
    home = str(tmp_path)
    monkeypatch.setattr(ct, "HOME", home)
    monkeypatch.setattr(ct, "_HOME_PATH", re.compile(re.escape(home) + r"[/\\]+[^\s\"'`<>|*?()\[\]{},;:=]+"))
    company = repo(tmp_path, "git@git.acme-corp.io:pay/billing.git", name="billing")
    public = repo(tmp_path, "https://github.com/jane/tool.git", license=True, name="tool")
    said = f"cat {company}/src/export.py and compare it with {public}/README.md and {home}/.cache/x and {home}/notes.txt"
    assert [r["root"] for r in ct.touched_repos(said)] == [company, public]
    pv = ct.privacy_check(trace("tidy up", tool=said), folder=home, local=True)
    assert pv["level"] == "high" and "touches files in ~/billing (a repo on git.acme-corp.io)" in why(pv)
    assert ct.privacy_check(trace("tidy up", tool=said))["level"] == "low"       # the site never looks at its own disk
    assert ct.privacy_check(trace("tidy up", tool=said), folder=company, local=True)["reasons"][0]["why"].startswith("it ran in")
    assert len(ct.privacy_check(trace("tidy up", tool=said), folder=company, local=True)["reasons"]) == 1
    # A cleaned file has the home path redacted, so prep records the repos and upload rates them again.
    p = tmp_path / "s.jsonl"
    p.write_text(raw(said, cwd=home))
    r = ct.prepare(str(p))
    assert r["privacy"]["level"] == "high"
    assert ct.prepare(r["path"])["privacy"]["level"] == "high"


def test_login_started_elsewhere_names_the_site(tmp_path, monkeypatch):
    monkeypatch.delenv("COMMONTRACES_SITE", raising=False)
    assert ct.site_of() == ct.DEFAULT_SITE
    ct.save_config({"pending": {"site": "http://localhost:8000", "device_code": "x", "expires": 0}})
    assert ct.site_of() == "http://localhost:8000" and ct.site_of("http://other") == "http://other"


def test_times_for_since_and_until():
    import datetime as dt, time
    now = time.time()
    assert abs(ct.parse_when("7d") - (now - 7 * 86400)) < 5 and abs(ct.parse_when("12h") - (now - 12 * 3600)) < 5
    assert abs(ct.parse_when("2w") - (now - 14 * 86400)) < 5 and abs(ct.parse_when("1mo") - (now - 30 * 86400)) < 5
    day = dt.datetime(2026, 12, 1)
    assert ct.parse_when("2026-12-01") == day.timestamp()
    assert ct.parse_when("2026-12-01", end=True) == (day + dt.timedelta(days=1)).timestamp()   # through that day
    assert ct.parse_when("2026-12-01 14:30") == day.replace(hour=14, minute=30).timestamp()
    midnight = dt.datetime.combine(dt.date.today(), dt.time()).timestamp()
    assert ct.parse_when("today") == midnight and ct.parse_when("yesterday", end=True) == midnight
    for bad in ("soon", "2026-13-40", ""):
        with pytest.raises(SystemExit, match="Can't read"):
            ct.parse_when(bad)


def some_sessions(tmp_path, monkeypatch):
    """Five sessions: two projects, two agents, a day apart, and one in a private repo."""
    import time
    now = time.time()
    work = repo(tmp_path, "git@git.acme.io:platform/billing.git", name="billing")
    spec = [("a", "claude-code", "/home/jane/oss/tool", 0.5, "fix the parser"),
            ("b", "codex", "/home/jane/oss/tool", 1.5, "add retries"),
            ("c", "claude-code", "/home/jane/oss/tool/docs", 2.5, "write the docs"),
            ("d", "claude-code", "/home/jane/oss/other", 3.5, "bump the version"),
            ("e", "claude-code", work, 4.5, "refactor billing")]
    order = []
    for name, harness, cwd, days, text in spec:
        f = tmp_path / f"{name}.jsonl"
        f.write_text(raw(text, cwd=cwd))
        order.append((harness, str(f), 300, now - days * 86400))
    monkeypatch.setattr(ct, "discover", lambda sub=False, with_time=False: order if with_time else [x[:3] for x in order])
    return order, now


def test_narrowing_the_list(tmp_path, monkeypatch):
    _, now = some_sessions(tmp_path, monkeypatch)
    first = lambda **kw: [r["first"] for r in ct.sessions(limit=None, **kw)]
    assert first(folders=["/home/jane/oss/tool"]) == ["fix the parser", "add retries", "write the docs"]   # and below
    assert first(folders=["/home/jane/oss/*"]) == ["fix the parser", "add retries", "write the docs", "bump the version"]
    assert first(since=now - 2 * 86400) == ["fix the parser", "add retries"]
    assert first(until=now - 2 * 86400) == ["write the docs", "bump the version", "refactor billing"]
    assert first(since=now - 3 * 86400, until=now - 86400) == ["add retries", "write the docs"]
    assert first(agents=["codex"]) == ["add retries"] and len(first(agents=["claude"])) == 4
    assert first(levels=["high"]) == ["refactor billing"] and "refactor billing" not in first(levels=["low"])
    assert first(folders=["/home/jane/oss/tool"], agents=["claude"], since=now - 86400) == ["fix the parser"]
    # the numbers are still the ones from the whole list, so `upload 2` means the same session
    assert [r["n"] for r in ct.sessions(limit=None, agents=["codex"])] == [2]
    # an excluded folder stays out, whatever is asked for
    ct.save_config({"exclude": ["/home/jane/oss/other"]})
    assert first(folders=["/home/jane/oss"]) == ["fix the parser", "add retries", "write the docs"]
    # from the command line
    ask = lambda **kw: type("A", (), dict(dict(folder=None, since=None, until=None, agent=None, privacy=None), **kw))()
    assert ct.filters_of(ask(folder=["."], privacy=["low"])) == {"folders": ["."], "levels": ["low"]}
    with pytest.raises(SystemExit, match="no agent called nope"):
        ct.filters_of(ask(agent=["nope"]))
    with pytest.raises(SystemExit, match="later than"):
        ct.filters_of(ask(since="1d", until="3d"))


def test_sessions_counted_by_folder(tmp_path, monkeypatch, capsys):
    """Where someone's sessions are, in a few lines: what an agent shows before it asks which ones to share."""
    some_sessions(tmp_path, monkeypatch)
    s = ct.by_folder(ct.sessions(limit=None))
    assert (s["sessions"], s["low"], s["high"], s["more_folders"]) == (5, 4, 1, 0)
    assert s["low"] + s["medium"] + s["high"] + s["too_big"] == 5
    # the folder with the most sessions first, then the one used most recently
    assert [(os.path.basename(g["folder"]), g["sessions"]) for g in s["folders"]] == [("tool", 2), ("docs", 1), ("other", 1), ("billing", 1)]
    tool, billing = s["folders"][0], s["folders"][3]
    assert tool["latest"] == "fix the parser" and tool["low"] == 2 and billing["high"] == 1 and billing["low"] == 0
    assert tool["last_active"] > s["folders"][1]["last_active"]
    # past the first few folders, the rest are counted, not listed
    few = ct.by_folder(ct.sessions(limit=None), 1)
    assert [g["sessions"] for g in few["folders"]] == [2] and (few["more_folders"], few["more_sessions"], few["sessions"]) == (3, 3, 5)
    # from the command line: a table, or the same numbers as JSON
    assert ct.main(["list", "--by-folder", "-n", "2"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("5 sessions in 4 folders. The privacy check rated 4 low, 0 medium and 1 high.")
    assert "/home/jane/oss/tool " in out and "fix the parser" in out and "billing" not in out
    assert "2 more folders hold 2 sessions. `-n 4` shows every folder." in out
    assert ct.main(["list", "--by-folder", "--folder", "/home/jane/oss", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["sessions"] == 4 and [g["sessions"] for g in got["folders"]] == [2, 1, 1] and got["high"] == 0
    assert ct.main(["list", "--by-folder", "--since", "1h"]) == 0 and capsys.readouterr().out == "No sessions match.\n"
    # and for an agent that uses the MCP tools
    got = json.loads(ct.mcp_call("list_sessions", {"by_folder": True, "limit": 1}))
    assert got["sessions"] == 5 and len(got["folders"]) == 1 and got["more_folders"] == 3
    tool_def = next(t for t in ct.MCP_TOOLS if t["name"] == "list_sessions")
    assert "by_folder" in tool_def["inputSchema"]["properties"]


def test_ranges():
    assert ct.expand_targets(["3-5", "9", "a.jsonl"]) == ["3", "4", "5", "9", "a.jsonl"]
    with pytest.raises(SystemExit, match="smaller number first"):
        ct.expand_targets(["8-3"])


def test_a_batch_leaves_out_high_and_stops_at_the_limit(tmp_path, monkeypatch):
    order, _ = some_sessions(tmp_path, monkeypatch)
    sent, said = [], []

    def fake(site, tok, content, title, notes="", outcome="unsure", privacy=None, anonymous=False):
        if title == "write the docs":
            raise ct.SiteError(409, "you've already uploaded this one: http://site/item/7")
        if title == "bump the version":
            raise ct.SiteError(429, "slow down a little: 60 uploads an hour")
        sent.append((title, anonymous))
        return {"id": len(sent), "review_url": f"{site}/item/{len(sent)}"}
    monkeypatch.setattr(ct, "upload_draft", fake)
    rows = ct.sessions(limit=None)
    res = ct.upload_batch("http://site", "tok", rows, interactive=False, yes=True, anonymous=True, say=said.append)
    assert sent == [("fix the parser", True), ("add retries", True)]
    assert [r["uploaded"] for r in res] == [True, True, False, False, False]
    assert res[2]["status"] == 409 and res[3]["status"] == 429
    assert "privacy check says high" in res[4]["stopped"]            # never tried, limit or not
    assert any("draft 1" in x for x in said) and any("stopped taking uploads" in x for x in said)
    assert any("commontraces publish 1 2" in x for x in said)
    # a script has to say yes, as for one session
    sent.clear()
    res = ct.upload_batch("http://site", "tok", ct.sessions(limit=2), interactive=False, say=lambda *_: None)
    assert not sent and all("--yes" in r["stopped"] for r in res)
    # sessions you name go the same way, and force lets a high one through
    monkeypatch.setattr(ct, "upload_draft", lambda *a, **k: (sent.append(a[3]), {"id": 9, "review_url": "u"})[1])
    rows = ct.rows_for(["1", "5", order[1][1]])
    assert [r["n"] for r in rows] == [1, 5, None] and rows[2]["harness"] == "codex"
    ct.upload_batch("http://site", "tok", rows, interactive=False, yes=True, force=True, say=lambda *_: None)
    assert sent == ["fix the parser", "refactor billing", "add retries"]


def test_what_was_replaced_is_shown_to_you_only(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(raw("email jane.roe@acme.io and jane.roe@acme.io, key sk-ant-api03-AbCdEf1234567890XyZabcDEF4567"))
    assert ct.session_info(str(f))["first"].startswith("email [EMAIL_1] and [EMAIL_1], key [")   # lists show it cleaned
    red = ct.redacted_of(str(f))
    by = {x["placeholder"].rsplit("_", 1)[0].strip("["): x for x in red}
    assert by["EMAIL"]["value"] == "jane.roe@acme.io" and by["EMAIL"]["times"] == 2
    lines = "\n".join(ct.replaced_lines(red))
    assert "jane.roe@acme.io  (2 times)" in lines
    assert "sk-ant…4567" in lines and "AbCdEf1234567890" not in lines       # a key is cut short
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path), COMMONTRACES_SITE="http://127.0.0.1:9")
    cli = [sys.executable, os.path.join(HERE, "commontraces.py")]
    human = subprocess.run(cli + ["check", str(f)], capture_output=True, text=True, env=env).stdout
    assert "jane.roe@acme.io" in human and "replaced with placeholders" in human
    for cmd in (["check", str(f), "--json"], ["prep", str(f), "--json"]):                # an agent gets counts, not values
        out = subprocess.run(cli + cmd, capture_output=True, text=True, env=env).stdout
        assert "jane.roe" not in out and "AbCdEf" not in out and json.loads(out)["replaced"]["email"] == 2


def test_the_thank_you_says_how_much(tmp_path, monkeypatch):
    assert ct.how_big(950) == "950" and ct.how_big(318) == "320" and ct.how_big(42) == "42" and ct.how_big(45_300) == "45k" and ct.how_big(1_240_000) == "1.2M"
    done = [{"uploaded": True, "turns": 300, "tokens": 1_200_000}, {"uploaded": True, "turns": 12, "tokens": 40_000},
            {"uploaded": False, "stopped": "no"}]
    assert ct.thanks(done) == "Thank you for sharing 2 traces spanning 312 turns and about 1.2M tokens!"
    assert ct.thanks(done[1:2]) == "Thank you for sharing a trace spanning 12 turns and about 40k tokens!"
    assert ct.thanks(done[2:]) == ""


def test_a_file_dressed_up_as_a_session_is_not_uploaded(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("COMMONTRACES_OFFLINE", "1")
    rows = [{"type": "user", "sessionId": "s", "uuid": "1", "cwd": str(tmp_path), "message": {"role": "user", "content": "hold this " + "ab" * 150_000}},
            {"type": "assistant", "sessionId": "s", "uuid": "2", "message": {"id": "m", "model": "x", "role": "assistant",
                                                                             "content": [{"type": "text", "text": "ok"}]}}]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows))
    monkeypatch.setattr(ct, "upload_draft", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    r = ct.upload_one("http://x", "tok", str(f), yes=True, interactive=False, out=lambda *_: None)
    assert not r["uploaded"] and "doesn't read like an agent session" in r["stopped"]
    ok = tmp_path / "ok.jsonl"
    rows[0]["message"]["content"] = "fix the parser"
    ok.write_text("\n".join(json.dumps(r) for r in rows))
    p = ct.prepare(str(ok))
    assert p["not_a_session"] is None and p["turns"] == 1 and p["tokens"] == p["bytes"] // 4


def test_model_tags_are_joined_into_whole_entities(monkeypatch):
    # openai/privacy-filter tags tokens B-, I-, E-, S-. Grouping that only knows B- and I-
    # cut "Maren Halvorsen" before its last token, and then nothing was replaced.
    text = "Thanks, Maren Halvorsen will ask Wen. Not O'Brien, call 555."
    tok = lambda word, tag, i, score=1.0: {"entity": tag, "index": i, "score": score,
                                           "start": text.index(word), "end": text.index(word) + len(word)}
    tokens = [tok(" Mar", "B-private_person", 3), tok("en Hal", "I-private_person", 4, 0.9), tok("vors", "I-private_person", 5),
              tok("en will", "E-private_person", 6), tok(" Wen", "S-private_person", 9, 0.6),
              tok("555", "B-private_phone", 20, 0.99)]
    tokens[3]["end"] = text.index("en will") + 2
    spans = ct._join_tags(tokens)
    assert [(text[s["start"]:s["end"]], s["label"]) for s in spans] == [
        (" Maren Halvorsen", "private_person"), (" Wen", "private_person"), ("555", "private_phone")]
    assert abs(spans[0]["score"] - 0.975) < 1e-9
    monkeypatch.setattr(ct, "_CLF", lambda part: tokens)
    assert [(text[s["start"]:s["end"]], round(s["score"], 2)) for s in ct.model_spans(text)] == [
        ("Maren Halvorsen", 0.97), ("Wen", 0.6), ("555", 0.99)]                     # trimmed, with scores
    assert ct.model_values(text) == [("Maren Halvorsen", "PERSON"), ("555", "PHONE")]   # 0.6 is under the cut-off
    out = ct.Redactor().apply_values(text, ct.model_values(text), "privacy-filter")
    assert out == "Thanks, [PERSON_1] will ask Wen. Not O'Brien, call [PHONE_1]."
    assert ct.Redactor.unsafe_value("ok") and ct.Redactor.unsafe_value("[EMAIL_1]") and not ct.Redactor.unsafe_value("Wen")
    assert ct.Redactor.unsafe_value("/home/[USER_") and ct.Redactor.unsafe_value("USER_1]/proj") and not ct.Redactor.unsafe_value("a[0] USER_ID]")


def test_a_flagged_name_at_the_start_of_a_line_is_replaced():
    # In the file a new line is the two characters \\n, and the n counted as part of a word.
    sts = ct.to_sts("claude-code", None, [{"role": "user", "content": "Reviewers:\nMaren Halvorsen\n\tMaren Halvorsen, and Annotate for Ann."}])
    out = ct.Redactor().apply_values(sts, [("Maren Halvorsen", "PERSON"), ("Ann", "PERSON")], "privacy-filter")
    assert json.loads(out.splitlines()[1])["message"]["content"] == "Reviewers:\n[PERSON_1]\n\t[PERSON_1], and Annotate for [PERSON_2]."


def test_the_model_step_leaves_packed_data_alone(monkeypatch):
    import base64
    blob = base64.b64encode(bytes(range(256)) * 8).decode()        # 2,732 characters with no break
    blob = blob[:600] + "/Wen+" + blob[600:]                        # a short name, by chance
    text = json.dumps({"type": "message", "message": {"role": "user", "content": "Ask Wen.", "attachments": [{"type": "image/png", "data": blob}]}})
    seen = []
    monkeypatch.setattr(ct, "_CLF", lambda part: seen.append(part) or [])
    assert ct.model_spans(text) == [] and seen and not any(blob[:64] in s for s in seen)   # the model never reads it
    assert len(seen[0]) == len(text)
    out = ct.Redactor().apply_values(text, [("Wen", "PERSON")], "privacy-filter")
    row = json.loads(out)["message"]
    assert row["content"] == "Ask [PERSON_1]." and row["attachments"][0]["data"] == blob


def _trace(model="Maren Halvorsen"):
    args = json.dumps({"file_path": "notes.md", "content": 'Owner:\nMaren Halvorsen\n"q"'}, separators=(",", ":"))
    msgs = [{"role": "user", "content": 'Ask "Maren Halvorsen" first.\nMaren Halvorsen signs off. A user error. Marenda stays.'},
            {"role": "assistant", "content": "ok", "model": model,
             "toolCalls": [{"id": "call_Maren Halvorsen", "type": "function", "function": {"name": "Write", "arguments": args}}]},
            {"role": "tool", "toolCallId": "call_Maren Halvorsen", "content": json.dumps({"stdout": "by Maren Halvorsen\n", "code": 0})},
            {"role": "user", "content": "ship it to 412 Larkin St, unit 4"}, {"role": "assistant", "content": "ok, done"}]
    return ct.Redactor().apply_structured(ct.to_sts("claude-code", "m", msgs))


def test_the_model_step_reads_and_replaces_text_not_structure():
    sts = _trace()
    rows, fields = ct._text_fields(sts)
    assert [".".join(map(str, p)) for _r, p, _s in fields] == [
        "message.content", "message.content", "message.toolCalls.0.function.arguments.file_path",
        "message.toolCalls.0.function.arguments.content", "message.content.stdout", "message.content", "message.content"]
    assert fields[3][2] == 'Owner:\nMaren Halvorsen\n"q"'                       # JSON inside a string is read decoded
    assert ct._put_back(rows, [s for _r, _p, s in fields]) == sts               # and written back as it was
    red = ct.Redactor()
    out = red.apply_values(sts, [("Maren Halvorsen", "PERSON"), ("user", "PERSON"), ('"q"', "SECRET"), ("Write", "PERSON")], "privacy-filter")
    rows = [json.loads(line) for line in out.splitlines()]
    assert rows[1]["message"] == {"role": "user", "content": 'Ask "[PERSON_1]" first.\n[PERSON_1] signs off. A [PERSON_2] error. Marenda stays.'}
    call = rows[2]["message"]["toolCalls"][0]
    assert rows[2]["message"]["model"] == "Maren Halvorsen" and call["id"] == rows[3]["message"]["toolCallId"] == "call_Maren Halvorsen"
    assert call["function"]["name"] == "Write"
    assert call["function"]["arguments"] == '{"file_path":"notes.md","content":"Owner:\\n[PERSON_1]\\n[SECRET_1]"}'   # still compact, still JSON
    assert json.loads(rows[3]["message"]["content"]) == {"stdout": "by [PERSON_1]\n", "code": 0}
    assert {r["value"]: r["times"] for r in red.replaced()}["Maren Halvorsen"] == 4
    assert ct.Redactor().apply_values(sts, [("Nobody Here", "PERSON"), ("ok", "PERSON")], "privacy-filter") == sts
    assert ct.Redactor().apply_values("Ask Maren Halvorsen.\nMaren Halvorsen", [(" Maren Halvorsen", "PERSON")], "x") == "Ask [PERSON_1].\n[PERSON_1]"


def test_model_fields_reads_one_field_at_a_time(monkeypatch):
    sts = _trace(model="m-1")
    docs = []

    def clf(doc):  # tags the name and the address wherever it is shown them
        docs.append(doc)
        out = []
        for word, label, score in (("Maren Halvorsen", "private_person", 0.99), ("412 Larkin St, unit 4", "private_address", 0.9)):
            at = -1
            while (at := doc.find(word, at + 1)) >= 0:
                out.append({"entity": "S-" + label, "index": at, "score": score, "start": at, "end": at + len(word)})
        return sorted(out, key=lambda t: t["start"])
    monkeypatch.setattr(ct, "_CLF", clf)
    seen = []
    fields, tags = ct.model_fields(sts, progress=lambda done, total: seen.append((done, total)))
    assert docs == [s for _r, _p, s in fields if len(s) >= 3]                    # each field alone, and "ok" isn't worth a call
    assert docs[2] == 'Owner:\nMaren Halvorsen\n"q"' and not any('"role"' in d or "call_Maren" in d for d in docs)
    got = [(".".join(map(str, fields[t["field"]][1])), t["text"], fields[t["field"]][2][t["start"]:t["end"]]) for t in tags]
    assert got == [("message.content", "Maren Halvorsen", "Maren Halvorsen"), ("message.content", "Maren Halvorsen", "Maren Halvorsen"),
                   ("message.toolCalls.0.function.arguments.content", "Maren Halvorsen", "Maren Halvorsen"),
                   ("message.content.stdout", "Maren Halvorsen", "Maren Halvorsen"),
                   ("message.content", "412 Larkin St, unit 4", "412 Larkin St, unit 4")]
    assert seen[-1][0] == seen[-1][1] == sum(len(s) for _r, _p, s in fields) and seen == sorted(seen)
    assert ct.model_values(sts) == [("Maren Halvorsen", "PERSON"), ("412 Larkin St, unit 4", "ADDRESS")]
    out = ct.Redactor().apply_values(sts, ct.model_values(sts), "privacy-filter")
    assert "Larkin" not in out and '"id": "call_Maren Halvorsen"' in out and out.count("[PERSON_1]") == 4   # the id is not text
    assert ct.model_values(_trace()) == [("412 Larkin St, unit 4", "ADDRESS")]     # what the trace calls its model is left in


def test_a_persons_own_redact_reaches_tool_names_and_ids(tmp_path):
    sts = _trace()
    red = ct.Redactor()
    out = red.apply_values(sts, [("call_Maren Halvorsen", "PRIVATE"), ("Write", "PRIVATE"), ("user", "PRIVATE"), ("m", "PRIVATE")], "review", everywhere=True)
    rows = [json.loads(line) for line in out.splitlines()]
    call = rows[2]["message"]["toolCalls"][0]
    assert call["id"] == rows[3]["message"]["toolCallId"] == "[PRIVATE_1]" and call["function"]["name"] == "[PRIVATE_2]"
    assert rows[1]["message"]["role"] == "user" and "A [PRIVATE_3] error" in rows[1]["message"]["content"]   # a role stays a role
    assert rows[0]["type"] == "session" and rows[0]["model"] == "m"                                         # too short to take out
    # an edited file that isn't written the way the cli writes it is left as it is when nothing matches
    loose = sts.replace('{"type": "session"', '{ "type":"session"', 1)
    assert ct.Redactor().apply_values(loose, [("nobody here", "PRIVATE")], "review", everywhere=True) == loose


def test_the_model_reads_a_seam_whole(monkeypatch):
    text = "x" * 95 + " Maren Halvorsen " + "y" * 200            # the name straddles the first 100 characters
    seen = []

    def clf(part):
        seen.append(part)
        at = part.find("Maren Halvorsen")
        cut = part.find("Maren") if at < 0 else -1               # a chunk that ends mid-name would tag the half it sees
        return ([{"entity": "S-private_person", "index": 1, "score": 0.99, "start": at, "end": at + 15}] if at >= 0 else
                [{"entity": "S-private_person", "index": 1, "score": 0.99, "start": cut, "end": len(part)}] if cut >= 0 else [])
    monkeypatch.setattr(ct, "_CLF", clf)
    spans = ct.model_spans(text, chunk=100, margin=20)
    assert [text[s["start"]:s["end"]] for s in spans] == ["Maren Halvorsen"]     # once, and whole
    assert len(seen) == 4 and len(seen[0]) == 120 and len(seen[1]) == 140


def test_a_tag_loses_the_punctuation_round_it_and_agents_are_not_people(monkeypatch):
    tight = lambda s: s[slice(*ct._tighten(s, 0, len(s)))]
    assert [tight(s) for s in (' https://x.dev/) ', 'https://x.dev/post/".', "https://x.dev/a .", "(415) 555-0182", "Chris I.",
                               "https://en.wikipedia.org/wiki/Foo_(bar)", "'Maren Halvorsen", "St. Louis, Mo.,", "?!")] == [
        "https://x.dev/", "https://x.dev/post/", "https://x.dev/a", "(415) 555-0182", "Chris I",
        "https://en.wikipedia.org/wiki/Foo_(bar)", "Maren Halvorsen", "St. Louis, Mo", ""]
    text = "Claude asked Maren Halvorsen, then Claude Shannon. See (https://x.dev/) on 2026-01-05."
    tags = [("Claude", "private_person", 0.99), ("Maren Halvorsen,", "private_person", 0.99), ("Claude Shannon.", "private_person", 0.9),
            ("https://x.dev/)", "private_url", 0.95), ("2026-01-05", "private_date", 0.99)]
    monkeypatch.setattr(ct, "_CLF", lambda part: [{"entity": "S-" + label, "index": i, "score": score, "start": part.index(w), "end": part.index(w) + len(w)}
                                                   for i, (w, label, score) in enumerate(tags)])
    assert ct.model_values(text) == [("Maren Halvorsen", "PERSON"), ("Claude Shannon", "PERSON"), ("https://x.dev/", "URL")]
    assert ct.model_kept("Claude", "PERSON") and ct.model_kept("2026-01-05", "DATE") and ct.model_kept("x", "PERSON")
    assert ct.model_kept("Bash", "PERSON", {"Bash"}) and not ct.model_kept("Bashir", "PERSON", {"Bash"})
    assert not ct.model_kept("Claude Shannon", "PERSON") and not ct.model_kept("claude", "URL")
    assert not ct.model_kept("Devin", "PERSON")   # an agent, and a first name: a missed name costs more
    out = ct.Redactor().apply_values(text, ct.model_values(text), "privacy-filter")
    assert out == "Claude asked [PERSON_1], then [PERSON_2]. See ([URL_1]) on 2026-01-05."
