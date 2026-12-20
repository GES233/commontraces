import importlib.util, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import commontraces as ct

spec = importlib.util.spec_from_file_location("flag_review", os.path.join(os.path.dirname(__file__), "..", "..", "eval", "flag_review.py"))
fr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fr)


def test_page_data_shows_what_the_cli_would_replace(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMONTRACES_PII_MODEL", "openai/privacy-filter")   # the tags below are a torch model's
    rows = [{"type": "user", "sessionId": "s", "uuid": "u1", "message": {"role": "user", "content": 'Ask "Maren Halvorsen" first.\nMaren Halvorsen signs off on 2026-01-05. Marenda does not. A user, error.'}},
            {"type": "assistant", "sessionId": "s", "uuid": "u2", "message": {"role": "assistant", "model": "m-1", "content": [
                {"type": "text", "text": "Done. Northfold Logistics has it."},
                {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": "notes.md", "content": "Owner:\nMaren Halvorsen\n"}}]}}]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    def clf(doc):  # tags the first name, a date, the word user, a company and, weakly, Done
        assert '"role"' not in doc and "m-1" not in doc                 # the model is given text, not the file
        out = []
        for word, label, score in (("Maren Halvorsen", "private_person", 0.97), ("2026-01-05", "private_date", 0.99),
                                   ("A user", "private_person", 0.91), ("Done", "private_person", 0.4),
                                   ("Northfold Logistics", "ORG", 0.99)):   # a label another model has: listed, never replaced
            a = doc.find(word)
            if a >= 0 and not (word == "Maren Halvorsen" and "Owner" in doc):
                out.append({"entity": "S-" + label, "index": a, "score": score, "start": a, "end": a + len(word)})
        return sorted(out, key=lambda t: t["start"])
    monkeypatch.setattr(ct, "_CLF", clf)
    monkeypatch.setattr(ct, "model_here", lambda: True)
    monkeypatch.setenv("COMMONTRACES_PII_CUTOFF", "0.5")
    d = fr.analyse(str(p), say=lambda *a, **k: None)
    vals = {v["v"]: v for v in d["values"]}
    assert d["cutoff"] == 0.5                                           # the cli's own cut-off, which is a setting
    assert vals["2026-01-05"]["skip"] and not vals["Maren Halvorsen"]["skip"] and not vals["A user"]["skip"]
    assert "company" in vals["Northfold Logistics"]["skip"]             # the cli's own reason for leaving it in
    assert [(s["role"], [f["k"] for f in s["fields"]]) for s in d["steps"]] == [
        ("user", [""]), ("assistant", ["", "call to Write, file_path", "call to Write, content"])]
    fields = [f for s in d["steps"] for f in s["fields"]]
    assert fields[3]["t"] == "Owner:\nMaren Halvorsen\n"                # shown decoded, the way the model read it
    seen = [(f["t"][a:b], d["values"][i]["v"]) for f in fields for a, b, i, _score in f["m"]]
    assert seen == [("Maren Halvorsen", "Maren Halvorsen"), ("2026-01-05", "2026-01-05"), ("A user", "A user"), ("Done", "Done"),
                    ("Northfold Logistics", "Northfold Logistics")]
    again = [(f["k"], f["t"][a:b]) for f in fields for a, b, i in f["o"]]
    assert again == [("", "Maren Halvorsen"), ("", "Maren Halvorsen"), ("", "A user"), ("", "Done"),   # Done only under a lower cut-off
                     ("call to Write, content", "Maren Halvorsen")]
    # and the cli replaces exactly those places, and leaves the role alone
    text, _red, _h = ct.prep(str(p), False)
    out = ct.Redactor().apply_values(text, ct.model_values(text), "privacy-filter")
    assert out.count("[PERSON_1]") == 3 and out.count("[PERSON_2]") == 1 and "Marenda" in out and '"role": "user"' in out
    assert "Northfold Logistics" in out and "Done." in out
    html = fr.page(d)
    assert "</script>" not in html.split("const D = ")[1].split(";\nconst V")[0] and "Maren Halvorsen" in html
