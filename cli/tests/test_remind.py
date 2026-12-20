"""The reminder: `commontraces remind`, and `remind on`, `remind off`, `remind status`.

Everything runs in a throwaway home with made-up sessions. Nothing here reads or
changes the real ~/.claude, ~/.codex or ~/.gemini."""
import json, os, stat, subprocess, sys, time, urllib.request
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = 86400
T0 = time.time()
LATER = []  # what a hook left to be done after it answered


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A home of its own for each test. The network is closed, and nothing is left running."""
    h = tmp_path / "home"
    h.mkdir()
    for k, v in (("HOME", h), ("USERPROFILE", h), ("XDG_CONFIG_HOME", h / ".config"), ("XDG_CACHE_HOME", h / ".cache")):
        monkeypatch.setenv(k, str(v))
    monkeypatch.setenv("COMMONTRACES_OFFLINE", "1")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(ct, "HOME", str(h))
    monkeypatch.setattr(ct, "SOURCES", {"claude-code": [str(h / ".claude" / "projects" / "**" / "*.jsonl")]})
    monkeypatch.setattr(ct, "SQLITE_SOURCES", {k: [] for k in ct.SQLITE_SOURCES})
    ct._MEMO.clear()

    def no_network(*a, **k):
        raise AssertionError("the reminder asked the network")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", no_network)
    monkeypatch.setattr(urllib.request, "urlopen", no_network)

    def no_model(*a, **k):
        raise AssertionError("the reminder loaded the privacy model")
    monkeypatch.setattr(ct, "model_spans", no_model)
    monkeypatch.setattr(ct, "model_values", no_model)
    del LATER[:]
    monkeypatch.setattr(ct, "_later", lambda fn: LATER.append(fn) or True)  # tests rate in the open, not in a fork
    return h


def session(home, name, turns=4, cwd="/home/jane/oss/tool", age=2 * 3600, at=None, pad=0, tools=1):
    """A made-up Claude Code session of `turns` requests with `tools` tool calls each, last
    changed `age` seconds before T0."""
    rows, n = [], 0

    def row(kind, message):
        rows.append({"type": kind, "sessionId": name, "uuid": str(len(rows) + 1), "cwd": cwd, "message": message})
    for i in range(turns):
        row("user", {"role": "user", "content": f"please fix test number {i} in the parser ({name})"})
        for _ in range(tools):
            n += 1
            row("assistant", {"id": f"m{n}", "model": "claude-x", "role": "assistant",
                              "content": [{"type": "text", "text": "Looking at it."},
                                          {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": "pytest -q"}}]})
            row("user", {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{n}",
                                                      "content": "1 passed" + " ok" * pad}]})
        n += 1
        row("assistant", {"id": f"m{n}", "model": "claude-x", "role": "assistant",
                          "content": [{"type": "text", "text": "Fixed, the test passes now."}]})
    d = home / ".claude" / "projects" / "-home-jane-oss-tool"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    t = (T0 if at is None else at) - age
    os.utime(p, (t, t))
    return str(p)


def state(home):
    return json.loads((home / ".cache" / "commontraces" / "remind.json").read_text())


def line(now=T0):
    return ct.remind_line(now)[0]


def cli(capsys, *args):
    capsys.readouterr()
    code = ct.main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


# --- when a line shows ---------------------------------------------------------

def test_nothing_to_say(home):
    assert ct.remind_line(T0) == ("", [])
    session(home, "two-requests", turns=2)                     # too short to matter
    session(home, "one-long-request", turns=1, tools=12)       # however many tool calls it took
    session(home, "still-going", age=45 * 60)                  # changed within the hour
    session(home, "long-ago", age=20 * DAY)                    # not news
    session(home, "at-work", cwd="/home/jane/acme-internal/api")  # the privacy check doesn't rate it low
    assert line() == ""
    assert not LATER  # all rated on the spot, nothing left for later


def test_counts_what_is_worth_sharing(home):
    session(home, "a")
    assert line() == ("commontraces: 1 finished session looks safe to share. Run `commontraces` to see it, "
                      "or `commontraces remind off` to stop these notes.")
    session(home, "b", at=T0 + 2 * DAY)
    session(home, "c", at=T0 + 2 * DAY)
    session(home, "at-work", cwd="/home/jane/acme-internal/api", at=T0 + 2 * DAY)
    said = line(T0 + 2 * DAY)
    assert said.startswith("commontraces: 2 finished sessions look safe to share. Run `commontraces` to see them,")
    assert "\n" not in said and len(said) < 160


def test_folder_settings_apply(home):
    work = session(home, "w", cwd="/home/jane/side/api")
    ct.save_config({"exclude": ["/home/jane/side"]})
    assert line() == ""
    assert "ok" not in state(home)["seen"][work]  # an excluded session isn't even read for a rating
    ct.save_config({})
    assert "1 finished session" in line(T0 + 3600)  # allowed again: now it's rated, and counted
    session(home, "elsewhere", cwd="/home/jane/play/x", at=T0 + 2 * DAY)
    ct.save_config({"include": ["/home/jane/oss"]})
    assert line(T0 + 2 * DAY) == ""


def test_an_uploaded_session_is_not_brought_up(home, monkeypatch):
    a = session(home, "a")
    monkeypatch.setattr(ct, "upload_draft", lambda *x, **k: {"id": 7, "review_url": "u"})
    res = ct.upload_one("http://127.0.0.1:9", "tok", a, title="fix the parser tests", yes=True, interactive=False,
                        out=lambda *x: None)
    assert res["uploaded"] and list(state(home)["uploaded"]) == [a]
    assert line() == ""
    session(home, "b")
    assert "1 finished session looks" in line(T0 + 3600)


def test_once_a_day_then_less_often(home):
    session(home, "s0")
    assert line(T0)
    session(home, "s1", at=T0 + 3600, age=40 * 60)
    assert line(T0 + 3600) == ""                               # one line a day at most
    assert "1 finished session looks" in line(T0 + DAY + 60)   # the next day, and only the new one
    session(home, "s2", at=T0 + 3 * DAY)
    assert line(T0 + 3 * DAY) == ""                            # ignored once: three days this time
    assert line(T0 + 4 * DAY + 120)
    session(home, "s3", at=T0 + 10 * DAY)
    assert line(T0 + 11 * DAY) == ""                           # then seven
    assert line(T0 + 11 * DAY + 180)
    session(home, "s4", at=T0 + 40 * DAY)
    assert line(T0 + 41 * DAY) == ""                           # then thirty
    assert line(T0 + 41 * DAY + 240)
    session(home, "s5", at=T0 + 70 * DAY)
    assert line(T0 + 71 * DAY) == "" and state(home)["ignored"] == 5  # and it stays at thirty
    ct.remind_uploaded(session(home, "shared", at=T0 + 70 * DAY))     # you shared something: back to one a day
    assert state(home)["ignored"] == 0
    assert "1 finished session looks" in line(T0 + 71 * DAY + 60)
    session(home, "s6", at=T0 + 72 * DAY)
    assert line(T0 + 72 * DAY + 120)


def test_each_session_once(home):
    a = session(home, "a")
    assert line(T0)
    assert line(T0 + 2 * DAY) == ""         # nothing new: silence, however long it's been
    session(home, "a", turns=6, at=T0 + 4 * DAY)  # the same session, picked up again and finished again
    assert line(T0 + 4 * DAY) == ""
    assert list(state(home)["told"]) == [a]
    session(home, "b", at=T0 + 6 * DAY)
    assert "1 finished session looks" in line(T0 + 6 * DAY)


def test_two_agents_starting_together_get_one_line(home):
    pytest.importorskip("fcntl")
    session(home, "a")
    first = ct._remind_lock(False)  # one hook is in the middle of its look
    assert ct.remind_line(T0) == ("", [])
    first.close()
    assert line(T0)


# --- staying out of the way ----------------------------------------------------

def test_a_cold_start_does_a_little_now_and_the_rest_later(home, monkeypatch, capsys):
    a, b = session(home, "a"), session(home, "b")
    monkeypatch.setattr(ct, "REMIND_NOW", (0.3, 100))  # every session is too big to start on inside the hook
    assert cli(capsys, "remind") == (0, "", "")
    assert state(home)["seen"] == {} and len(LATER) == 1
    LATER.pop()()  # what the hook leaves for a process of its own, after it has answered
    assert all(state(home)["seen"][p]["ok"] is True for p in (a, b))
    assert "2 finished sessions look" in cli(capsys, "remind")[1]
    assert not LATER


def test_out_of_time_means_next_time(home, monkeypatch):
    a = session(home, "a")
    assert "1 finished session looks" in line(T0)
    b = session(home, "b", at=T0 + 2 * DAY)
    session(home, "c", turns=3, at=T0 + 2 * DAY, age=3 * 3600)
    monkeypatch.setattr(ct, "REMIND_NOW", (0.3, os.path.getsize(b) - 1))  # c is small enough to rate in the hook, b isn't
    said, cold = ct.remind_line(T0 + 2 * DAY)
    assert said == "" and [p for p, _ in cold] == [b]     # it waits for b, to say it all in one line
    assert list(state(home)["told"]) == [a]
    ct.remind_catch_up(cold)
    assert "2 finished sessions look" in line(T0 + 2 * DAY + 60)


def test_too_big_to_read_unasked(home, monkeypatch):
    session(home, "a")
    monkeypatch.setattr(ct, "REMIND_NOW", (-1, 1 << 20))  # the clock has already run out
    said, cold = ct.remind_line(T0)
    assert said == "" and len(cold) == 1
    monkeypatch.setattr(ct, "REMIND_LATER", (20, 100))    # and too big to read behind your back, too
    ct.remind_catch_up(cold)
    monkeypatch.setattr(ct, "REMIND_NOW", (0.3, 1 << 20))
    assert ct.remind_line(T0 + 60) == ("", [])            # left for `commontraces list` to rate
    assert [r["privacy"]["level"] for r in ct.sessions()] == ["low"]
    assert "1 finished session looks" in line(T0 + 3600)


def test_a_session_that_never_finishes_rating_is_tried_once(home, monkeypatch, capsys):
    session(home, "fine", age=3 * 3600)
    stuck = session(home, "stuck")  # the newer of the two, so it's rated first
    real, tried = ct.session_info, []

    class Killed(BaseException):
        """The agent gave up on the hook and stopped it."""

    def info(path, check=True, cache=None):
        if check and path == stuck:
            tried.append(path)
            raise Killed()
        return real(path, check=check, cache=cache)
    monkeypatch.setattr(ct, "session_info", info)
    assert cli(capsys, "remind", "--for", "codex") == (0, "", "")
    assert tried == [stuck] and state(home)["seen"][stuck]["ok"] is None
    code, out, err = cli(capsys, "remind", "--for", "codex")  # the next start: it's left alone, and the rest is counted
    assert (code, err) == (0, "") and json.loads(out) == {"systemMessage": ct.remind_words(1)} and tried == [stuck]
    # and the same when it was left for after the hook
    stuck = session(home, "stuck-later", at=T0 + 2 * DAY)
    del tried[:]
    with pytest.raises(Killed):
        ct.remind_catch_up([[stuck, 10]])
    assert tried == [stuck] and state(home)["seen"][stuck]["ok"] is None
    assert ct.remind_line(T0 + 2 * DAY) == ("", [])


def test_uses_what_a_normal_run_already_rated(home, monkeypatch):
    session(home, "a"), session(home, "b"), session(home, "at-work", cwd="/home/jane/acme-internal/api")
    assert len(ct.sessions()) == 3
    cache = (home / ".cache" / "commontraces" / "sessions.json").read_bytes()
    monkeypatch.setattr(ct, "_remind_rate", lambda *a, **k: pytest.fail("rated a session the cache already had"))
    assert "2 finished sessions look" in line()
    # The reminder leaves the list's cache alone: the numbers in `commontraces list` come from it.
    assert (home / ".cache" / "commontraces" / "sessions.json").read_bytes() == cache


def test_a_rating_from_before_turns_were_counted_is_redone(home):
    a = session(home, "a")
    ct.sessions()
    cache = ct.load_cache()
    assert cache[a]["turns"] == 4 and cache[a]["messages"] == 16
    del cache[a]["turns"]  # as an older commontraces left it
    ct.save_cache(cache)
    assert "1 finished session looks" in line()
    assert state(home)["seen"][a]["ok"] is True  # rated by the reminder itself


def test_turns_are_what_the_person_asked():
    def msg(**m):
        return json.dumps({"type": "message", "message": m})
    text = "\n".join([json.dumps({"type": "session", "harness": "x"}),
                      msg(role="user", content="first"), msg(role="assistant", content='then I set "role": "user"'),
                      msg(role="tool", content={"role": "user"}), msg(content="second", role="user"), "{not json \"role\": \"user\""])
    assert ct._turns(text) == 2 and ct._turns("") == 0


def test_never_asks_the_network(home, monkeypatch, tmp_path):
    """Whether a repo is public decides the rating, and only a normal run asks. Until one
    has, a session in that repo isn't counted."""
    monkeypatch.delenv("COMMONTRACES_OFFLINE")  # the fixture's closed network would fail the test if it were asked
    for name in ("open", "closed"):
        d = tmp_path / name
        (d / ".git").mkdir(parents=True)
        (d / ".git" / "config").write_text(f'[remote "origin"]\n\turl = git@github.com:acme/{name}.git\n')
        (d / "LICENSE").write_text("MIT")
        session(home, name, cwd=str(d))
    assert line() == ""
    seen = state(home)["seen"]
    assert sorted(s["need"] for s in seen.values()) == [["github.com/acme/closed"], ["github.com/acme/open"]]
    assert all(s["ok"] is None for s in seen.values())
    assert line(T0 + 3600) == ""  # still nobody has asked
    ct.save_cache({"repos": {"github.com/acme/open": [True, T0], "github.com/acme/closed": [False, T0]}})
    assert "1 finished session looks" in line(T0 + 2 * 3600)
    assert sorted(str(s["ok"]) for s in state(home)["seen"].values()) == ["False", "True"]


@pytest.mark.parametrize("shape,quiet", [(None, ""), ("claude-code", ""), ("codex", ""), ("antigravity", "{}\n")])
def test_any_error_prints_nothing(home, monkeypatch, capsys, shape, quiet):
    session(home, "a")
    args = ["remind"] + (["--for", shape] if shape else [])
    for boom in (RuntimeError("no"), SystemExit("Error: no"), OSError("disk"), KeyboardInterrupt()):
        def fail(*a, **k):
            raise boom
        monkeypatch.setattr(ct, "discover", fail)
        assert cli(capsys, *args) == (0, quiet, "")
    monkeypatch.undo()


def test_broken_files_do_not_break_it(home, capsys):
    session(home, "a")
    (home / ".config" / "commontraces").mkdir(parents=True)
    (home / ".config" / "commontraces" / "config.json").write_text("[1, 2")
    (home / ".cache" / "commontraces").mkdir(parents=True)
    (home / ".cache" / "commontraces" / "remind.json").write_text('{"told": 5, "next": "soon", "seen": [')
    (home / ".cache" / "commontraces" / "sessions.json").write_text('["not", "a", "cache"]')
    code, out, err = cli(capsys, "remind", "--for", "codex")
    assert (code, err) == (0, "") and "1 finished session looks" in json.loads(out)["systemMessage"]
    (home / ".claude" / "projects" / "-home-jane-oss-tool" / "junk.jsonl").write_bytes(b"\x00\xff{{{" * 200)
    os.utime(home / ".claude" / "projects" / "-home-jane-oss-tool" / "junk.jsonl", (T0 - 7200, T0 - 7200))
    assert cli(capsys, "remind") == (0, "", "")


# --- the three shapes ----------------------------------------------------------

def test_shapes(home, capsys):
    said = ct.remind_words(3)
    assert ct.remind_shape(said, None) == said and ct.remind_shape("", None) == ""
    for agent in ("claude-code", "codex"):
        assert json.loads(ct.remind_shape(said, agent)) == {"systemMessage": said}
        assert ct.remind_shape("", agent) == ""  # nothing at all, so the agent shows nothing
    assert json.loads(ct.remind_shape(said, "antigravity")) == {
        "injectSteps": [{"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": said}}}]}
    assert ct.remind_shape("", "antigravity") == "{}"  # it wants JSON every time
    # and through the command itself, one agent after another on the same machine
    session(home, "a")
    code, out, err = cli(capsys, "remind", "--for", "claude-code")
    assert (code, err) == (0, "") and json.loads(out) == {"systemMessage": ct.remind_words(1)}
    assert cli(capsys, "remind", "--for", "codex") == (0, "", "")
    assert cli(capsys, "remind", "--for", "antigravity") == (0, "{}\n", "")
    assert cli(capsys, "remind") == (0, "", "")


# --- remind on, off, status ----------------------------------------------------

def ours(doc):
    return [h["command"] for g in doc["hooks"]["SessionStart"] for h in g["hooks"] if "remind --for" in h["command"]]


def test_claude_code_round_trip(home, capsys):
    path = home / ".claude" / "settings.json"
    path.parent.mkdir()
    before = {"model": "opus", "permissions": {"allow": ["Bash(ls:*)"]}, "env": {"NAME": "Zoë"},
              "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo pre"}]}],
                        "SessionStart": [{"matcher": "resume", "hooks": [{"type": "command", "command": "echo back"}]}]}}
    path.write_text(json.dumps(before, indent=4))
    os.chmod(path, 0o640)
    code, out, _ = cli(capsys, "remind", "on", "claude")
    assert code == 0 and out.startswith("Claude Code: on (~/.claude/settings.json)") and "Nothing is uploaded" in out
    doc = json.loads(path.read_text())
    assert doc["hooks"]["SessionStart"][:1] == before["hooks"]["SessionStart"]
    added = doc["hooks"]["SessionStart"][1]
    assert added["matcher"] == "startup" and added["hooks"][0]["type"] == "command" and added["hooks"][0]["timeout"] == 5
    assert added["hooks"][0]["command"].endswith(" remind --for claude-code")
    assert {k: v for k, v in doc.items() if k != "hooks"} == {k: v for k, v in before.items() if k != "hooks"}
    assert doc["hooks"]["PreToolUse"] == before["hooks"]["PreToolUse"] and "Zoë" in path.read_text()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o640 and os.listdir(path.parent) == ["settings.json"]
    once = path.read_bytes()
    code, out, _ = cli(capsys, "remind", "on", "claude-code")
    assert code == 0 and out.startswith("Claude Code: already on") and path.read_bytes() == once
    assert cli(capsys, "remind", "status")[1].splitlines()[0] == "Claude Code: on"
    assert cli(capsys, "remind", "off")[1] == "Claude Code: off\n"
    assert json.loads(path.read_text()) == before
    assert cli(capsys, "remind", "off")[1] == "Claude Code: already off\n" and json.loads(path.read_text()) == before
    assert cli(capsys, "remind", "status")[1].splitlines()[0] == "Claude Code: off"


def test_settings_kept_as_a_link_stay_a_link(home, capsys):
    (home / "dotfiles").mkdir()
    (home / "dotfiles" / "claude.json").write_text('{"model": "opus"}')
    (home / ".claude").mkdir()
    os.symlink(home / "dotfiles" / "claude.json", home / ".claude" / "settings.json")
    cli(capsys, "remind", "on")
    assert os.path.islink(home / ".claude" / "settings.json")
    doc = json.loads((home / "dotfiles" / "claude.json").read_text())
    assert doc["model"] == "opus" and len(ours(doc)) == 1 and os.listdir(home / "dotfiles") == ["claude.json"]


def test_claude_code_without_settings_yet(home, capsys, monkeypatch):
    conf = home / "elsewhere"
    conf.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    assert "Claude Code: on (~/elsewhere/settings.json, a new file)" in cli(capsys, "remind", "on")[1]
    assert len(ours(json.loads((conf / "settings.json").read_text()))) == 1
    cli(capsys, "remind", "off")
    assert json.loads((conf / "settings.json").read_text()) == {}
    assert not (home / ".claude").exists()


def test_codex_goes_after_the_groups_already_there(home, capsys):
    path = home / ".codex" / "hooks.json"
    path.parent.mkdir()
    before = {"hooks": {"SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": "one", "timeout": 5}]},
                                         {"hooks": [{"type": "command", "command": "two"}, {"type": "command", "command": "three"}]}],
                        "Stop": [{"hooks": [{"type": "command", "command": "bye"}]}]}}
    path.write_text(json.dumps(before))
    code, out, _ = cli(capsys, "remind", "on", "codex")
    assert code == 0 and "Codex: on (~/.codex/hooks.json). Codex will ask you once to trust the new hook" in out
    doc = json.loads(path.read_text())
    # Codex knows a trusted hook by its place, so the two that were there keep theirs.
    assert doc["hooks"]["SessionStart"][:2] == before["hooks"]["SessionStart"] and doc["hooks"]["Stop"] == before["hooks"]["Stop"]
    assert len(doc["hooks"]["SessionStart"]) == 3
    assert doc["hooks"]["SessionStart"][2]["matcher"] == "startup"
    assert doc["hooks"]["SessionStart"][2]["hooks"] == [{"type": "command", "command": ours(doc)[0], "timeout": 5}]
    assert ours(doc)[0].endswith(" remind --for codex")
    once = path.read_bytes()
    out = cli(capsys, "remind", "on", "codex")[1]
    assert "Codex: already on" in out and "trust" not in out and path.read_bytes() == once
    assert cli(capsys, "remind", "off", "codex")[1] == "Codex: off\n"
    assert json.loads(path.read_text()) == before
    # A hook you added after ours moves up a place when ours goes, and Codex will want to see it again.
    cli(capsys, "remind", "on", "codex")
    doc = json.loads(path.read_text())
    doc["hooks"]["SessionStart"].append({"hooks": [{"type": "command", "command": "four"}]})
    path.write_text(json.dumps(doc))
    assert "Codex may ask you again to trust the hooks that came after it" in cli(capsys, "remind", "off", "codex")[1]
    assert [g["hooks"][0]["command"] for g in json.loads(path.read_text())["hooks"]["SessionStart"]] == ["one", "two", "four"]


def test_codex_home_and_a_first_hooks_file(home, capsys, monkeypatch):
    conf = home / "cx"
    conf.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(conf))
    assert "Codex: on (~/cx/hooks.json, a new file)" in cli(capsys, "remind", "on", "codex")[1]
    assert len(ours(json.loads((conf / "hooks.json").read_text()))) == 1
    assert cli(capsys, "remind", "off", "codex")[1] == "Codex: off\n"
    assert os.listdir(conf) == []  # the file held nothing but our hook, so it goes too


def test_codex_hooks_kept_in_config_toml(home, capsys):
    conf = home / ".codex"
    conf.mkdir()
    toml = 'model = "gpt"\n\n[[hooks.SessionStart]]\nmatcher = "startup"\n\n[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "one"\n'
    (conf / "config.toml").write_text(toml)
    code, out, _ = cli(capsys, "remind", "on", "codex")
    # A hooks.json beside hooks in config.toml makes Codex warn at every start, so it's left to you.
    assert code == 1 and "Codex: your hooks are in config.toml, which commontraces doesn't edit" in out
    assert "[[hooks.SessionStart.hooks]]" in out and "remind --for codex" in out and "timeout = 5" in out
    assert os.listdir(conf) == ["config.toml"] and (conf / "config.toml").read_text() == toml
    command = next(l for l in out.splitlines() if l.startswith("command = "))
    (conf / "config.toml").write_text(toml + "\n[[hooks.SessionStart]]\n[[hooks.SessionStart.hooks]]\n" + command + "\n")
    assert cli(capsys, "remind", "status")[1].splitlines()[1] == "Codex: on (in config.toml)"
    assert "Codex: left alone. The hook is in config.toml" in cli(capsys, "remind", "off", "codex")[1]
    assert "remind --for codex" in (conf / "config.toml").read_text()


def test_antigravity_round_trip(home, capsys):
    conf = home / ".gemini" / "config"
    conf.mkdir(parents=True)
    path = conf / "hooks.json"
    assert "Antigravity: on (~/.gemini/config/hooks.json, a new file)" in cli(capsys, "remind", "on", "antigravity")[1]
    doc = json.loads(path.read_text())
    assert list(doc) == ["commontraces"] and list(doc["commontraces"]) == ["SessionStart"]
    (hook,) = doc["commontraces"]["SessionStart"]
    assert hook["type"] == "command" and hook["timeout"] == 5 and hook["command"].endswith(" remind --for antigravity")
    assert os.path.isabs(hook["command"].split(" || ")[1].split()[0])  # its hooks don't get a login shell's PATH
    assert "Antigravity: already on" in cli(capsys, "remind", "on", "agy")[1]
    assert cli(capsys, "remind", "off", "antigravity")[1] == "Antigravity: off\n" and not path.exists()
    before = {"lint": {"PostToolUse": [{"type": "command", "command": "lint"}], "SessionStart": [{"type": "command", "command": "hello"}]}}
    path.write_text(json.dumps(before))
    cli(capsys, "remind", "on")
    assert json.loads(path.read_text()) == dict(before, commontraces=doc["commontraces"])
    cli(capsys, "remind", "off")
    assert json.loads(path.read_text()) == before


def test_setup_asks_and_the_answer_defaults_to_no(home, capsys, monkeypatch):
    import io
    import shutil
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    monkeypatch.setattr(shutil, "which", lambda name: None)  # no real agent is started, and no MCP server added
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"# the skill"))
    asked = []

    def answers(*replies):
        replies = list(replies)
        monkeypatch.setattr(ct, "_ask", lambda q, default="": (asked.append(q), replies.pop(0) or default)[1])
    hooks = lambda: (os.path.exists(home / ".claude" / "settings.json"), os.path.exists(home / ".codex" / "hooks.json"))
    answers("y", "y", "")  # yes to the skill twice, then Enter at the reminder's question
    ct.setup_agents("http://127.0.0.1:9")
    assert len(asked) == 3 and "at most once a day" in asked[2] and asked[2].endswith("[y/N] ") and hooks() == (False, False)
    ct.setup_agents("http://127.0.0.1:9", yes=True)  # -y, or an agent running it: it says how, and turns nothing on
    out = capsys.readouterr().out
    assert len(asked) == 3 and "`commontraces remind on` adds one line" in out and hooks() == (False, False)
    answers("n", "n", "yes")
    ct.setup_agents("http://127.0.0.1:9")
    out = capsys.readouterr().out
    assert hooks() == (True, True) and "Claude Code: on" in out and "Codex: on" in out
    answers("n", "n")  # already on everywhere: it doesn't ask again
    ct.setup_agents("http://127.0.0.1:9")
    assert len(asked) == 8 and "remind" not in capsys.readouterr().out


def test_only_agents_on_this_machine(home, capsys):
    code, out, _ = cli(capsys, "remind", "on")
    assert code == 1 and out == "Nothing was changed.\n" and os.listdir(home) == []
    (home / ".claude").mkdir()
    code, out, _ = cli(capsys, "remind", "on")
    assert code == 0 and "Claude Code: on" in out and "Codex" not in out and "Antigravity" not in out
    assert sorted(os.listdir(home)) == [".claude"]
    code, out, _ = cli(capsys, "remind", "on", "codex")
    assert code == 1 and out == "Codex: not on this machine\nNothing was changed.\n" and sorted(os.listdir(home)) == [".claude"]
    assert cli(capsys, "remind", "status")[1] == ("Claude Code: on\nCodex: not on this machine\nAntigravity: not on this machine\n"
                                                  "There's no reminder for opencode or pi yet.\n")
    with pytest.raises(SystemExit) as e:
        ct.main(["remind", "on", "opencode"])
    assert "no reminder for opencode" in str(e.value)


def test_a_settings_file_it_cannot_read_is_left_alone(home, capsys):
    for folder, name, text in ((".claude", "settings.json", '{"model": "opus",}'), (".codex", "hooks.json", '{"hooks": []}'),
                               (".gemini/config", "hooks.json", '["a list"]')):
        (home / folder).mkdir(parents=True)
        (home / folder / name).write_text(text)
    code, out, _ = cli(capsys, "remind", "on")
    assert code == 1 and out.count("left alone") == 3 and "Nothing was changed." in out
    assert (home / ".claude" / "settings.json").read_text() == '{"model": "opus",}'
    assert (home / ".codex" / "hooks.json").read_text() == '{"hooks": []}'
    assert (home / ".gemini" / "config" / "hooks.json").read_text() == '["a list"]'
    assert [f for d, _, fs in os.walk(home) for f in fs if f.endswith(".tmp")] == []


def test_status_says_when_the_next_line_can_come(home, capsys):
    (home / ".claude").mkdir()
    session(home, "a")
    assert ct.remind_line(time.time())[0]
    out = cli(capsys, "remind", "status")[1]
    assert "The last line was just now. The next one can come in 23h, if there's something new to share." in out


# --- the real thing: the installed command, run by a shell, in a throwaway home ---

def run_hook(home, command):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_CACHE_HOME=str(home / ".cache"), COMMONTRACES_OFFLINE="1", PATH=os.path.dirname(sys.executable) + os.pathsep + "/usr/bin:/bin")
    return subprocess.run(["sh", "-c", command], capture_output=True, text=True, env=env, timeout=60, cwd=str(home),
                          stdin=subprocess.DEVNULL)


@pytest.mark.skipif(os.name == "nt", reason="the hook's command is written for sh")
def test_the_installed_command_end_to_end(home, capsys, monkeypatch):
    (home / ".claude").mkdir()
    cli(capsys, "remind", "on")
    command = ours(json.loads((home / ".claude" / "settings.json").read_text()))[0]
    assert sys.executable in command and os.path.join(HERE, "commontraces.py") in command
    session(home, "small")
    big = session(home, "big", pad=400_000)  # over a megabyte: too much for the hook, so it's rated afterwards
    assert os.path.getsize(big) > ct.REMIND_NOW[1]
    began = time.time()
    p = run_hook(home, command)
    # One is rated and one isn't yet, so it waits and says nothing, to say it all in one line.
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "") and time.time() - began < 5
    assert state(home)["told"] == {}
    for _ in range(100):  # the process the hook left behind rates the big one
        if (state(home)["seen"].get(big) or {}).get("ok"):
            break
        time.sleep(0.1)
    assert state(home)["seen"][big]["ok"] is True
    p = run_hook(home, command)
    assert (p.returncode, p.stderr) == (0, "") and json.loads(p.stdout) == {"systemMessage": ct.remind_words(2)}
    p = run_hook(home, command)
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")
    # If commontraces is removed and the hook is left behind, it does nothing instead of failing.
    gone = command.replace(os.path.join(HERE, "commontraces.py"), str(home / "gone.py"))
    p = run_hook(home, gone)
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")


@pytest.mark.skipif(os.name == "nt", reason="the hook's command is written for sh")
def test_the_command_uses_the_installed_program(home, monkeypatch):
    exe = home / "bin dir" / "commontraces"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\necho ran \"$@\"\n")
    os.chmod(exe, 0o755)
    monkeypatch.setenv("PATH", str(exe.parent) + os.pathsep + os.environ["PATH"])
    command = ct._remind_command("codex")
    assert command.count(str(exe)) == 2  # once to see it's still there, once to run it
    assert run_hook(home, command).stdout == "ran remind --for codex\n"
    os.unlink(exe)
    p = run_hook(home, command)
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")


def test_a_cache_it_cannot_write_is_not_an_error(home):
    (home / "file").write_text("not a folder")
    env = dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / "file" / "cache"), XDG_CONFIG_HOME=str(home / ".config"),
               COMMONTRACES_OFFLINE="1")
    for shape, quiet in (("claude-code", ""), ("antigravity", "{}\n")):
        p = subprocess.run([sys.executable, os.path.join(HERE, "commontraces.py"), "remind", "--for", shape],
                           capture_output=True, text=True, env=env, timeout=60, stdin=subprocess.DEVNULL)
        assert (p.returncode, p.stdout, p.stderr) == (0, quiet, "")
