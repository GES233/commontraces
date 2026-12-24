"""pi's session files: a tree of rows, with summaries where the context was compacted."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import commontraces as ct  # noqa: E402

HEAD = {"type": "session", "version": 3, "id": "x", "cwd": "/w"}


def row(i, parent, role, text):
    return {"type": "message", "id": i, "parentId": parent, "message": {"role": role, "content": [{"type": "text", "text": text}]}}


def said(rows):
    harness, _, msgs = ct.detect_and_convert("\n".join(json.dumps(r) for r in rows))
    assert harness == "pi"
    return [(m["role"], m["content"]) for m in msgs]


def test_a_compaction_is_kept_where_it_happened():
    rows = [HEAD, row("a", None, "user", "build it"), row("b", "a", "assistant", "built"),
            {"type": "compaction", "id": "c", "parentId": "b", "summary": "They built it. Mail jane@corp.example", "firstKeptEntryId": "b", "tokensBefore": 9},
            row("d", "c", "user", "now test it"), row("e", "d", "assistant", "tested")]
    out = said(rows)
    assert [r for r, _ in out] == ["user", "assistant", "user", "user", "assistant"]   # nothing before it is lost
    assert out[2][1] == ("The conversation history before this point was compacted into the following summary:\n\n"
                         "<summary>\nThey built it. Mail jane@corp.example\n</summary>")
    rows[3]["summary"] = ""
    assert len(said(rows)) == 4


def test_only_the_final_branch_is_the_conversation():
    rows = [HEAD, row("a", None, "user", "build it"), row("b", "a", "assistant", "try one"),
            row("c", "b", "user", "abandoned"), row("d", "c", "assistant", "abandoned too"),
            {"type": "branch_summary", "id": "e", "parentId": "b", "fromId": "d", "summary": "One way didn't work."},
            row("f", "e", "user", "try two"), {"type": "model_change", "id": "g", "parentId": "f", "modelId": "m"},
            row("h", "g", "assistant", "done"), {"type": "label", "id": "i", "parentId": "h", "targetId": "a", "label": "start"}]
    out = said(rows)
    assert [t for _, t in out][:2] == ["build it", "try one"] and [t for _, t in out][3:] == ["try two", "done"]
    assert out[2][0] == "user" and "came back from" in out[2][1] and "One way didn't work." in out[2][1]
    # going back to the first branch and on from there makes that one the conversation
    assert [t for _, t in said(rows + [row("j", "d", "user", "back here")])] == ["build it", "try one", "abandoned", "abandoned too", "back here"]


def test_files_without_a_tree_are_read_whole():
    old = [{k: v for k, v in r.items() if k not in ("id", "parentId")} for r in (row("a", None, "user", "one"), row("b", "a", "assistant", "two"))]
    assert [t for _, t in said([HEAD] + old)] == ["one", "two"]
    # a row that names itself as the one before it doesn't hang the cli
    assert [t for _, t in said([HEAD, row("a", "b", "user", "one"), row("b", "a", "assistant", "two")])] == ["one", "two"]
    # what was converted once reads back the same, so the site sees the same trace
    msgs = ct.detect_and_convert("\n".join(json.dumps(r) for r in [HEAD, row("a", None, "user", "one"), row("b", "a", "assistant", "two")]))[2]
    assert ct.msgs_sha(ct.detect_and_convert(ct.to_sts("pi", None, msgs, "t"))[2]) == ct.msgs_sha(msgs)
