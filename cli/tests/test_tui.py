"""`commontraces` on its own: the list you select from, and the review that cleans what
you selected in a table before anything goes up. The screens are drawn with curses;
what each key does, and what each line says, is plain functions, tested here."""
import os, stat, sys, threading
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct


def rows(n):
    return [{"n": i + 1, "path": f"/s/{i + 1}.jsonl", "harness": "claude-code", "folder": "/home/jane/oss/tool",
             "first": f"ask {i + 1}", "modified": 0, "privacy": {"held": None, "reasons": []}} for i in range(n)]


def words(keys):
    return {k: what for k, what in keys}


def test_the_list_has_a_few_keys_and_its_foot_says_what_each_does():
    rs, st = rows(47), {"cur": 0, "picked": set(), "msg": ""}
    keys = ct.tui_keys(rs, st, 20)
    assert [k for k, _ in keys] == ["↑ ↓", "← →", "space", "p", "a", "enter", "q"]
    assert words(keys) == {"↑ ↓": "move", "← →": "page", "space": "select", "p": "select page (20)", "a": "select all (47)",
                           "enter": "review and upload", "q": "quit"}
    assert [k for k, _ in ct.tui_keys(rs, st, 20, utf=False)][:2] == ["up/down", "left/right"]   # a terminal without arrows
    # space selects the session you're on and moves to the next
    assert ct.tui_key("space", rs, st, 20) is None and st["picked"] == {"/s/1.jsonl"} and st["cur"] == 1
    assert words(ct.tui_keys(rs, st, 20))["enter"] == "review and upload (1)"
    # p takes the page you're looking at, and then offers to let it go again
    ct.tui_key("p", rs, st, 20)
    assert len(st["picked"]) == 20 and words(ct.tui_keys(rs, st, 20))["p"] == "unselect page (20)"
    ct.tui_key("p", rs, st, 20)
    assert not st["picked"] and words(ct.tui_keys(rs, st, 20))["p"] == "select page (20)"
    # a takes every session, not only the ones on screen
    ct.tui_key("a", rs, st, 20)
    assert len(st["picked"]) == 47 and words(ct.tui_keys(rs, st, 20))["a"] == "unselect all (47)"
    assert words(ct.tui_keys(rs, st, 20))["enter"] == "review and upload (47)"
    ct.tui_key("a", rs, st, 20)
    assert not st["picked"]
    # pages are fixed, so "this page" doesn't shift as you move: the last one here holds 7
    st["cur"] = 0
    ct.tui_key("right", rs, st, 20)
    assert st["cur"] == 20
    ct.tui_key("right", rs, st, 20)
    assert st["cur"] == 40 and words(ct.tui_keys(rs, st, 20))["p"] == "select page (7)"
    ct.tui_key("right", rs, st, 20)
    assert st["cur"] == 40                      # already on the last page
    ct.tui_key("p", rs, st, 20)
    assert st["picked"] == {f"/s/{i}.jsonl" for i in range(41, 48)}
    ct.tui_key("left", rs, st, 20)
    assert st["cur"] == 20
    for _ in range(30):
        ct.tui_key("down", rs, st, 20)
    assert st["cur"] == 46
    # enter goes on to the review, and only with something selected
    assert ct.tui_key("enter", rs, st, 20) == "upload"
    st["picked"].clear()
    assert ct.tui_key("enter", rs, st, 20) is None and st["msg"] == ct.TUI_NONE
    assert ct.tui_key("q", rs, st, 20) == "quit"
    # nothing else is a key: not the folder filters and the upload key the list used to have
    before = dict(st, picked=set(st["picked"]))
    for k in ("u", "f", "x", "i", "*", ""):
        assert ct.tui_key(k, rs, st, 20) is None
    assert (st["cur"], st["picked"]) == (before["cur"], before["picked"])
    # and with no sessions at all nothing breaks
    empty = {"cur": 0, "picked": set(), "msg": ""}
    assert ct.tui_key("p", [], empty, 20) is None and ct.tui_key("space", [], empty, 20) is None
    assert words(ct.tui_keys([], empty, 20))["a"] == "select all (0)"


def test_the_keys_at_the_foot_wrap_between_keys_and_never_inside_one():
    keys = [("↑ ↓", "move"), ("space", "select"), ("p", "select page (21)"), ("enter", "review and upload (3)"), ("q", "quit")]
    one = ct._wrap(keys, 200)
    assert one == [keys]
    two = ct._wrap(keys, 50)
    assert [pair for line in two for pair in line] == keys and len(two) == 2
    assert all(sum(len(k) + 1 + len(w) for k, w in line) + 3 * (len(line) - 1) <= 50 for line in two)


PRIVATE = "it ran in github.com/acme/api, which isn't a public repo"


def cleaned(path, saw=None, replaced=None, secret_lines=None, model=None):
    """What prepare returns for a session, as far as the review reads it. saw is what the
    privacy check saw: nothing, "note" for something to look at, or "held" for a repo
    that isn't public."""
    seen = {"note": [{"kind": "company", "tag": "work folder", "why": "the folder name says work"}],
            "held": [{"kind": "company", "tag": "private repo", "why": PRIVATE}]}.get(saw, [])
    return {"path": path.replace(".jsonl", ".cleaned.jsonl"), "review": path.replace(".jsonl", ".review.json"), "image_dir": None,
            "source": path, "folder": "/home/jane/oss/tool", "harness": "claude-code", "replaced": replaced or {},
            "secret_lines": secret_lines or [], "text_bytes": 100, "bytes": 100, "not_a_session": None,
            "suggested_title": "title of " + os.path.basename(path),
            "privacy": {"held": PRIVATE if saw == "held" else None, "reasons": seen},
            "model": model if model is not None else {"name": "m", "ran": True, "replaced": 0, "unsure": []}}


def test_the_review_cleans_each_session_and_keeps_its_bar_current(monkeypatch):
    rs, kept, seen = rows(5), {}, []

    def prepare(path, use_model, include_sub):
        n = int(os.path.basename(path).split(".")[0])
        it = next(x for x in items if x["row"]["n"] == n)
        seen.append((n, it["state"], it["frac"]))
        ct.PROGRESS_TO(30, 120)                    # the model says how far it has read
        seen.append((n, it["state"], it["frac"]))
        if n == 4:
            raise SystemExit("/s/4.jsonl: no messages found")
        return cleaned(path, saw="held" if n == 2 else "note" if n == 5 else None,
                       secret_lines=[7] if n == 3 else None, replaced={"email": 2} if n == 1 else None)
    monkeypatch.setattr(ct, "prepare", prepare)
    items = ct.review_items(rs, kept)
    assert [it["state"] for it in items] == ["waiting"] * 5 and all(it["frac"] == 0 for it in items)
    ct.clean_items(items, False, threading.Event(), kept)
    assert seen[:2] == [(1, "cleaning", 0.0), (1, "cleaning", 0.25)]
    assert ct.PROGRESS_TO is None                                    # the terminal's own percentage is back for everything else
    assert [it["state"] for it in items] == ["done", "done", "done", "failed", "done"]
    assert items[0]["title"] == "title of 1.jsonl" and items[0]["frac"] == 1.0 and not items[0]["why"]
    # what would be refused anyway is marked before you send anything: a session from a repo that isn't public, and one
    # that still looks like it holds a secret
    assert items[1]["why"] == PRIVATE + ". To share it anyway, run `commontraces upload 2`, which asks first"
    assert "still look like secrets" in items[2]["why"]
    assert items[3]["error"] == "/s/4.jsonl: no messages found" and items[3]["res"] is None
    # a session the check saw something in is cleaned like the rest, and starts left out until you put it back
    assert [it["row"]["n"] for it in ct.review_ready(items)] == [1] and items[4]["out"] and items[4]["noted"] and not items[4]["why"]
    assert ct.review_detail(items[4])[1] == "The privacy check saw: the folder name says work."
    assert ct.review_detail(items[4])[-1].startswith("It's left out for that reason. Press space to put it back. The cleaned copy: ")
    ct.review_key("space", items, {"cur": 4, "msg": "", "edit": None})
    assert [it["row"]["n"] for it in ct.review_ready(items)] == [1, 5] and not items[4]["noted"]
    ct.review_key("space", items, {"cur": 4, "msg": "", "edit": None})
    assert ct.review_detail(items[4])[-1].startswith("You left it out. The cleaned copy: ")   # now it's your own choice
    ct.review_key("space", items, {"cur": 4, "msg": "", "edit": None})
    # going back to the list and on again doesn't clean a session a second time
    n = len(seen)
    again = ct.review_items(rs[:2] + rs[4:], kept)
    assert [it["state"] for it in again] == ["done", "done", "done"] and again[0] is items[0]
    ct.clean_items(again, False, threading.Event(), kept)
    assert len(seen) == n
    # leaving the review ends a cleaning that's under way, between two steps of the model
    stop, fresh = threading.Event(), ct.review_items(rows(7)[5:], kept)

    def slow(path, use_model, include_sub):
        stop.set()
        ct.PROGRESS_TO(1, 100)
        raise AssertionError("the run went on after it was stopped")
    monkeypatch.setattr(ct, "prepare", slow)
    ct.clean_items(fresh, False, stop, kept)
    assert [it["state"] for it in fresh] == ["waiting", "waiting"] and ct.PROGRESS_TO is None


def ready_items(monkeypatch, n=3, **kw):
    monkeypatch.setattr(ct, "prepare", lambda path, use_model, include_sub: cleaned(path, **kw))
    items = ct.review_items(rows(n), {})
    ct.clean_items(items, False, threading.Event(), {})
    return items


def test_the_review_has_three_ways_on_and_enter_is_none_of_them(monkeypatch):
    items = ct.review_items(rows(3), {})
    st = {"cur": 0, "msg": "", "edit": None}
    keys = ct.review_keys(items, st)
    assert [k for k, _ in keys] == ["↑ ↓", "space", "r", "p", "d", "e", "q"]
    # the count is how many are set to go up, the ones still being cleaned included
    assert words(keys) == {"↑ ↓": "move", "space": "leave out", "r": "rename", "p": "publish (3)", "d": "save as drafts (3)",
                           "e": "export for your agent (3)", "q": "back"}
    # while sessions are still being cleaned, no way on is open
    for k in ("p", "d", "e", "enter"):
        assert ct.review_key(k, items, st) is None and st["msg"] == ct.REVIEW_BUSY
    items = ready_items(monkeypatch)
    assert words(ct.review_keys(items, st))["p"] == "publish (3)" and words(ct.review_keys(items, st))["e"] == "export for your agent (3)"
    # enter brought you here from the list, so a second one by habit sends nothing: it says which keys do
    assert ct.review_key("enter", items, st) is None and st["msg"] == ct.REVIEW_NO_ENTER
    assert ct.review_key("d", items, st) == "drafts" and ct.review_key("e", items, st) == "export"
    assert ct.review_key("q", items, st) == "back" and ct.review_key("esc", items, st) == "back"
    # publishing can't be taken back, so p asks once more, and only y goes on
    assert ct.review_key("p", items, st) is None and st["confirm"] and st["msg"] == ct.review_confirm(3)
    assert st["msg"] == ("Publish these 3 sessions? They become public domain, and copies people download can't be pulled back. "
                         "Press y to publish.")
    assert ct.review_keys(items, st) == [("y", "publish (3)"), ("any other key", "go back")]
    assert ct.review_key("enter", items, st) is None and not st["confirm"] and st["msg"] == ""   # any other key: back to the review
    assert ct.review_key("y", items, st) is None                                                  # a y by itself does nothing
    ct.review_key("p", items, st)
    assert ct.review_key("y", items, st) == "publish" and not st["confirm"]
    assert ct.review_confirm(1) == ("Publish this session? It becomes public domain, and copies people download can't be pulled back. "
                                    "Press y to publish.")
    # space leaves the session you're on out, and puts it back
    ct.review_key("down", items, st)
    ct.review_key("space", items, st)
    assert items[1]["out"] and [it["row"]["n"] for it in ct.review_ready(items)] == [1, 3]
    assert words(ct.review_keys(items, st))["space"] == "put back" and words(ct.review_keys(items, st))["p"] == "publish (2)"
    ct.review_key("space", items, st)
    assert not items[1]["out"] and len(ct.review_ready(items)) == 3
    # with everything left out there is nothing to send, and it says so
    for it in items:
        it["out"] = True
    for k in ("p", "d", "e"):
        assert ct.review_key(k, items, st) is None and st["msg"] == ct.REVIEW_NONE and not st.get("confirm")
    # a session from a repo that isn't public can't be put back in from here
    held = ready_items(monkeypatch, n=1, saw="held")
    st = {"cur": 0, "msg": "", "edit": None}
    ct.review_key("space", held, st)
    assert not ct.review_ready(held) and st["msg"].startswith("Can't include it: " + PRIVATE)
    assert words(ct.review_keys(held, st))["p"] == "publish (0)"


def test_you_can_rename_any_session_on_the_review(monkeypatch):
    items = ready_items(monkeypatch)
    st = {"cur": 2, "msg": "", "edit": None}
    assert ct.review_key("r", items, st) is None and st["edit"] == "title of 3.jsonl"
    assert words(ct.review_keys(items, st)) == {"enter": "save", "esc": "cancel"}
    # while you type, every key is text: u and q don't upload or leave
    ct.review_key("clear", items, st)
    for ch in "quiet fix":
        assert ct.review_key(ch, items, st) is None
    assert st["edit"] == "quiet fix"
    ct.review_key("backspace", items, st)
    ct.review_key("backspace", items, st)
    ct.review_key("backspace", items, st)
    for ch in "uu":
        ct.review_key(ch, items, st)
    assert st["edit"] == "quiet uu"
    assert ct.review_key("enter", items, st) is None and st["edit"] is None and items[2]["title"] == "quiet uu"
    # a title of a letter or two isn't taken, and esc leaves the old one
    ct.review_key("r", items, st)
    ct.review_key("clear", items, st)
    ct.review_key("a", items, st)
    assert ct.review_key("enter", items, st) is None and st["msg"] == ct.TITLE_SHORT and st["edit"] == "a"
    ct.review_key("esc", items, st)
    assert st["edit"] is None and items[2]["title"] == "quiet uu"
    # a name given before the session was cleaned is kept when the cleaning finishes
    monkeypatch.setattr(ct, "prepare", lambda path, use_model, include_sub: cleaned(path))
    early = ct.review_items(rows(1), {})
    st = {"cur": 0, "msg": "", "edit": None}
    ct.review_key("r", early, st)
    assert st["edit"] == "ask 1"                                     # until it's cleaned, the name starts from its first message
    for ch in " renamed":
        ct.review_key(ch, early, st)
    ct.review_key("enter", early, st)
    ct.clean_items(early, False, threading.Event(), {})
    assert early[0]["title"] == "ask 1 renamed"


def test_the_review_says_what_the_check_saw_in_each_session_and_what_was_replaced(monkeypatch):
    monkeypatch.setattr(ct, "HOME", "/home/jane")
    model = {"name": "m", "ran": True, "replaced": 2, "unsure": [{"text": "Wen"}]}
    items = ready_items(monkeypatch, n=1, saw="note", replaced={"email": 1, "person": 1, "address": 1}, model=model)
    assert ct.review_detail(items[0]) == [
        "Session 1, from claude-code in ~/oss/tool.",
        "The privacy check saw: the folder name says work.",
        "Replaced: 1 address, 1 email, 1 person (2 by the local model). The model left in 1 value it wasn't sure of: "
        "the review file lists it.",
        "It's left out for that reason. Press space to put it back. The cleaned copy: /s/1.cleaned.jsonl"]
    plain = ready_items(monkeypatch, n=1)
    # a session the check saw nothing in gets no line about it, and none gets a rating
    assert ct.review_detail(plain[0])[1:] == ["Neither the rules nor the local model replaced anything.", "The cleaned copy: /s/1.cleaned.jsonl"]
    off = ready_items(monkeypatch, n=1, model={"name": "m", "ran": False, "why": "it isn't installed"})
    assert ct.review_detail(off[0])[1] == "Nothing was replaced. The local model didn't run, so names and addresses weren't checked."
    some = ready_items(monkeypatch, n=1, replaced={"email": 2, "api_key": 3, "person": 2, "address": 2, "company": 2, "ip": 1},
                       model={"name": "m", "ran": False})
    assert ct.review_detail(some[0])[1] == ("Replaced: 2 addresses, 3 API keys, 2 companies, 2 emails, 1 IP, 2 people. "
                                            "The local model didn't run, so names and addresses weren't checked.")
    held = ready_items(monkeypatch, n=1, saw="held")
    assert ct.review_detail(held[0])[-1] == f"It can't go up from here: {PRIVATE}. To share it anyway, run `commontraces upload 1`, which asks first."
    assert not any(line.startswith("The privacy check saw") for line in ct.review_detail(held[0]))   # said once, where it counts
    waiting = ct.review_items(rows(1), {})
    assert ct.review_detail(waiting[0]) == ["Session 1, from claude-code in ~/oss/tool.", "Waiting to be cleaned."]
    waiting[0].update(state="failed", error="no messages found")
    assert ct.review_detail(waiting[0])[1] == "It couldn't be cleaned: no messages found"
    # the bar on each row
    assert ct.bar(0, 12) == "░" * 12 and ct.bar(1, 12) == "█" * 12 and ct.bar(0.5, 12) == "█" * 6 + "░" * 6
    assert ct.bar(0.5, 6, utf=False) == "###---" and ct.bar(7, 4) == "████" and ct.bar(-1, 4) == "░░░░"


def test_exporting_writes_a_list_for_an_agent_and_uploads_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(ct, "call", lambda *a, **k: pytest.fail("exporting talked to the site"))
    items = ready_items(monkeypatch, n=3, replaced={"email": 2})
    items[0]["title"] = "Fix Jane's parser"
    items[1]["out"] = True
    dest = ct.export_for_agent("https://commontraces.org", items)
    assert os.path.dirname(dest) == str(ct.cache_dir()) and os.path.basename(dest).startswith("to-check-") and dest.endswith(".md")
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(dest).st_mode) == 0o600
    text = open(dest, encoding="utf-8").read()
    assert "## 1. Fix Jane's parser" in text and "## 2. title of 3.jsonl" in text and "2.jsonl" not in text   # the one left out isn't listed
    assert "- cleaned copy: /s/1.cleaned.jsonl" in text and "- review file: /s/1.review.json" in text
    assert "privacy check" not in text and "- replaced: 2 emails.\n" in text   # nothing to say about one the check saw nothing in
    # the command it gives is the one skill.md describes: it publishes, with the title quoted for a shell
    assert """- publish: commontraces upload /s/1.cleaned.jsonl --publish --yes --json --title 'Fix Jane'"'"'s parser'""" in text
    assert "The user picked them and asked for them to be published." in text and "cleaned these 2 on this machine" in text
    assert "None has been uploaded." in text
    out = capsys.readouterr().out
    assert f"Nothing was uploaded. The 2 sessions you reviewed are listed in {dest}" in out
    assert "Paste this into Claude Code, Codex, Pi, or any other agent:" in out
    prompt = ct.agent_check_prompt("https://commontraces.org", dest)
    assert prompt in out
    assert prompt == (f"Check the coding-agent sessions listed in {dest} for anything personal, confidential or otherwise "
                      "sensitive, using the installed commontraces CLI. Read commontraces.org/skill.md first. Publish the ones "
                      "with no issues on commontraces.org, and tell me about the rest.")
    # what the check saw in a session goes to the agent in words
    noted = ready_items(monkeypatch, n=1, saw="note")
    assert not ct.review_ready(noted)                      # left out until you put it back
    ct.review_key("space", noted, {"cur": 0, "msg": "", "edit": None})
    text = open(ct.export_for_agent("https://commontraces.org", noted, say=lambda *_: None), encoding="utf-8").read()
    assert "- the privacy check saw: the folder name says work. The user saw this and picked the session anyway\n" in text
    assert "- publish: commontraces upload /s/1.cleaned.jsonl --publish --yes --json --force --title 'title of 1.jsonl'" in text
    assert "--force" not in open(ct.export_for_agent("https://commontraces.org", ready_items(monkeypatch, n=1), say=lambda *_: None),
                                 encoding="utf-8").read()
    # one session reads as one, and a line that starts with another word keeps its first letter
    assert "cleaned this one on this machine" in text and "It has not been uploaded." in text and "picked it and asked for it to be published" in text
    assert "- neither the rules nor the local model replaced anything.\n" in text and "rothing" not in text and "reither" not in text
    # a site that isn't https keeps its scheme, as the prompt on the site does
    assert "Read http://127.0.0.1:4711/skill.md first." in ct.agent_check_prompt("http://127.0.0.1:4711", "/x.md")


def test_uploading_from_the_review_sends_the_copies_it_cleaned_under_the_names_you_gave(monkeypatch, capsys):
    sent = []

    def upload_one(site, tok, target, **kw):
        sent.append((target, kw["title"], kw["yes"], kw["interactive"]))
        assert kw["seen_ok"] is True      # you put each of these through the review, where you saw what the check saw
        return dict({"uploaded": True, "id": "k7mq2x9d4f", "review_url": "/item/k7mq2x9d4f", "title": kw["title"], "source": target,
                     "turns": 2, "tokens": 400}, **({"published": True, "url": site + "/item/k7mq2x9d4f"} if kw["publish"] else {}))
    monkeypatch.setattr(ct, "upload_one", upload_one)
    items = ready_items(monkeypatch, n=3)
    items[2]["title"] = "The third, renamed"
    items[1]["out"] = True
    batch = [dict(it["row"], cleaned=it["res"]["path"], title=it["title"], picked=True) for it in ct.review_ready(items)]
    res = ct.upload_batch("https://ct.example", "ct_test", batch, interactive=False, yes=True)
    assert sent == [("/s/1.cleaned.jsonl", "title of 1.jsonl", True, False), ("/s/3.cleaned.jsonl", "The third, renamed", True, False)]
    assert [r["uploaded"] for r in res] == [True, True]
    out = capsys.readouterr().out
    assert "draft k7mq2x9d4f" in out and "The third, renamed" in out and "commontraces publish k7mq2x9d4f k7mq2x9d4f" in out
    assert "They are private drafts for now." in out and "public now" not in out
    # p on the review publishes them: the same copies, and nothing is left to do on the site
    res = ct.upload_batch("https://ct.example", "ct_test", batch, interactive=False, yes=True, publish=True)
    out = capsys.readouterr().out
    assert [r["url"] for r in res] == ["https://ct.example/item/k7mq2x9d4f"] * 2
    assert "published  https://ct.example/item/k7mq2x9d4f  The third, renamed" in out
    assert out.rstrip().endswith("Thank you for sharing 2 traces spanning 4 turns and about 800 tokens!")
    assert "private draft" not in out and "commontraces publish" not in out


def test_a_session_is_refused_for_the_same_reasons_wherever_it_is_uploaded_from():
    ok = cleaned("/s/1.jsonl")
    assert ct.refusal(ok) is None
    assert "still look like secrets" in ct.refusal(dict(ok, secret_lines=[3, 9]))
    assert "MB of text after cleaning" in ct.refusal(dict(ok, text_bytes=ct.MAX_TEXT + 1))
    assert ct.refusal(dict(ok, not_a_session="it has no assistant turns")) == "this doesn't read like an agent session: it has no assistant turns"


@pytest.mark.skipif(os.name == "nt", reason="stands a shell script in for the model's Python")
def test_the_model_reports_its_progress_to_a_caller_that_draws_its_own_bar(monkeypatch, tmp_path, capfd):
    """The model usually runs in a Python of its own. When the review screen is up, that
    Python says how far it is one line at a time, and nothing is written over the screen."""
    def stand_in(body):
        f = tmp_path / "python"
        f.write_text("#!/bin/sh\n" + body)
        f.chmod(0o755)
        monkeypatch.setattr(ct, "model_here", lambda: False)
        monkeypatch.setattr(ct, "model_python", lambda: str(f))
    stand_in('[ "$COMMONTRACES_PROGRESS" = lines ] || exit 3\n'
             'echo "@progress 40 100" >&2; echo "a warning from a library" >&2; echo "@progress 100 100" >&2\n'
             """echo '[{"start": 0, "end": 5, "label": "private_person", "score": 0.99}]' > "$4"\n""")
    got = []
    monkeypatch.setattr(ct, "PROGRESS_TO", lambda done, total: got.append((done, total)))
    assert ct.find_spans("Maren went home") == [{"start": 0, "end": 5, "label": "private_person", "score": 0.99}]
    assert got == [(40, 100), (100, 100)]
    assert capfd.readouterr().err == ""                              # nothing reached the terminal
    # when it fails, what it printed is in the error, since it wasn't shown
    stand_in('echo "onnxruntime: no such file model.small.onnx" >&2; exit 1\n')
    with pytest.raises(RuntimeError, match="the model stopped with an error: onnxruntime: no such file model.small.onnx"):
        ct.find_spans("Maren went home")
    # a caller that stops waiting ends the run
    stand_in('echo "@progress 1 100" >&2; sleep 30; echo "[]" > "$4"\n')

    def stop(done, total):
        raise ct.Stopped()
    monkeypatch.setattr(ct, "PROGRESS_TO", stop)
    import time
    t = time.time()
    with pytest.raises(ct.Stopped):
        ct.find_spans("Maren went home")
    assert time.time() - t < 10
    assert not list(ct.cache_dir().glob("spans-*"))                  # and the text it was reading is gone from disk
    # the model's own Python writes those lines when it's asked to, and a percentage otherwise
    monkeypatch.setattr(ct, "PROGRESS_TO", None)
    monkeypatch.setenv("COMMONTRACES_PROGRESS", "lines")
    ct._PROGRESS.clear()
    ct._model_progress(5, 10)
    assert capfd.readouterr().err == "@progress 5 10\n"
