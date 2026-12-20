"""The second cleaning pass (a model on this machine), the file it leaves for a
person or their agent to check, and the commands that go with it."""
import json, os, stat, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COMMONTRACES_OFFLINE", "1")
    monkeypatch.delenv("COMMONTRACES_PII_MODEL", raising=False)
    ct._MEMO.clear()


def session(tmp_path, typed="Ask Maren Halvorsen at 41 Tolliver Lane, Duluth.", tool_out="Bash says Wen Oduya and Northfold Logistics"):
    """A Claude Code session with one Bash call."""
    rows = [{"type": "user", "sessionId": "s", "cwd": "/home/jane/oss/tool", "message": {"role": "user", "content": typed}},
            {"type": "assistant", "message": {"id": "m", "model": "claude-x", "role": "assistant", "content": [
                {"type": "text", "text": "Looking."}, {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": tool_out}]}}]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return str(f)


def a_model(monkeypatch, tags):
    """Stand in for the model: tag every place each string appears. tags: {string: (label, score)}."""
    def spans(text):
        out = []
        for word, (label, score) in tags.items():
            at = text.find(word)
            while at >= 0:
                out.append({"start": at, "end": at + len(word), "label": label, "score": score})
                at = text.find(word, at + 1)
        return sorted(out, key=lambda s: s["start"])
    monkeypatch.setattr(ct, "model_ready", lambda: True)
    monkeypatch.setattr(ct, "find_spans", spans)


def test_the_model_runs_after_the_rules_and_says_what_it_left(tmp_path, monkeypatch):
    a_model(monkeypatch, {"Maren Halvorsen": ("private_person", 0.99),
                          'Duluth."': ("private_address", 0.97),      # the tag ran over the end of the string
                          "Bash": ("private_person", 0.95),           # a tool's name
                          "Wen Oduya": ("private_person", 0.6)})      # not sure enough
    r = ct.prepare(session(tmp_path), out=str(tmp_path / "s.cleaned.jsonl"))
    msgs = [json.loads(x)["message"] for x in open(r["path"]).read().splitlines()[1:]]
    assert msgs[0]["content"] == "Ask [PERSON_1] at 41 Tolliver Lane, [ADDRESS_1]."
    assert msgs[1]["toolCalls"][0]["function"]["name"] == "Bash" and msgs[2]["content"].startswith("Bash says Wen Oduya")
    assert r["model"]["ran"] and r["model"]["replaced"] == 2 and r["cleaned_by"] == "openai/privacy-filter"
    assert [(u["text"], u["label"], u["score"], u["line"]) for u in r["model"]["unsure"]] == [("Wen Oduya", "PERSON", 0.6, 4)]

    review = json.load(open(r["review"]))
    assert r["review"] == str(tmp_path / "s.review.json") and stat.S_IMODE(os.stat(r["review"]).st_mode) == 0o600
    assert review["model"] == {"name": "openai/privacy-filter", "ran": True, "replaced": 2}
    assert review["unsure"][0]["text"] == "Wen Oduya" and "under the 0.85" in review["unsure"][0]["why"]
    assert {x["placeholder"] for x in review["replaced"]} == {"[PERSON_1]", "[ADDRESS_1]"}
    assert "Maren" not in json.dumps(review) and "Duluth" not in json.dumps(review)   # what was taken out isn't written down again

    # The cleaned file is uploaded as it stands: the model isn't run again, and the upload still knows which one cleaned it.
    monkeypatch.setattr(ct, "find_spans", lambda text: pytest.fail("ran again"))
    again = ct.prepare(r["path"])
    assert again["model"] is None and again["cleaned_by"] == "openai/privacy-filter" and again["review"] == r["review"]


def test_without_the_model_it_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(ct, "model_ready", lambda: False)
    r = ct.prepare(session(tmp_path), out=str(tmp_path / "s.cleaned.jsonl"))
    assert r["model"]["ran"] is False and "commontraces model install" in r["model"]["why"] and r["cleaned_by"] is None
    assert json.load(open(r["review"]))["model"]["ran"] is False
    with pytest.raises(SystemExit, match="couldn't run"):       # --model: it has to
        ct.prepare(session(tmp_path), True, out=str(tmp_path / "t.cleaned.jsonl"))
    monkeypatch.setattr(ct, "model_ready", lambda: pytest.fail("asked"))
    assert ct.prepare(session(tmp_path), False, out=str(tmp_path / "u.cleaned.jsonl"))["model"]["ran"] is False   # --no-model


def test_redact_takes_text_out_of_a_cleaned_file(tmp_path, monkeypatch, capsys):
    a_model(monkeypatch, {"Maren Halvorsen": ("private_person", 0.99)})
    r = ct.prepare(session(tmp_path), out=str(tmp_path / "s.cleaned.jsonl"))
    assert ct.main(["redact", r["path"], "Wen Oduya", "Northfold Logistics", "nobody here", 'a"b', "--as", "person", "--json"]) == 0
    done = json.loads(capsys.readouterr().out)["replaced"]
    assert done["Wen Oduya"] == 1 and done["Northfold Logistics"] == 1 and done["nobody here"] == 0 and "quote" in done['a"b']
    msgs = [json.loads(x)["message"] for x in open(r["path"]).read().splitlines()[1:]]
    assert msgs[2]["content"] == "Bash says [PERSON_2] and [PERSON_3]"       # numbered on from the one already there
    assert ct.prepare(r["path"])["text"].count("[PERSON_3]") == 1             # and the edit is what gets uploaded
    with pytest.raises(SystemExit):
        ct.main(["redact", session(tmp_path), "x"])                           # only a cleaned file


def test_uploads_are_written_down_on_this_machine(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ct, "model_ready", lambda: False)
    monkeypatch.setattr(ct, "upload_draft", lambda site, tok, content, title, notes="", outcome="unsure", privacy=None, anonymous=False:
                        {"id": 7, "review_url": f"{site}/item/7"})
    res = ct.upload_one("http://site", "tok", session(tmp_path, "please fix the build", "ok"), title="Fix the build", yes=True,
                        interactive=False, out=lambda *_: None)
    assert res["uploaded"] and res["model"] is None and "install" in res["model_skipped"]
    assert ct.main(["log", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1 and rows[0]["draft"] == 7 and rows[0]["title"] == "Fix the build" and rows[0]["url"] == "http://site/item/7"


def test_another_model_is_a_setting(monkeypatch, capsys):
    assert ct.pii_model() == "openai/privacy-filter"
    assert ct.main(["model", "use", "someone/their-model"]) == 0 and ct.pii_model() == "someone/their-model"
    monkeypatch.setenv("COMMONTRACES_PII_MODEL", "/a/folder")
    assert ct.pii_model() == "/a/folder"
    monkeypatch.delenv("COMMONTRACES_PII_MODEL")
    assert ct.main(["model", "use", "default"]) == 0 and ct.pii_model() == "openai/privacy-filter"
    monkeypatch.setattr(ct, "model_here", lambda: False)
    capsys.readouterr()
    assert ct.main(["model", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"model": "openai/privacy-filter", "installed": False, "where": None}
    # a model with labels of its own still gets sensible placeholders
    assert [ct.placeholder_label(x) for x in ("private_person", "EMAIL_ADDRESS", "ip_address", "USERNAME", "ORG", "street_address",
                                               "API_KEY", "date_of_birth", "DATE", "weird thing")] == [
        "PERSON", "EMAIL", "IP", "USER", "COMPANY", "ADDRESS", "SECRET", "BIRTHDATE", "DATE", "WEIRD_THING"]


def test_the_model_process_reads_a_file_and_writes_its_tags(tmp_path, monkeypatch):
    text = "Thanks, Maren."
    monkeypatch.setattr(ct, "_CLF", lambda part: [{"entity": "S-private_person", "index": 3, "score": 0.9, "start": 7, "end": 13}])
    (tmp_path / "in.txt").write_text(text)
    assert ct.main(["_spans", str(tmp_path / "in.txt"), str(tmp_path / "out.json")]) == 0
    assert [(text[s["start"]:s["end"]], s["label"]) for s in json.load(open(tmp_path / "out.json"))] == [("Maren", "private_person")]
