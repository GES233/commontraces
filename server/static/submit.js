// Redaction runs here, in the browser. The original file is never sent.
const $ = (id) => document.getElementById(id);
const root = $("submit");
let rules = null;

const GENERIC_USERS = new Set(["user","ubuntu","root","runner","admin","node","app","USER","shared","Shared","ec2-user","vscode","codespace","debian","you","me"]);
const EXAMPLE_DOMAINS = ["example.com","example.org","example.net","anthropic.com","openai.com","users.noreply.github.com","localhost"];
const PLACEHOLDER = /^\[[A-Z_]+_\d+\]$/;

function shannon(s) {
  const c = {}; for (const ch of s) c[ch] = (c[ch] || 0) + 1;
  return -Object.values(c).reduce((a, n) => a + (n / s.length) * Math.log2(n / s.length), 0);
}
function luhn(s) {
  const d = [...s].filter((c) => c >= "0" && c <= "9").map(Number);
  if (d.length < 13 || d.length > 19) return false;
  let t = 0; d.reverse().forEach((x, i) => { if (i % 2) { x *= 2; if (x > 9) x -= 9; } t += x; });
  return t % 10 === 0 && new Set(d).size > 1;
}
function publicIp(s) {
  const p = s.split(".").map(Number);
  if (p.length !== 4 || p.some((x) => isNaN(x) || x > 255)) return false;
  const [a, b] = p;
  if ([0, 10, 127].includes(a) || a >= 224 || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127)) return false;
  if (["1.1.1.1","8.8.8.8","8.8.4.4","1.0.0.1"].includes(s)) return false;
  return a >= 11 || b >= 10;
}
const CHECKS = {
  entropy: (v) => shannon(v) >= 3.2 && /\d/.test(v) && /[A-Za-z]/.test(v),
  luhn, public_ip: publicIp,
  not_example: (v) => !EXAMPLE_DOMAINS.some((d) => v.toLowerCase().split("@").pop().endsWith(d)),
  not_generic_user: (v) => !GENERIC_USERS.has(v),
};

class Redactor {
  constructor() { this.map = new Map(); this.counts = {}; this.found = {}; this.seen = new Map(); }
  ph(value, label, kind = "pii", times = 1) {
    if (!this.map.has(value)) { this.counts[label] = (this.counts[label] || 0) + 1; this.map.set(value, `[${label}_${this.counts[label]}]`); }
    this.found[label] = (this.found[label] || 0) + times;
    const s = this.seen.get(value) || { kind, times: 0 }; s.times += times; this.seen.set(value, s);
    return this.map.get(value);
  }
  // One line for each replaced value: the placeholder, then what it stood for. A key is
  // cut short: enough to tell which one it is, without the whole key on screen.
  replaced() {
    const w = Math.max(0, ...[...this.map.values()].map((p) => p.length));
    return [...this.map].map(([value, ph]) => {
      const { kind, times } = this.seen.get(value);
      let v = value.replace(/\s+/g, " ");
      if (kind === "secret") v = v.length > 16 ? v.slice(0, 6) + "…" + v.slice(-4) : v.slice(0, 3) + "…";
      else if (v.length > 70) v = v.slice(0, 67) + "…";
      return `${ph.padEnd(w)}  ${v}${times > 1 ? `  (${times} times)` : ""}`;
    });
  }
  // prefix is context the rules may read but not change: a JSON key, so that
  // {"api_key": "..."} is still seen as an assigned secret.
  applyRules(text, prefix = "") {
    const spans = [], full = prefix + text, n = prefix.length;
    for (const r of rules) {
      const rx = new RegExp(r.pattern, "gd"); const g = r.group || 0;
      for (const m of full.matchAll(rx)) {
        const v = m[g]; if (v == null || PLACEHOLDER.test(v)) continue;
        if (r.check && !CHECKS[r.check](v)) continue;
        const [s, e] = m.indices[g]; if (s >= n) spans.push([s - n, e - n, v, r]);
      }
    }
    spans.sort((x, y) => x[0] - y[0] || (y[1] - y[0]) - (x[1] - x[0]));
    let out = "", pos = 0;
    for (const [s, e, v, r] of spans) { if (s < pos) continue; out += text.slice(pos, s) + this.ph(v, r.label, r.kind); pos = e; }
    return out + text.slice(pos);
  }
  // JSON and JSONL are redacted string by string, after decoding escapes: on the raw
  // text a key right after a "\n" escape is missed, and a match can cut the escape.
  applyStructured(text) {
    const walk = (o) => typeof o === "string" ? this.applyRules(o)
      : Array.isArray(o) ? o.map(walk)
      : o && typeof o === "object" ? Object.fromEntries(Object.entries(o).map(([k, v]) =>
          [walk(k), typeof v === "string" ? this.applyRules(v, k + "=") : walk(v)])) : o;
    const lines = text.split("\n").filter((l) => l.trim());
    try { return lines.map((l) => JSON.stringify(walk(JSON.parse(l)))).join("\n") + "\n"; } catch {}
    try { return JSON.stringify(walk(JSON.parse(text))); } catch {}
    return this.applyRules(text);
  }
  applyValues(text, vals) {
    vals = [...new Map(vals.map((v) => [v[0].trim(), v])).values()].sort((a, b) => b[0].length - a[0].length);
    for (const [raw, label] of vals) {
      const v = raw.trim();
      if (v.length < 3 || v.includes('"') || v.includes("\\") || /\[[A-Z_]+_\d+\]/.test(v)) continue;
      // whole words only, so "Ann" doesn't turn "Annotate" into "[PERSON_1]otate". The text is JSON,
      // where a new line is written \n: a word right after one starts a line, though an n comes before it.
      const rx = new RegExp("(?:(?<![A-Za-z0-9_])|(?<=\\\\[nrt]))" + v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![A-Za-z0-9_])", "g");
      const n = (text.match(rx) || []).length;
      if (!n) continue;
      const ph = this.ph(v, label, "pii", n);
      text = text.replace(rx, () => ph);
    }
    return text;
  }
}

const MODEL_LABELS = { private_person: "PERSON", private_email: "EMAIL", private_phone: "PHONE", private_address: "ADDRESS",
  private_url: "URL", account_number: "ACCOUNT", secret: "SECRET" };

async function modelValues(text, status) {
  status("loading the privacy model (first time downloads it)…");
  const { pipeline } = await import("https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2");
  const clf = await pipeline("token-classification", "openai/privacy-filter",
    { device: navigator.gpu ? "webgpu" : "wasm", dtype: "q4" });
  const vals = [], step = 4000;
  for (let i = 0; i < text.length; i += step) {
    status(`privacy model: ${Math.round((100 * i) / text.length)}%`);
    const out = await clf(text.slice(i, i + step + 200), { aggregation_strategy: "simple" });
    let cur = null;
    for (const t of out) {
      const group = t.entity_group || (t.entity || "").replace(/^[BIES]-/, "");
      const word = (t.word || "").replace(/[Ġ▁]/g, " ");
      if (t.entity_group) { if (t.score >= 0.85 && MODEL_LABELS[group]) vals.push([word, MODEL_LABELS[group]]); continue; }
      // token-level output: join consecutive tokens of one entity
      if (cur && cur.group === group && !/^[BS]-/.test(t.entity)) cur.word += word;
      else { if (cur) vals.push([cur.word, cur.group]); cur = MODEL_LABELS[group] && t.score >= 0.85 ? { group: MODEL_LABELS[group], word } : null; }
    }
    if (cur) vals.push([cur.word, cur.group]);
  }
  return vals;
}

// A picture's bytes are held aside while the text is cleaned. The rules and the model read
// text: megabytes of base64 would slow them to a crawl, and a chance match would break the picture.
const isBlob = (k, v, o) => v.startsWith("data:image/") || (k === "data" && /^image\//.test(
  String((String(o.type || "").includes("/") ? o.type : o.media_type || o.mimeType || o.mime_type || o.mime) || "")));
function holdPictures(text) {
  let held = [];
  const walk = (o) => Array.isArray(o) ? o.map(walk)
    : o && typeof o === "object" ? Object.fromEntries(Object.entries(o).map(([k, v]) =>
        [k, typeof v === "string" && v.length > 100 && isBlob(k, v, o) ? `<picture ${held.push(v)}, kept as it is>` : walk(v)])) : o;
  const lines = text.split("\n").filter((l) => l.trim());
  try { return [lines.map((l) => JSON.stringify(walk(JSON.parse(l)))).join("\n") + "\n", held]; } catch { held = []; }
  try { return [JSON.stringify(walk(JSON.parse(text))), held]; } catch {}
  return [text, []];
}
const putPictures = (text, held) => text.replace(/<picture (\d+), kept as it is>/g, (m, n) => held[n - 1] ?? m);

let fileText = "", pictures = [];
const status = (s) => ($("status").textContent = s);
$("file").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  if (f.size > 25 * 1024 * 1024) { $("status").textContent = "That file is over 25 MB."; return; }
  fileText = await f.text(); $("status").textContent = `${f.name}, ${Math.round(f.size / 1024)} KB`;
});

$("redact").addEventListener("click", async () => {
  const text = fileText || $("paste").value;
  if (!text.trim()) return status("Pick a file or paste something first.");
  $("redact").disabled = true;
  try {
    rules = rules || await (await fetch("/rules.json")).json();
    const r = new Redactor();
    const [body, held] = holdPictures(text);
    pictures = held;
    let out = r.applyStructured(body);
    if ($("use-model")?.checked) {
      try { out = r.applyValues(out, await modelValues(out, status)); }
      catch (err) { status(`The privacy model didn't load here (${err.message}). The pattern rules still ran.`); }
    }
    const parts = Object.entries(r.found).map(([k, n]) => `${k.toLowerCase()} ${n}`);
    $("summary").textContent = (parts.length ? `Replaced: ${parts.join(", ")}.` : "No matches. Read it anyway: names and private details can still be in there.")
      + (held.length ? ` It has ${held.length} picture${held.length === 1 ? "" : "s"}, and nothing reads a picture for you: look at ${held.length === 1 ? "it" : "each one"} on the draft's page before you publish.` : "");
    const lines = r.replaced();
    $("replaced").hidden = !lines.length; $("replaced").open = false; $("replaced-list").textContent = lines.join("\n");
    $("out").value = out; $("review").hidden = false;
    if (!$("status").textContent.startsWith("The privacy")) status("");
    if (!$("title").value) {
      const m = out.match(/"content"\s*:\s*"([^"]{8,100})/); if (m) $("title").value = m[1].replace(/\\n/g, " ").slice(0, 100);
    }
  } finally { $("redact").disabled = false; }
});

$("save").addEventListener("click", async () => {
  $("err").textContent = ""; $("save").disabled = true;
  try {
    const headers = { "Content-Type": "application/json", "X-CSRF": root.dataset.csrf };
    const meta = { title: $("title").value, notes: $("notes").value, outcome: $("outcome").value, kind: $("kind").value };
    const content = putPictures($("out").value, pictures);
    const file = new Blob([content], { type: "application/x-ndjson" });
    // With a bucket, the file goes straight to it and only the metadata comes here.
    const up = await fetch("/api/upload", { method: "POST", headers, body: JSON.stringify({ bytes: file.size }) });
    if (up.ok) {
      const u = await up.json();
      status("Uploading…");
      const put = await fetch(u.url, { method: "PUT", headers: u.headers, body: file });
      if (!put.ok) throw new Error("the upload to storage failed (" + put.status + "), try again");
      meta.key = u.key;
    } else if (up.status === 404) {
      meta.content = content;
    } else {
      throw new Error((await up.json()).error || up.statusText);
    }
    const res = await fetch("/api/draft", { method: "POST", headers, body: JSON.stringify(meta) });
    const d = await res.json();
    if (!res.ok) throw new Error(d.error || res.statusText);
    location.href = d.review_url;
  } catch (err) { $("err").textContent = err.message; } finally { $("save").disabled = false; }
});
