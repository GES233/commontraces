"""Cursor, OpenCode and Goose keep sessions in SQLite. These build small
databases with the tables and JSON each one writes (taken from their source)
and check the conversion."""
import json, os, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct


def make(tmp_path, name, sql, rows):
    p = str(tmp_path / name)
    db = sqlite3.connect(p)
    db.executescript(sql)
    for q, args in rows:
        db.execute(q, args)
    db.commit(); db.close()
    return p


def roles(msgs):
    return [m["role"] for m in msgs]


def test_opencode_v1(tmp_path):
    p = make(tmp_path, "opencode.db", """
      create table session (id text primary key, parent_id text, title text, time_updated integer, directory text);
      create table message (id text primary key, session_id text, time_created integer, time_updated integer, data text);
      create table part (id text primary key, message_id text, session_id text, time_created integer, time_updated integer, data text);
    """, [
        ("insert into session values (?,?,?,?,?)", ("ses_1", None, "Fix tests", 1766100000000, "/home/jane/p")),
        ("insert into session values (?,?,?,?,?)", ("ses_2", "ses_1", "sub", 1766100000000, "/home/jane/p")),
        ("insert into message values (?,?,?,?,?)", ("msg_1", "ses_1", 1, 1, json.dumps({"role": "user"}))),
        ("insert into message values (?,?,?,?,?)", ("msg_2", "ses_1", 2, 2, json.dumps({"role": "assistant", "modelID": "claude-x"}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_1", "msg_1", "ses_1", 1, 1, json.dumps({"type": "text", "text": "fix the bug"}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_2", "msg_2", "ses_1", 2, 2, json.dumps({"type": "step-start"}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_3", "msg_2", "ses_1", 2, 2, json.dumps({"type": "reasoning", "text": "look first"}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_4", "msg_2", "ses_1", 2, 2, json.dumps(
            {"type": "tool", "callID": "c1", "tool": "bash", "state": {"status": "completed", "input": {"command": "ls"}, "output": "a.py"}}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_5", "msg_2", "ses_1", 2, 2, json.dumps({"type": "step-start"}))),
        ("insert into part values (?,?,?,?,?,?)", ("prt_6", "msg_2", "ses_1", 2, 2, json.dumps({"type": "text", "text": "done"}))),
    ])
    assert ct.sqlite_harness(p) == "opencode"
    assert [s[1] for s in ct.opencode_sessions(p)] == ["ses_1"]
    assert {s[1] for s in ct.opencode_sessions(p, True)} == {"ses_1"}  # the subagent session has no parts
    h, model, msgs, title = ct.from_sqlite(p + "#ses_1")
    assert (h, model, title) == ("opencode", "claude-x", "Fix tests")
    assert roles(msgs) == ["user", "assistant", "tool", "assistant"]
    assert msgs[1]["reasoningContent"] == "look first"
    assert json.loads(msgs[1]["toolCalls"][0]["function"]["arguments"]) == {"command": "ls"}
    assert msgs[2] == {"role": "tool", "content": "a.py", "toolCallId": "c1"}
    assert msgs[3]["content"] == "done"
    sts = ct.to_sts(h, model, msgs)
    assert "/home/jane" not in sts
    assert ct.detect_and_convert(sts)[2] == msgs  # the site reads it back the same


def test_opencode_v2(tmp_path):
    p = make(tmp_path, "opencode.db", """
      create table session_v2 (id text primary key, parent_id text, title text, time_updated integer, directory text);
      create table session_message (id text primary key, session_id text, type text, seq integer, time_created integer, time_updated integer, data text);
      create table session_part (message_id text, session_id text, ordinal integer, type text, call_id text, time_created integer, time_updated integer, data text);
    """, [
        ("insert into session_v2 values (?,?,?,?,?)", ("ses_a", None, "Add a flag", 1766100000000, "/x")),
        ("insert into session_message values (?,?,?,?,?,?,?)", ("msg_1", "ses_a", "user", 1, 1, 1, json.dumps({"text": "add --dry-run", "time": {"created": 1}}))),
        ("insert into session_message values (?,?,?,?,?,?,?)", ("msg_2", "ses_a", "agent-switched", 2, 1, 1, json.dumps({"agent": "build"}))),
        ("insert into session_message values (?,?,?,?,?,?,?)", ("msg_3", "ses_a", "assistant", 3, 1, 1, json.dumps({
            "agent": "build", "model": {"id": "gpt-x", "providerID": "openai"}, "content": [
                {"type": "reasoning", "text": "check cli"},
                {"type": "tool", "id": "call_1", "name": "read", "state": {"status": "completed", "input": {"path": "cli.py"},
                                                                         "content": [{"type": "text", "text": "def main(): ..."}]}},
                {"type": "tool", "id": "call_2", "name": "bash", "state": {"status": "error", "input": {"command": "pytest"},
                                                                         "error": {"type": "x", "message": "exit 1"}}}]}))),
        ("insert into session_message values (?,?,?,?,?,?,?)", ("msg_4", "ses_a", "assistant", 4, 1, 1, json.dumps({
            "agent": "build", "model": {"id": "gpt-x", "providerID": "openai"}}))),
        ("insert into session_part values (?,?,?,?,?,?,?,?)", ("msg_4", "ses_a", 0, "text", None, 1, 1, json.dumps({"type": "text", "text": "Added it."}))),
    ])
    h, model, msgs, title = ct.from_sqlite(p)  # one session: no id needed
    assert (h, model, title) == ("opencode", "gpt-x", "Add a flag")
    assert roles(msgs) == ["user", "assistant", "tool", "tool", "assistant"]
    assert msgs[2]["content"] == "def main(): ..." and msgs[3]["content"] == "Error: exit 1"
    assert msgs[4]["content"] == "Added it."


def test_goose(tmp_path):
    p = make(tmp_path, "sessions.db", """
      create table sessions (id text primary key, name text, session_type text, working_dir text, updated_at timestamp, model_config_json text);
      create table messages (id integer primary key autoincrement, message_id text, session_id text, role text, content_json text,
                             created_timestamp integer, metadata_json text);
    """, [
        ("insert into sessions values (?,?,?,?,?,?)", ("20261219_1", "Rename files", "user", "/home/jane", "2026-12-19 10:00:00", json.dumps({"model_name": "gpt-y"}))),
        ("insert into sessions values (?,?,?,?,?,?)", ("20261219_2", "helper", "sub_agent", "/home/jane", "2026-12-19 10:00:00", "{}")),
        ("insert into messages (session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?)",
         ("20261219_1", "user", json.dumps([{"type": "text", "text": "rename *.txt to *.md"}]), 1, json.dumps({"userVisible": True, "agentVisible": True}))),
        ("insert into messages (session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?)",
         ("20261219_1", "assistant", json.dumps([{"type": "thinking", "thinking": "use mv", "signature": "s"}, {"type": "text", "text": "Renaming."},
                                                {"type": "toolRequest", "id": "t1", "toolCall": {"status": "success", "value": {"name": "developer__shell", "arguments": {"command": "mv a.txt a.md"}}}}]),
          2, json.dumps({"userVisible": True, "agentVisible": True}))),
        ("insert into messages (session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?)",
         ("20261219_1", "user", json.dumps([{"type": "toolResponse", "id": "t1", "toolResult": {"status": "success", "value": {"content": [{"type": "text", "text": "ok"}], "isError": False}}}]),
          3, json.dumps({"userVisible": False, "agentVisible": True}))),
        ("insert into messages (session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?)",
         ("20261219_1", "assistant", json.dumps([{"type": "text", "text": "Shown in the app only"}]), 4, json.dumps({"userVisible": True, "agentVisible": False}))),
        ("insert into messages (session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?)",
         ("20261219_2", "user", json.dumps([{"type": "text", "text": "x"}]), 1, "{}")),
    ])
    assert ct.sqlite_harness(p) == "goose"
    assert [s[1] for s in ct.goose_sessions(p)] == ["20261219_1"]
    h, model, msgs, title = ct.from_sqlite(p + "#20261219_1")
    assert (h, model, title) == ("goose", "gpt-y", "Rename files")
    assert roles(msgs) == ["user", "assistant", "tool"]
    assert msgs[1]["reasoningContent"] == "use mv" and msgs[1]["toolCalls"][0]["function"]["name"] == "developer__shell"
    assert msgs[2] == {"role": "tool", "content": "ok", "toolCallId": "t1"}


def test_cursor(tmp_path):
    cd = {"composerId": "c1", "name": "Fix login", "lastUpdatedAt": 1766100000000, "modelConfig": {"modelName": "claude-z"},
          "fullConversationHeadersOnly": [{"bubbleId": b, "type": t} for b, t in [("b1", 1), ("b2", 2), ("b3", 2), ("b4", 2)]]}
    bubbles = {
        "b1": {"bubbleId": "b1", "type": 1, "text": "login fails"},
        "b2": {"bubbleId": "b2", "type": 2, "text": "", "thinking": {"text": "check auth.ts"}},
        "b3": {"bubbleId": "b3", "type": 2, "text": "Reading it.", "toolFormerData": {
            "name": "read_file", "toolCallId": "tc1", "rawArgs": json.dumps({"target_file": "auth.ts"}), "status": "completed",
            "result": json.dumps({"contents": "export function login() {}"})}},
        "b4": {"bubbleId": "b4", "type": 2, "text": "The token isn't saved.", "modelInfo": {"modelName": "claude-z"}},
    }
    rows = [("insert into cursorDiskKV values (?,?)", ("composerData:c1", json.dumps(cd)))]
    rows += [("insert into cursorDiskKV values (?,?)", (f"bubbleId:c1:{k}", json.dumps(v))) for k, v in bubbles.items()]
    rows += [("insert into cursorDiskKV values (?,?)", ("composerData:c2", json.dumps({"name": "empty", "fullConversationHeadersOnly": []})))]
    p = make(tmp_path, "state.vscdb", "create table cursorDiskKV (key text unique on conflict replace, value blob); create table ItemTable (key text, value blob);", rows)
    assert ct.sqlite_harness(p) == "cursor"
    assert [s[1] for s in ct.cursor_sessions(p)] == ["c1"]
    h, model, msgs, title = ct.from_sqlite(p + "#c1")
    assert (h, model, title) == ("cursor", "claude-z", "Fix login")
    assert roles(msgs) == ["user", "assistant", "tool", "assistant"]
    assert msgs[1]["reasoningContent"] == "check auth.ts" and msgs[1]["content"] == "Reading it."
    assert msgs[2]["content"] == "export function login() {}"
    assert msgs[3]["content"] == "The token isn't saved."


def _pb(field, value):
    def v(n):
        out = b""
        while True:
            b, n = n & 0x7F, n >> 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out
    if isinstance(value, int):
        return v(field << 3) + v(value)
    return v(field << 3 | 2) + v(len(value)) + value


def test_cursor_cli(tmp_path):
    import hashlib
    msgs = [
        {"role": "system", "content": "You are an agent. OS linux, home /home/jane"},
        {"role": "user", "content": [{"type": "text", "text": "<user_info>OS: linux</user_info>\n<user_query>\nadd a README\n</user_query>"}]},
        {"role": "assistant", "content": [{"type": "reasoning", "text": "write it"},
                                          {"type": "tool-call", "toolCallId": "x1", "toolName": "edit_file", "args": {"path": "README.md"}}]},
        {"role": "tool", "content": [{"type": "tool-result", "toolCallId": "x1", "toolName": "edit_file", "result": "ok"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Added README.md."}]},
    ]
    blobs, ids = [], []
    for m in msgs:
        data = json.dumps(m).encode()
        h = hashlib.sha256(data).digest()
        blobs.append((h.hex(), data)); ids.append(h)
    root = b"".join(_pb(1, h) for h in ids) + _pb(26, 1766100000)
    meta = json.dumps({"agentId": "a1", "name": "Readme", "lastUsedModel": "gpt-z", "latestRootBlobId": "r"}).encode().hex()
    rows = [("insert into meta values (?,?)", ("0", meta))]
    rows += [("insert into blobs values (?,?)", (i, d)) for i, d in blobs]
    rows += [("insert into blobs values (?,?)", ("r", root))]
    d = tmp_path / "chats" / "abc" / "a1"
    d.mkdir(parents=True)
    p = make(d, "store.db", "create table meta (key text primary key, value text); create table blobs (id text primary key, data blob);", rows)
    assert ct.sqlite_harness(p) == "cursor-cli"
    h, model, out, title = ct.from_sqlite(p)
    assert (h, model, title) == ("cursor-cli", "gpt-z", "Readme")
    assert roles(out) == ["user", "assistant", "tool", "assistant"]
    assert out[0]["content"] == "add a README"
    assert out[2] == {"role": "tool", "content": "ok", "toolCallId": "x1"}


def test_prep_and_list(tmp_path, monkeypatch):
    test_goose(tmp_path)
    p = str(tmp_path / "sessions.db")
    monkeypatch.setitem(ct.SQLITE_SOURCES, "goose", [p])
    for k in ("cursor", "cursor-cli", "opencode", "antigravity"):
        monkeypatch.setitem(ct.SQLITE_SOURCES, k, [])
    monkeypatch.setattr(ct, "SOURCES", {})
    found = ct.discover()
    assert [(h, ref) for h, ref, _ in found] == [("goose", p + "#20261219_1")]
    out, red, harness = ct.prep(found[0][1], False)
    assert harness == "goose" and "rename *.txt" in out and "/home/jane" not in out
