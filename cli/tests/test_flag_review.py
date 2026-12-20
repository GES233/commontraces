import importlib.util, json, os, sys
import commontraces as ct

spec = importlib.util.spec_from_file_location("flag_review", os.path.join(os.path.dirname(__file__), "..", "..", "eval", "flag_review.py"))
fr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fr)


def test_string_places_survive_escapes():
    row = {"type": "message", "message": {"role": "user", "content": 'say "hi"\n\tto Zoë — 你好 \\ done', "n": 3, "ok": True, "x": None, "l": ["a", {"b": "c"}]}}
    enc, strings = fr.encode(row)
    assert enc == json.dumps(row, ensure_ascii=False)
    for a, b, _where, value in strings:
        assert json.loads('"' + enc[a:b] + '"') == value
        at = fr.decoded_offsets(value)
        assert len(at) == b - a + 1 and at[-1] == len(value)
    content = next(s for s in strings if s[2] == ("message", "content"))
    at = fr.decoded_offsets(content[3])
    i = enc.index("Zoë") - content[0]
    assert content[3][at[i]:at[i + 3]] == "Zoë"


def test_page_data_shows_what_the_cli_would_replace(tmp_path, monkeypatch):
    rows = [{"type": "user", "sessionId": "s", "uuid": "u1", "message": {"role": "user", "content": 'Ask "Maren Halvorsen" first.\nMaren Halvorsen signs off on 2026-01-05. Marenda does not.'}},
            {"type": "assistant", "sessionId": "s", "uuid": "u2", "message": {"role": "assistant", "model": "m-1", "content": [
                {"type": "text", "text": "Done."},
                {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": "notes.md", "content": "Owner:\nMaren Halvorsen\n"}}]}}]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    def fake_spans(text, chunk=6000, progress=None):  # the model sees the first name, a date and the role
        out = []
        for word, label, score in (("Maren Halvorsen", "private_person", 0.97), ("2026-01-05", "private_date", 0.99),
                                   ("user", "private_person", 0.91), ("Done", "private_person", 0.4)):
            a = text.index(word)
            out.append({"start": a, "end": a + len(word), "label": label, "score": score})
        return sorted(out, key=lambda s: s["start"])
    monkeypatch.setattr(ct, "model_spans", fake_spans)
    d = fr.analyse(str(p), say=lambda *a, **k: None)
    vals = {v["v"]: v for v in d["values"]}
    assert vals["2026-01-05"]["skip"] and not vals["Maren Halvorsen"]["skip"]
    assert vals["user"]["out"] == 1 and vals["user"]["struct"] == 1     # the role: tagged outside any text, replaced in the structure
    fields = [f for s in d["steps"] for f in s["fields"]]
    seen = [(f["t"][a:b], d["values"][i]["v"]) for f in fields for a, b, i, _score in f["m"]]
    assert seen == [("Maren Halvorsen", "Maren Halvorsen"), ("2026-01-05", "2026-01-05"), ("Done", "Done")]
    again = [(f["k"], f["t"][a:b]) for f in fields for a, b, i in f["o"] if d["values"][i]["v"] == "Maren Halvorsen"]
    assert again == [("content", "Maren Halvorsen"), ("content", "Maren Halvorsen"), ("toolCalls.0.function.arguments", "Maren Halvorsen")]
    # and the cli replaces exactly those places
    text, _red, _h = ct.prep(str(p), False)
    out = ct.Redactor().apply_values(text, [("Maren Halvorsen", "PERSON")], "privacy-filter")
    assert out.count("[PERSON_1]") == 3 and "Marenda" in out
    html = fr.page(d)
    assert "</script>" not in html.split("const D = ")[1].split(";\nconst V")[0] and "Maren Halvorsen" in html
