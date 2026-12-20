// Draws a trace on its page. The file comes from the bucket (or this server for
// drafts and local setups), so the page itself stays small.
(function () {
  const box = document.getElementById("trace");
  if (!box) return;
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const str = (v) => (v == null ? "" : typeof v === "string" ? v : JSON.stringify(v));

  function draw(text) {
    box.textContent = "";
    if (box.dataset.kind !== "trace") {
      box.appendChild(el("pre", "artifact", text));
      return;
    }
    let n = 0, pics = 0;
    const shown = { "image/png": 1, "image/jpeg": 1, "image/gif": 1, "image/webp": 1 };
    const hidden = (name, value) => { const i = el("input"); i.type = "hidden"; i.name = name; i.value = value; return i; };
    for (const line of text.split("\n")) {
      let o;
      try { o = JSON.parse(line); } catch (e) { continue; }
      if (!o || o.type !== "message") continue;
      const m = o.message || {};
      n += 1;
      const step = el("div", "step r-" + str(m.role).replace(/[^a-z]/g, ""));
      step.id = "s" + n;
      const a = el("a", "n", String(n));
      a.href = "#s" + n;
      step.append(a, " ", el("span", "role", str(m.role)));
      if (m.reasoningContent) {
        const d = el("details", "think");
        d.append(el("summary", "", "thinking"), el("pre", "", str(m.reasoningContent)));
        step.appendChild(d);
      }
      const c = str(m.content);
      if (c.length > 1500) {
        const d = el("details"), s = el("summary");
        s.appendChild(el("pre", "peek", c.slice(0, 600)));
        d.append(s, el("pre", "", c));
        step.appendChild(d);
      } else if (c) {
        step.appendChild(el("pre", "", c));
      }
      for (const a of m.attachments || []) {  // pictures, numbered through the trace as [image N]
        if (!a || !shown[a.type] || typeof a.data !== "string") continue;
        pics += 1;
        const pic = el("div", "pic"), img = el("img");
        img.src = "data:" + a.type + ";base64," + a.data;
        img.alt = "image " + pics;
        img.loading = "lazy";
        pic.appendChild(img);
        if (box.dataset.drop) {  // a draft, seen by its owner
          const f = el("form");
          f.method = "post";
          f.action = box.dataset.drop;
          f.append(hidden("csrf", box.dataset.csrf), hidden("n", String(pics)), el("button", "link", "leave image " + pics + " out"));
          pic.appendChild(f);
        }
        step.appendChild(pic);
      }
      for (const call of m.toolCalls || []) {
        const f = (call && call.function) || {};
        const args = str(f.arguments);
        step.appendChild(el("pre", "call", "→ " + (f.name || "tool") + "(" + (args.length < 600 ? args : args.slice(0, 600) + " …") + ")"));
      }
      box.appendChild(step);
    }
    if (location.hash) {
      const t = document.getElementById(location.hash.slice(1));
      if (t) t.scrollIntoView();
    }
  }

  // A draft changes under one address when its owner takes a picture out, so it's never read from the browser's cache.
  fetch(box.dataset.src, { credentials: "same-origin", cache: box.dataset.drop ? "no-store" : "default" })
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.text(); })
    .then(draw)
    .catch(() => {
      box.textContent = "";
      const p = el("p", "dim", "Couldn't load this trace. ");
      const a = el("a", "", "Download it instead");
      a.href = box.dataset.dl;
      p.appendChild(a);
      box.appendChild(p);
    });
})();
