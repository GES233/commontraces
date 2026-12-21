"""The pass after the rules: gitleaks, fetched once and run on this machine. No test
fetches it. A small script stands in for it, and the real one is tried where it's installed."""
import base64, hashlib, io, json, os, shutil, subprocess, sys, tarfile
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import commontraces as ct

FAKE = "zq-plum-7781-fennel"  # no rule knows this shape: only the stand-in calls it a secret
STAND_IN = r"""#!PYTHON
import json, re, sys
text = sys.stdin.buffer.read().decode("utf-8")
out = []
for n, line in enumerate(text.split("\n"), 1):
    for m in re.finditer(r"zq-[a-z]+-\d{4}-[a-z]+", line):
        out.append({"RuleID": "stand-in", "Secret": m.group(0), "Match": m.group(0), "StartLine": n, "EndLine": n,
                    "StartColumn": m.start() + 1, "EndColumn": m.end()})
json.dump(out, sys.stdout)
"""
script = pytest.mark.skipif(os.name == "nt", reason="the stand-in is a script")


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    f = tmp_path / "bin" / "gitleaks"
    f.parent.mkdir()
    f.write_text(STAND_IN.replace("PYTHON", sys.executable))
    f.chmod(0o755)
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", str(f))
    return f


def session(tmp_path, typed=f"the staging box wants {FAKE} to let you in", command=f"./deploy --pass {FAKE}",
            tool_out=f"ok\nlogged in with {FAKE}\ndone", extra=None):
    """A Claude Code session with one Bash call."""
    rows = [{"type": "user", "sessionId": "s", "cwd": "/home/jane/oss/tool", "message": {"role": "user", "content": typed}},
            {"type": "assistant", "message": {"id": "m", "model": "claude-x", "role": "assistant", "content": [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": dict({"command": command}, **(extra or {}))}]}},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": tool_out}]}},
            {"type": "assistant", "message": {"id": "m2", "model": "claude-x", "role": "assistant", "content": [{"type": "text", "text": "Deployed."}]}}]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return f


@script
def test_what_gitleaks_finds_is_replaced_everywhere(tmp_path, stand_in):
    text, red, _harness = ct.prep(str(session(tmp_path)), False)
    assert FAKE not in text and text.count("[SECRET_1]") == 3  # typed, in the command, and in what the tool printed
    assert red.gitleaks == {"name": "gitleaks", "version": ct.GITLEAKS, "ran": True, "replaced": 1, "left": [], "rules": []}
    assert {"rule": "gitleaks", "kind": "secret", "label": "SECRET"} in red.findings
    assert red.map[FAKE] == "[SECRET_1]"


@script
def test_a_finding_names_the_row_of_the_trace(tmp_path, monkeypatch, stand_in):
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", "off")
    text, _red, _harness = ct.prep(str(session(tmp_path)), False)  # nothing took it out
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", str(stand_in))
    hits = ct.gitleaks_hits(text)
    rows = text.splitlines()
    assert {h["value"] for h in hits} == {FAKE} and {h["rule"] for h in hits} == {"stand-in"}
    # the tool's output holds it on its second line: the row is still the tool message's
    assert sorted(h["line"] for h in hits) == [i for i, row in enumerate(rows, 1) if FAKE in row] and len(hits) == 3
    assert ct.gitleaks_left(text) == hits


@script
def test_nothing_gitleaks_flags_is_dropped(tmp_path, stand_in):
    """gitleaks reads each piece of text after the name of its field. A finding that
    starts in that name is taken out from where the trace's own text begins. Only a
    finding that is nothing but placeholders is passed over: that secret is already gone."""
    stand_in.write_text(stand_in.read_text().replace(r'r"zq-[a-z]+-\d{4}-[a-z]+"', r'r"zq-[a-z]+-\d{4}-[a-z]+|command: \./deploy|\[USER_1\]"'))
    text, red, _harness = ct.prep(str(session(tmp_path, typed="look in /home/jane/oss/tool for it")), False)
    assert "./deploy" not in text and "[USER_1]" in text and FAKE not in text
    assert red.map["./deploy"].startswith("[SECRET_") and red.gitleaks["ran"] and red.gitleaks["left"] == []


@script
def test_what_cannot_be_replaced_safely_blocks_the_upload(tmp_path, stand_in):
    """A value under 6 characters isn't looked for everywhere: that would cut into
    ordinary words. It stays, the review says which row, and the session isn't uploaded."""
    stand_in.write_text(stand_in.read_text().replace(r'r"zq-[a-z]+-\d{4}-[a-z]+"', r'r"zq-[a-z]+-\d{4}-[a-z]+|\bqx7\b"'))
    f = session(tmp_path, command="./deploy --pass qx7")
    text, red, _harness = ct.prep(str(f), False)
    assert "--pass qx7" in text and FAKE not in text and red.gitleaks["replaced"] == 1
    row = next(i for i, line in enumerate(text.splitlines(), 1) if "qx7" in line)
    assert red.gitleaks["left"] == [row] and red.gitleaks["rules"] == ["stand-in"]
    assert ct.gitleaks_left(text) == [{"rule": "stand-in", "value": "qx7", "line": row, "replace": False}]
    r = ct.prepare(str(f), False, out=str(tmp_path / "s.cleaned.jsonl"))
    assert r["secret_lines"] == [row] and "still look like secrets to the rules or to gitleaks" in ct.refusal(r)
    # a password next to a name the rules already replaced is still a password
    stand_in.write_text(stand_in.read_text().replace(r"\bqx7\b", r"\[USER_1\]:[a-z0-9]+"))
    text, red, _harness = ct.prep(str(session(tmp_path, command="curl -u [USER_1]:hunter2zz https://example.org")), False)
    assert "hunter2zz" not in text and red.gitleaks["left"] == [] and "[USER_1]:hunter2zz" in red.map


@script
def test_the_cleaned_file_and_its_review_say_gitleaks_ran(tmp_path, stand_in):
    r = ct.prepare(str(session(tmp_path)), False, False, str(tmp_path / "out.cleaned.jsonl"))
    assert r["gitleaks"]["ran"] and r["gitleaks"]["replaced"] == 1 and r["secret_lines"] == [] and ct.refusal(r) is None
    with open(r["review"]) as f:
        review = json.load(f)
    assert review["gitleaks"] == r["gitleaks"] and FAKE not in json.dumps(review)
    assert "gitleaks" not in ct.replaced_words(r)  # nothing to say when it ran


@script
def test_a_file_cleaned_before_gitleaks_is_read_again_at_upload(tmp_path, monkeypatch, stand_in):
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", "off")
    made = ct.prepare(str(session(tmp_path)), False, False, str(tmp_path / "out.cleaned.jsonl"))
    assert made["gitleaks"] == {"name": "gitleaks", "version": ct.GITLEAKS, "ran": False, "why": "it's turned off (COMMONTRACES_GITLEAKS)"}
    assert made["secret_lines"] == [] and "gitleaks didn't run" in ct.replaced_words(made)
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", str(stand_in))
    r = ct.prepare(made["path"])
    assert r["secret_lines"] and "still look like secrets to the rules or to gitleaks" in ct.refusal(r)


def test_why_it_did_not_run(tmp_path, monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("nothing is fetched here")
    monkeypatch.setattr(ct.urllib.request, "urlopen", no_network)
    assert ct.gitleaks_ready() == (False, "it's turned off (COMMONTRACES_GITLEAKS)") and ct.gitleaks_bin() is None
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", str(tmp_path / "not-here"))
    assert ct.gitleaks_ready() == (False, "COMMONTRACES_GITLEAKS names a file that isn't there")
    monkeypatch.delenv("COMMONTRACES_GITLEAKS")
    monkeypatch.setenv("COMMONTRACES_OFFLINE", "1")
    ok, why = ct.gitleaks_ready()
    assert not ok and "COMMONTRACES_OFFLINE" in why and ct.gitleaks_left("anything") is None
    with pytest.raises(RuntimeError):
        ct.gitleaks_hits("anything")
    text, red, _harness = ct.prep(str(session(tmp_path)), False)
    assert FAKE in text and red.gitleaks["ran"] is False  # the rules still ran, and the session is still cleaned


def test_which_release_file_a_machine_gets(monkeypatch):
    import platform
    for system, cpu, want in (("linux", "x86_64", "linux_x64.tar.gz"), ("linux", "aarch64", "linux_arm64.tar.gz"),
                              ("darwin", "arm64", "darwin_arm64.tar.gz"), ("darwin", "x86_64", "darwin_x64.tar.gz"),
                              ("win32", "AMD64", "windows_x64.zip"), ("win32", "ARM64", "windows_arm64.zip"),
                              ("linux", "armv7l", "linux_armv7.tar.gz"), ("linux", "riscv64", None), ("freebsd14", "amd64", None)):
        monkeypatch.setattr(sys, "platform", system)
        monkeypatch.setattr(platform, "machine", lambda cpu=cpu: cpu)
        assert ct.gitleaks_asset() == want, (system, cpu)
    assert all(len(h) == 64 and set(h) <= set("0123456789abcdef") for h in ct.GITLEAKS_SHA256.values())


def release(body: bytes) -> bytes:
    """A release archive laid out as gitleaks' are: a licence, a readme and the program."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for name, data in (("LICENSE", b"MIT"), ("README.md", b"gitleaks"), ("gitleaks", body)):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


class Download:
    def __init__(self, data):
        self.data = data
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def read(self, n=-1):
        return self.data


@script
def test_it_is_fetched_once_and_checked_against_its_hash(tmp_path, monkeypatch):
    import platform
    monkeypatch.delenv("COMMONTRACES_GITLEAKS")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    data, asked = release(STAND_IN.replace("PYTHON", sys.executable).encode()), []

    def fetch(req, timeout=None):
        asked.append(req.full_url)
        return Download(data)
    monkeypatch.setattr(ct.urllib.request, "urlopen", fetch)

    # a download that isn't the release this cli names is thrown away
    ok, why = ct.gitleaks_ready()
    assert not ok and "checksum" in why and not ct.gitleaks_file().exists() and ct.gitleaks_bin() is None
    assert asked == [f"https://github.com/gitleaks/gitleaks/releases/download/v{ct.GITLEAKS}/gitleaks_{ct.GITLEAKS}_linux_x64.tar.gz"]
    assert ct.gitleaks_ready() == (False, why) and len(asked) == 1  # and it isn't tried again straight away
    with pytest.raises(RuntimeError, match="checksum"):
        ct.gitleaks_install()

    monkeypatch.setitem(ct.GITLEAKS_SHA256, "linux_x64.tar.gz", hashlib.sha256(data).hexdigest())
    (ct.gitleaks_file().parent / "failed").unlink()
    ct._GITLEAKS_TRIED.clear()
    assert ct.gitleaks_ready() == (True, "")
    exe = ct.gitleaks_file()
    assert exe.is_file() and os.access(exe, os.X_OK) and ct.gitleaks_bin() == str(exe)
    assert sorted(p.name for p in exe.parent.iterdir()) == ["gitleaks"]  # only the program is kept
    before = len(asked)
    text, red, _harness = ct.prep(str(session(tmp_path)), False)
    assert FAKE not in text and red.gitleaks["ran"] and len(asked) == before  # it's here now: nothing more is fetched


def test_the_command(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("COMMONTRACES_GITLEAKS")
    monkeypatch.setattr(sys, "argv", ["commontraces", "gitleaks", "--json"])
    assert ct.main() == 0
    assert json.loads(capsys.readouterr().out) == {"gitleaks": ct.GITLEAKS, "installed": False, "where": None, "off": False, "error": None}

    def no_network(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(ct.urllib.request, "urlopen", no_network)
    monkeypatch.setattr(sys, "argv", ["commontraces", "gitleaks", "install"])
    assert ct.main() == 1
    assert "It couldn't be installed" in capsys.readouterr().out


def real_gitleaks():
    exe = shutil.which("gitleaks")
    try:
        said = subprocess.run([exe, "version"], capture_output=True, text=True, timeout=20).stdout.strip() if exe else ""
    except (OSError, subprocess.SubprocessError):
        said = ""
    return exe if said.lstrip("v") == ct.GITLEAKS else None


@pytest.mark.skipif(not real_gitleaks(), reason="needs gitleaks " + ct.GITLEAKS + " on this machine")
def test_the_real_gitleaks_on_a_made_up_session(tmp_path, monkeypatch):
    """What the rules have no pattern for: a password after `curl -u`, written again
    in a sentence and in a variable, and a key packed in base64."""
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", real_gitleaks())
    password, token = "tr0ub4dor-battery-" + "staple-9431", "Zx8Kp2LmQ9vRt4" + "Wn7Yb3Jd6Hf"
    key = "sk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"  # the example key in Stripe's own docs, put together here
    packed = base64.b64encode(f'export STRIPE_SECRET="{key}"'.encode()).decode()
    f = session(tmp_path, typed=f"deploy it: curl -s -u 'deploy:{password}' https://example.org/api and the preview password is {password}",
                command=f"export FOUNDRY_PASSWORDS=deploy:{password} && ./run", tool_out=f"ok\nencoded: {packed}\ndone # gitleaks:allow",
                extra={"token": token})
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", "off")
    before, _red, _harness = ct.prep(str(f), False)
    assert password in before and packed in before and token not in before  # the rules know a value given to `token`
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", real_gitleaks())
    text, red, _harness = ct.prep(str(f), False)
    assert password not in text and token not in text and packed not in text
    assert "curl -s -u 'deploy:[SECRET_" in text and "https://example.org/api" in text and "./run" in text
    assert red.gitleaks["ran"] and red.gitleaks["replaced"] == 2 and red.gitleaks["left"] == []
    assert ct.gitleaks_left(text) == []
