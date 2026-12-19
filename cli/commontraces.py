#!/usr/bin/env python3
"""commontraces: find your agent traces, scrub them on your own machine, and share them.

  commontraces list                         sessions found on this machine
  commontraces prep 3                       scrub + convert session 3 from `list`
  commontraces prep path/to/session.jsonl   ...or any session file
  commontraces publish 3f2a.cleaned.jsonl --title "Fix flaky test"

Nothing leaves your machine until `publish`, and that only saves a private
draft you review on the site. Stdlib only. `--model` also needs
`pip install transformers torch` and runs openai/privacy-filter on your CPU.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import secrets as _secrets
import sys
import urllib.error
import urllib.request

__version__ = "0.1.0"

# ---------------------------------------------------------------------------
# Redaction rules. The server serves these as /rules.json and the browser
# compiles the same patterns, so keep them JS-compatible: no inline flags,
# no possessive quantifiers, no (?P<name>) groups.
# kind "secret" is enforced on the server (uploads that still match are
# refused); kind "pii" is redacted on the device and shown for review.
# ---------------------------------------------------------------------------

RULES = [
    {"id": "private_key", "kind": "secret", "label": "PRIVATE_KEY",
     "pattern": r"-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY( BLOCK)?-----"},
    {"id": "aws_access_key", "kind": "secret", "label": "AWS_KEY",
     "pattern": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"},
    {"id": "anthropic_key", "kind": "secret", "label": "API_KEY",
     "pattern": r"\bsk-ant-[A-Za-z0-9_\-]{20,}"},
    {"id": "openai_key", "kind": "secret", "label": "API_KEY",
     "pattern": r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{32,}"},
    {"id": "github_token", "kind": "secret", "label": "GITHUB_TOKEN",
     "pattern": r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"},
    {"id": "gitlab_token", "kind": "secret", "label": "API_KEY",
     "pattern": r"\bglpat-[A-Za-z0-9_\-]{20,}"},
    {"id": "slack_token", "kind": "secret", "label": "SLACK_TOKEN",
     "pattern": r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"},
    {"id": "slack_webhook", "kind": "secret", "label": "WEBHOOK",
     "pattern": r"https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,}"},
    {"id": "google_api_key", "kind": "secret", "label": "API_KEY",
     "pattern": r"\bAIza[0-9A-Za-z_\-]{35}"},
    {"id": "stripe_key", "kind": "secret", "label": "API_KEY",
     "pattern": r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,}"},
    {"id": "hf_token", "kind": "secret", "label": "HF_TOKEN",
     "pattern": r"\bhf_[A-Za-z0-9]{30,}"},
    {"id": "npm_token", "kind": "secret", "label": "API_KEY",
     "pattern": r"\bnpm_[A-Za-z0-9]{36}"},
    {"id": "jwt", "kind": "secret", "label": "JWT",
     "pattern": r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"},
    {"id": "bearer", "kind": "secret", "label": "TOKEN", "group": 1, "check": "entropy",
     "pattern": r"[Bb]earer\s+([A-Za-z0-9._~+/=\-]{20,})"},
    {"id": "url_password", "kind": "secret", "label": "PASSWORD", "group": 1,
     "pattern": r"\b[a-z][a-z0-9+.\-]{1,20}://[^\s:/@\"'\\]{1,64}:([^\s@/\"'\\]{3,128})@"},
    {"id": "assigned_secret", "kind": "secret", "label": "SECRET", "group": 1, "check": "entropy",
     "pattern": r"(?:[Aa][Pp][Ii][_\-]?[Kk][Ee][Yy]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Tt][Oo][Kk][Ee][Nn]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Pp][Aa][Ss][Ss][Ww][Dd]|ACCESS_KEY|AUTH)[A-Za-z_]{0,20}\\?[\"']?\s{0,3}[:=]\s{0,3}\\?[\"']?([A-Za-z0-9_\-./+=]{16,})"},
    {"id": "cookie", "kind": "secret", "label": "COOKIE", "group": 1, "check": "entropy",
     "pattern": r"[Ss]et-[Cc]ookie:\s{0,3}[^=\s;]{1,64}=([^\s;\"'\\]{12,})"},
    {"id": "url_signature", "kind": "secret", "label": "TOKEN", "group": 1, "check": "entropy",
     "pattern": r"[?&](?:X-Amz-Signature|X-Amz-Credential|X-Amz-Security-Token|X-Goog-Signature|X-Goog-Credential|Signature|sig|token|access_token|api_key|apikey)=([^&\s\"'\\#]{12,})"},
    {"id": "meta_token", "kind": "secret", "label": "TOKEN", "group": 1, "check": "entropy",
     "pattern": r"<meta[^>]{0,80}name=\\?[\"']?[A-Za-z_\-]{0,30}(?:token|csrf)[A-Za-z_\-]{0,30}\\?[\"']?[^>]{0,40}content=\\?[\"']([^\"'\\]{12,})"},
    # personal information
    {"id": "email", "kind": "pii", "label": "EMAIL", "check": "not_example",
     "pattern": r"\b[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}\b"},
    {"id": "phone", "kind": "pii", "label": "PHONE",
     "pattern": r"(?<![\w.\-/])(?:\+\d{1,3}[ .\-]?)?\(?\d{3}\)?[ .\-]\d{3}[ .\-]\d{4}(?![\w.\-/])"},
    {"id": "ssn", "kind": "pii", "label": "ID_NUMBER",
     "pattern": r"(?<![\w\-])\d{3}-\d{2}-\d{4}(?![\w\-])"},
    {"id": "card", "kind": "pii", "label": "CARD", "check": "luhn",
     "pattern": r"(?<![\w\-])(?:\d[ \-]?){12,18}\d(?![\w\-])"},
    {"id": "ipv4", "kind": "pii", "label": "IP", "check": "public_ip",
     "pattern": r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"},
    {"id": "home_user", "kind": "pii", "label": "USER", "group": 1, "check": "not_generic_user",
     "pattern": r"(?:/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})([A-Za-z0-9._\-]{2,64})"},
]

GENERIC_USERS = {"user", "ubuntu", "root", "runner", "admin", "node", "app", "USER",
                 "shared", "Shared", "ec2-user", "vscode", "codespace", "debian", "you", "me"}
EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net", "anthropic.com",
                   "openai.com", "users.noreply.github.com", "localhost")


def shannon(s: str) -> float:
    if not s:
        return 0.0
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in (s.count(ch) for ch in set(s)))


def luhn(s: str) -> bool:
    d = [int(c) for c in s if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    tot = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x *= 2
            if x > 9:
                x -= 9
        tot += x
    return tot % 10 == 0 and len(set(d)) > 1


def public_ip(s: str) -> bool:
    try:
        p = [int(x) for x in s.split(".")]
    except ValueError:
        return False
    if len(p) != 4 or any(x > 255 for x in p):
        return False
    a, b = p[0], p[1]
    if a in (0, 10, 127) or a >= 224 or (a == 169 and b == 254) or (a == 172 and 16 <= b <= 31) \
            or (a == 192 and b == 168) or (a == 100 and 64 <= b <= 127):
        return False
    if s in ("1.1.1.1", "8.8.8.8", "8.8.4.4", "1.0.0.1"):
        return False
    # version strings like 1.2.3.4 look like IPs; require a real-looking first octet
    return a >= 11 or b >= 10


CHECKS = {
    "entropy": lambda v: shannon(v) >= 3.2 and any(c.isdigit() for c in v) and any(c.isalpha() for c in v),
    "luhn": luhn,
    "public_ip": public_ip,
    "not_example": lambda v: not v.lower().split("@")[-1].endswith(EXAMPLE_DOMAINS),
    "not_generic_user": lambda v: v not in GENERIC_USERS,
}

PLACEHOLDER = re.compile(r"\[[A-Z_]+_\d+\]")
_compiled = [(r, re.compile(r["pattern"])) for r in RULES]


def rules_json() -> list[dict]:
    return [{k: r[k] for k in ("id", "kind", "label", "pattern", "group", "check") if k in r} for r in RULES]


def find(text: str, kinds=("secret", "pii")):
    """Yield (start, end, value, rule) for every rule match, after checks."""
    for rule, rx in _compiled:
        if rule["kind"] not in kinds:
            continue
        g = rule.get("group", 0)
        for m in rx.finditer(text):
            v = m.group(g)
            if v is None or PLACEHOLDER.fullmatch(v):
                continue
            chk = rule.get("check")
            if chk and not CHECKS[chk](v):
                continue
            yield m.start(g), m.end(g), v, rule


class Redactor:
    """Stable placeholders: the same value gets the same [LABEL_n] everywhere."""

    def __init__(self):
        self.map: dict[str, str] = {}
        self.counts: dict[str, int] = {}
        self.findings: list[dict] = []

    def placeholder(self, value: str, label: str) -> str:
        if value not in self.map:
            self.counts[label] = self.counts.get(label, 0) + 1
            self.map[value] = f"[{label}_{self.counts[label]}]"
        return self.map[value]

    def apply_rules(self, text: str) -> str:
        spans = sorted(find(text), key=lambda s: (s[0], -(s[1] - s[0])))
        out, pos = [], 0
        for start, end, value, rule in spans:
            if start < pos:  # overlaps an earlier, longer match
                continue
            out.append(text[pos:start])
            out.append(self.placeholder(value, rule["label"]))
            self.findings.append({"rule": rule["id"], "kind": rule["kind"], "label": rule["label"]})
            pos = end
        out.append(text[pos:])
        return "".join(out)

    def apply_values(self, text: str, values: list[tuple[str, str]], source: str) -> str:
        """Replace exact strings (from a model) everywhere. Skips values that
        would break JSON escaping or are too short to be safe."""
        for value, label in sorted(set(values), key=lambda x: -len(x[0])):
            value = value.strip()
            if len(value) < 3 or '"' in value or "\\" in value or PLACEHOLDER.search(value):
                continue
            # whole words only, so "Ann" doesn't turn "Annotate" into "[PERSON_1]otate"
            rx = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(value) + r"(?![A-Za-z0-9_])")
            if rx.search(text):
                ph = self.placeholder(value, label)
                text = rx.sub(lambda _m: ph, text)
                self.findings.append({"rule": source, "kind": "pii", "label": label})
        return text


def scan_secrets(text: str) -> list[dict]:
    """Server-side gate: secrets that survived redaction."""
    hits = []
    for start, _end, _v, rule in find(text, kinds=("secret",)):
        line = text.count("\n", 0, start) + 1
        hits.append({"rule": rule["id"], "label": rule["label"], "line": line})
        if len(hits) >= 20:
            break
    return hits


# ---------------------------------------------------------------------------
# Local PII model: openai/privacy-filter (Apache 2.0, 50M active params).
# ---------------------------------------------------------------------------
MODEL_LABELS = {
    "private_person": "PERSON", "private_email": "EMAIL", "private_phone": "PHONE",
    "private_address": "ADDRESS", "private_url": "URL", "private_date": "DATE",
    "account_number": "ACCOUNT", "secret": "SECRET",
}


def model_values(text: str, threshold: float = 0.85, chunk: int = 6000) -> list[tuple[str, str]]:
    from transformers import pipeline  # optional dependency

    clf = pipeline("token-classification", model="openai/privacy-filter",
                   aggregation_strategy="simple", device="cpu")
    vals = []
    for i in range(0, len(text), chunk):
        part = text[i:i + chunk + 200]
        for ent in clf(part):
            label = MODEL_LABELS.get(ent.get("entity_group", ""))
            if not label or label == "DATE" or ent["score"] < threshold:
                continue
            vals.append((part[ent["start"]:ent["end"]], label))
    return vals


# ---------------------------------------------------------------------------
# Importers: native session files -> STS (Hugging Face Session Trace Simple
# Format: a "session" header line, then {"type":"message","message":{...}}).
# Metadata such as cwd, git branch and original session ids is dropped.
# ---------------------------------------------------------------------------

def _text_of(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict):
                t = b.get("type", "")
                if "image" in t:
                    parts.append("[image]")
                elif "text" in b and isinstance(b["text"], str):
                    parts.append(b["text"])
                elif "content" in b:
                    parts.append(_text_of(b["content"]))
                elif "output" in b:
                    parts.append(_text_of(b["output"]))
        return "\n".join(p for p in parts if p)
    if isinstance(content, dict):
        return _text_of(content.get("text") or content.get("content") or content.get("output"))
    return str(content)


# Blocks harnesses inject into user turns: instructions files, memory, environment
# details. They are long, mostly about the uploader's machine, and not part of the task.
BOILERPLATE = re.compile(r"<(system-reminder|environment_context|environment_details|user_instructions|INSTRUCTIONS|permissions instructions)>[\s\S]*?</\1>\s*")


def _clean(text: str) -> str:
    return BOILERPLATE.sub("", text).strip() if "<" in text else text


def _args(a) -> str:
    return a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)


def _msg(role, content="", **kw):
    m = {"role": role, "content": _clean(content) if role in ("user", "system") else content}
    m.update({k: v for k, v in kw.items() if v not in (None, "", [])})
    return m


def _lines(raw: str):
    out = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if ln:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                return None
    return out


def _add_anthropic(msgs, role, content, model=None, merge=False):
    """Append one Anthropic-style message (string or content blocks). Used for
    Claude Code and for Cline / Roo / Kilo, which store Anthropic messages."""
    blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
    if role == "assistant":
        text, think, calls = [], [], []
        for b in blocks:
            bt = b.get("type") if isinstance(b, dict) else None
            if bt == "text":
                text.append(b.get("text", ""))
            elif bt in ("thinking", "redacted_thinking"):
                think.append(b.get("thinking", "") or "[redacted thinking]")
            elif bt == "tool_use":
                calls.append({"id": b.get("id"), "function": {"name": b.get("name"), "arguments": _args(b.get("input", {}))}})
        if merge and msgs and msgs[-1]["role"] == "assistant":
            prev = msgs[-1]  # Claude Code writes one line per content block
            if text:
                prev["content"] = "\n".join(x for x in [prev["content"], *text] if x)
            if think:
                prev["reasoningContent"] = "\n".join(x for x in [prev.get("reasoningContent", ""), *think] if x)
            if calls:
                prev.setdefault("toolCalls", []).extend(calls)
        else:
            msgs.append(_msg("assistant", "\n".join(text), reasoningContent="\n".join(think), toolCalls=calls, model=model))
        return
    plain = []
    for b in blocks:
        if isinstance(b, dict) and b.get("type") == "tool_result":
            msgs.append(_msg("tool", _text_of(b.get("content")), toolCallId=b.get("tool_use_id")))
        else:
            plain.append(b)
    if plain:
        m = _msg("user", _text_of(plain))
        if m["content"]:
            msgs.append(m)


def from_claude_code(rows):
    msgs, model, last_id = [], None, None
    for r in rows:
        t, m = r.get("type"), r.get("message") or {}
        if t not in ("user", "assistant") or r.get("isMeta"):
            continue
        if t == "assistant":
            model = m.get("model") or model
            mid = m.get("id")
            _add_anthropic(msgs, "assistant", m.get("content"), m.get("model"), merge=bool(mid and mid == last_id))
            last_id = mid
        else:
            last_id = None
            _add_anthropic(msgs, "user", m.get("content"))
    return msgs, model


def from_anthropic_messages(items):
    msgs = []
    for m in items:
        _add_anthropic(msgs, "assistant" if m.get("role") == "assistant" else "user", m.get("content"), m.get("model"))
    return msgs, None


def _gemini_parts(msgs, role, parts, model=None):
    """Gemini API Content parts (Qwen Code records)."""
    text, think, calls = [], [], []
    for p in parts or []:
        if not isinstance(p, dict):
            continue
        if "functionCall" in p:
            fc = p["functionCall"] or {}
            calls.append({"id": fc.get("id"), "function": {"name": fc.get("name"), "arguments": _args(fc.get("args", {}))}})
        elif "functionResponse" in p:
            fr = p["functionResponse"] or {}
            resp = fr.get("response")
            out = resp.get("output", resp) if isinstance(resp, dict) else resp
            msgs.append(_msg("tool", out if isinstance(out, str) else _args(out), toolCallId=fr.get("id")))
        elif p.get("thought"):
            think.append(p.get("text", ""))
        elif "text" in p:
            text.append(p["text"])
    if role in ("model", "assistant"):
        if text or think or calls:
            msgs.append(_msg("assistant", "\n".join(text), reasoningContent="\n".join(think), toolCalls=calls, model=model))
    elif text:
        m = _msg("user", "\n".join(text))
        if m["content"]:
            msgs.append(m)


def from_qwen(rows):
    msgs, model = [], None
    for r in rows:
        m = r.get("message")
        if r.get("type") not in ("user", "assistant", "tool_result") or not isinstance(m, dict) or r.get("isSidechain"):
            continue
        if r.get("type") == "user" and r.get("subtype") not in (None, "mid_turn_user_message", "realtime_message"):
            continue
        model = r.get("model") or model
        _gemini_parts(msgs, m.get("role", r["type"]), m.get("parts"), r.get("model"))
    return msgs, model


def from_copilot(rows):
    msgs, model = [], None
    for r in rows:
        t, d = r.get("type"), r.get("data") or {}
        if t == "user.message":
            m = _msg("user", _text_of(d.get("content")))
            if m["content"]:
                msgs.append(m)
        elif t == "assistant.message":
            model = d.get("model") or model
            calls = [{"id": c.get("toolCallId"), "function": {"name": c.get("name"), "arguments": _args(c.get("arguments", {}))}}
                     for c in d.get("toolRequests") or []]
            msgs.append(_msg("assistant", _text_of(d.get("content")), reasoningContent=d.get("reasoningText"),
                             toolCalls=calls, model=d.get("model")))
        elif t == "tool.execution_complete":
            res = d.get("result") or {}
            out = _text_of(res.get("content") or res.get("detailedContent")) if isinstance(res, dict) else _text_of(res)
            if not out and d.get("error"):
                out = "error: " + _text_of((d.get("error") or {}).get("message"))
            msgs.append(_msg("tool", out, toolCallId=d.get("toolCallId")))
    return msgs, model


def from_continue(obj):
    msgs, model, think = [], obj.get("chatModelTitle"), ""
    for item in obj.get("history", []):
        m = (item or {}).get("message") or {}
        role = m.get("role")
        if role == "thinking":
            think += _text_of(m.get("content"))
            continue
        if role == "tool":
            msgs.append(_msg("tool", _text_of(m.get("content")), toolCallId=m.get("toolCallId")))
        elif role in ("user", "assistant"):
            calls = [{"id": c.get("id"), "function": {"name": (c.get("function") or {}).get("name"),
                                                      "arguments": _args((c.get("function") or {}).get("arguments", ""))}}
                     for c in m.get("toolCalls") or []]
            msg = _msg(role, _text_of(m.get("content")), reasoningContent=think if role == "assistant" else "", toolCalls=calls)
            if msg["content"] or calls or role == "assistant":
                msgs.append(msg)
            think = ""
    return msgs, model


def gemini_jsonl(rows):
    """Newer Gemini CLI writes a JSONL event log: metadata, message records,
    and $set / $patch updates. Rebuild the final message list."""
    order, by_id = [], {}
    for r in rows:
        if r.get("type") in ("user", "gemini", "info", "error", "warning") and "id" in r:
            if r["id"] not in by_id:
                order.append(r["id"])
            by_id[r["id"]] = dict(r)
        patch = r.get("$patch")
        if isinstance(patch, dict):
            for u in patch.get("updates") or [patch]:
                if isinstance(u, dict) and u.get("id") in by_id:
                    by_id[u["id"]].update({k: v for k, v in u.items() if k in ("content", "toolCalls")})
            for rid in patch.get("removeIds") or []:
                by_id.pop(rid, None)
    return {"messages": [by_id[i] for i in order if i in by_id]}


def from_codex(rows):
    msgs, model = [], None
    for r in rows:
        if r.get("type") == "turn_context":
            model = (r.get("payload") or {}).get("model") or model
            continue
        p = r.get("payload") if "payload" in r else r
        if r.get("type") in ("event_msg", "session_meta", "compacted") or not isinstance(p, dict):
            continue
        t = p.get("type")
        if t == "message":
            role = p.get("role", "user")
            if role in ("developer", "system"):
                continue  # harness system prompt, not part of the task
            m = _msg(role, _text_of(p.get("content")))
            if m["content"]:
                msgs.append(m)
        elif t == "reasoning":
            txt = _text_of(p.get("summary")) or _text_of(p.get("content"))
            if msgs and msgs[-1]["role"] == "assistant" and not msgs[-1]["content"]:
                msgs[-1]["reasoningContent"] = txt
            else:
                msgs.append(_msg("assistant", "", reasoningContent=txt or "[reasoning]"))
        elif t in ("function_call", "custom_tool_call", "local_shell_call"):
            args = p.get("arguments") if t == "function_call" else p.get("input") or p.get("action")
            call = {"id": p.get("call_id") or p.get("id"), "function": {"name": p.get("name") or "shell", "arguments": _args(args)}}
            if msgs and msgs[-1]["role"] == "assistant":
                msgs[-1].setdefault("toolCalls", []).append(call)
            else:
                msgs.append(_msg("assistant", "", toolCalls=[call]))
        elif t in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            out = p.get("output")
            if isinstance(out, dict):
                out = out.get("content") or out.get("output")
            msgs.append(_msg("tool", _text_of(out), toolCallId=p.get("call_id")))
    return msgs, model


def from_gemini(obj):
    msgs, model = [], None
    for m in obj.get("messages", []):
        t = m.get("type")
        model = m.get("model") or model
        if t == "user":
            msgs.append(_msg("user", _text_of(m.get("content"))))
        elif t in ("gemini", "model", "assistant"):
            think = "\n".join(f"{x.get('subject', '')}: {x.get('description', '')}" for x in m.get("thoughts") or [])
            calls, results = [], []
            for c in m.get("toolCalls") or []:
                calls.append({"id": c.get("id"), "function": {"name": c.get("name"), "arguments": _args(c.get("args", {}))}})
                res = c.get("result")
                if isinstance(res, list):
                    res = "\n".join(_text_of(((x.get("functionResponse") or {}).get("response") or {}).get("output")) or _text_of(x) for x in res if isinstance(x, dict))
                results.append(_msg("tool", _text_of(res) if not isinstance(res, str) else res, toolCallId=c.get("id")))
            msgs.append(_msg("assistant", _text_of(m.get("content")), reasoningContent=think, toolCalls=calls, model=m.get("model")))
            msgs.extend(results)
    return msgs, model


def from_pi_or_sts(rows):
    msgs, model, harness = [], None, None
    for r in rows:
        if r.get("type") == "session":
            harness = r.get("harness")
            model = r.get("model") or model
            continue
        m = r.get("message") if r.get("type") == "message" else None
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        model = m.get("model") or model
        if role in ("toolResult", "tool"):
            msgs.append(_msg("tool", _text_of(m.get("content")), toolCallId=m.get("toolCallId")))
            continue
        content = m.get("content")
        text, think, calls = [], [m.get("reasoningContent") or ""], list(m.get("toolCalls") or [])
        if isinstance(content, list):
            for b in content:
                bt = b.get("type") if isinstance(b, dict) else None
                if bt == "toolCall":
                    calls.append({"id": b.get("id"), "function": {"name": b.get("name"), "arguments": _args(b.get("arguments", {}))}})
                elif bt == "thinking":
                    think.append(b.get("thinking", ""))
                else:
                    text.append(_text_of([b]))
        else:
            text.append(_text_of(content))
        msgs.append(_msg(role if role in ("user", "assistant", "system") else "user", "\n".join(x for x in text if x),
                         reasoningContent="\n".join(x for x in think if x), toolCalls=calls, model=m.get("model")))
    return msgs, model, harness


def from_openai_messages(items):
    msgs, model = [], None
    for m in items:
        role = m.get("role")
        if role == "function":
            role = "tool"
        calls = [{"id": c.get("id"), "function": {"name": (c.get("function") or {}).get("name"), "arguments": _args((c.get("function") or {}).get("arguments", ""))}}
                 for c in m.get("tool_calls") or []]
        msgs.append(_msg(role if role in ("user", "assistant", "system", "tool") else "user", _text_of(m.get("content")),
                         reasoningContent=m.get("reasoning_content") or m.get("reasoning"), toolCalls=calls,
                         toolCallId=m.get("tool_call_id")))
    return msgs, model


def _swap(t):
    return (t[1], t[0])


def detect_and_convert(raw: str):
    """Return (harness, model, messages). Raises ValueError if unrecognised."""
    rows = _lines(raw)
    if rows and all(isinstance(r, dict) for r in rows):
        types = {r.get("type") for r in rows}
        if types & {"session_meta", "response_item", "turn_context"}:
            return ("codex",) + _swap(from_codex(rows))
        if types & {"user.message", "assistant.message", "session.start"}:
            return ("copilot-cli",) + _swap(from_copilot(rows))
        if any(isinstance(r.get("message"), dict) and "parts" in r["message"] for r in rows):
            return ("qwen-code",) + _swap(from_qwen(rows))
        if "gemini" in types or any("projectHash" in r for r in rows[:1]):
            return ("gemini-cli",) + _swap(from_gemini(gemini_jsonl(rows)))
        if any(isinstance(r.get("message"), dict) and r.get("type") in ("user", "assistant") for r in rows) \
                and any("sessionId" in r or "uuid" in r for r in rows):
            return ("claude-code",) + _swap(from_claude_code(rows))
        if "message" in types and any(r.get("type") == "session" for r in rows):
            msgs, model, harness = from_pi_or_sts(rows)
            return (harness or "pi", model, msgs)
        if all("role" in r for r in rows):
            return ("openai-messages",) + _swap(from_openai_messages(rows))
        if any(r.get("type") == "message" and isinstance(r.get("payload"), dict) for r in rows) or \
                any(r.get("type") in ("function_call", "reasoning") for r in rows):
            return ("codex",) + _swap(from_codex(rows))
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("not JSON or JSONL")
    if isinstance(obj, dict) and isinstance(obj.get("history"), list):
        return ("continue",) + _swap(from_continue(obj))
    if isinstance(obj, dict) and isinstance(obj.get("messages"), list):
        if any(m.get("type") in ("gemini", "model") for m in obj["messages"] if isinstance(m, dict)):
            return ("gemini-cli",) + _swap(from_gemini(obj))
        return ("openai-messages",) + _swap(from_openai_messages(obj["messages"]))
    if isinstance(obj, list) and obj and all(isinstance(m, dict) and "role" in m for m in obj):
        anthropic = any(isinstance(m.get("content"), list) and any(isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result")
                                                                    for b in m["content"]) for m in obj)
        if anthropic:
            return ("cline",) + _swap(from_anthropic_messages(obj))
        return ("openai-messages",) + _swap(from_openai_messages(obj))
    raise ValueError("unrecognised trace format")


def to_sts(harness: str, model: str | None, msgs: list[dict], name: str = "") -> str:
    head = {"type": "session", "harness": harness, "id": _secrets.token_hex(8)}
    if name:
        head["name"] = name
    if model:
        head["model"] = model
    lines = [json.dumps(head, ensure_ascii=False)]
    lines += [json.dumps({"type": "message", "message": m}, ensure_ascii=False) for m in msgs]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Discovery: where harnesses keep sessions on disk.
# ---------------------------------------------------------------------------
HOME = os.path.expanduser("~")
SOURCES = {
    "claude-code": [os.environ.get("CLAUDE_CONFIG_DIR", f"{HOME}/.claude") + "/projects/**/*.jsonl"],
    "codex": [os.environ.get("CODEX_HOME", f"{HOME}/.codex") + "/sessions/**/*.jsonl",
              os.environ.get("CODEX_HOME", f"{HOME}/.codex") + "/archived_sessions/**/*.jsonl"],
    "gemini-cli": [f"{HOME}/.gemini/tmp/*/chats/*.json"],
    "qwen-code": [f"{HOME}/.qwen/projects/*/chats/*.jsonl"],
    "pi": [f"{HOME}/.pi/agent/sessions/**/*.jsonl"],
    "factory-droid": [f"{HOME}/.factory/sessions/**/*.jsonl"],
    "copilot-cli": [f"{HOME}/.copilot/session-state/**/*.jsonl"],
    "gemini-cli-log": [f"{HOME}/.gemini/tmp/*/chats/*.jsonl"],
    "continue": [f"{HOME}/.continue/sessions/*.json"],
    "cline": [f"{HOME}/.cline/data/tasks/*/api_conversation_history.json"] + [
        f"{base}/{app}/User/globalStorage/{ext}/tasks/*/api_conversation_history.json"
        for base in (f"{HOME}/.config", f"{HOME}/Library/Application Support", os.environ.get("APPDATA", "/nonexistent"))
        for app in ("Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium")
        for ext in ("saoudrizwan.claude-dev", "rooveterinaryinc.roo-cline", "kilocode.kilo-code")],
}


def discover(include_subagents: bool = False):
    found = []
    for harness, pats in SOURCES.items():
        for pat in pats:
            for p in glob.glob(pat, recursive=True):
                if not include_subagents and "/subagents/" in p:
                    continue
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if st.st_size > 200:
                    found.append((st.st_mtime, harness, p, st.st_size))
    return [(h, p, s) for _, h, p, s in sorted(found, reverse=True)]


def prep(path: str, use_model: bool) -> tuple[str, Redactor, str]:
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = f.read()
    harness, model, msgs = detect_and_convert(raw)
    sts = to_sts(harness, model, msgs)  # convert first: drops cwd, ids, metadata
    red = Redactor()
    out = red.apply_rules(sts)
    if use_model:
        out = red.apply_values(out, model_values(out), "privacy-filter")
    return out, red, harness


def main(argv=None):
    ap = argparse.ArgumentParser(prog="commontraces", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"commontraces {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="list sessions on this machine, newest first")
    ls.add_argument("--all", action="store_true", help="include subagent runs")
    ls.add_argument("-n", type=int, default=50, help="how many to show (default 50)")
    p = sub.add_parser("prep", help="scrub and convert one session into a file you can read")
    p.add_argument("target", help="a file path, or the number from `list`")
    p.add_argument("--model", action="store_true", help="also run openai/privacy-filter locally")
    p.add_argument("-o", "--out")
    u = sub.add_parser("publish", help="upload a prepped file as a private draft")
    u.add_argument("file")
    u.add_argument("--title", required=True)
    u.add_argument("--notes", default="")
    u.add_argument("--outcome", choices=["worked", "partly", "failed", "unsure"], default="unsure")
    u.add_argument("--site", default=os.environ.get("COMMONTRACES_SITE", "https://commontraces.org"))
    u.add_argument("--token", default=os.environ.get("COMMONTRACES_TOKEN"))
    a = ap.parse_args(argv)

    if a.cmd == "list":
        found = discover(a.all)
        for i, (h, p, s) in enumerate(found[:a.n], 1):
            print(f"{i:4d}  {h:14s} {s / 1024:8.0f} KB  {p}")
        if not found:
            print("No sessions found. Pass a file path to `commontraces prep` instead.")
        return 0
    if a.cmd == "prep":
        path = a.target
        if path.isdigit():
            path = discover()[int(path) - 1][1]
        out, red, harness = prep(path, a.model)
        dest = a.out or (os.path.splitext(os.path.basename(path))[0][:40] + ".cleaned.jsonl")
        with open(dest, "w", encoding="utf-8") as f:
            f.write(out)
        by = {}
        for x in red.findings:
            by[x["label"]] = by.get(x["label"], 0) + 1
        print(f"{harness}: wrote {dest}")
        print("replaced:", ", ".join(f"{k.lower()} {v}" for k, v in sorted(by.items())) or "nothing")
        left = scan_secrets(out)
        if left:
            print("still looks like a secret on lines:", sorted({h['line'] for h in left}))
        print("Read it before you publish. Once it's public, anyone can download it, and that can't be undone.")
        return 0
    if a.cmd == "publish":
        if not a.token:
            sys.exit("Set COMMONTRACES_TOKEN to the token on your profile page, or pass --token.")
        with open(a.file, encoding="utf-8") as f:
            content = f.read()
        site = a.site.rstrip("/")
        auth = {"Content-Type": "application/json", "Authorization": f"Bearer {a.token}"}
        meta = {"title": a.title, "notes": a.notes, "outcome": a.outcome, "kind": "trace"}
        data = content.encode("utf-8")
        try:  # with a bucket, the file goes straight to it and only the metadata goes to the site
            req = urllib.request.Request(site + "/api/upload", data=json.dumps({"bytes": len(data)}).encode(),
                                         method="POST", headers=auth)
            with urllib.request.urlopen(req) as r:
                up = json.loads(r.read())
            put = urllib.request.Request(up["url"], data=data, method="PUT", headers=up["headers"])
            urllib.request.urlopen(put).close()
            meta["key"] = up["key"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            meta["content"] = content
        req = urllib.request.Request(site + "/api/draft", data=json.dumps(meta).encode(), method="POST", headers=auth)
        with urllib.request.urlopen(req) as r:
            res = json.loads(r.read())
        print("Saved as a private draft. Read it and publish it here:", a.site.rstrip("/") + res["review_url"])
        return 0


if __name__ == "__main__":
    sys.exit(main())
