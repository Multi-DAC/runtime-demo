"use strict";
// What the agent and others have written is only ever set as text, never as a part of the page.
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token") || "", heard = "", said = "", busy = "", run = 0;

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

async function call(path, body, more = {}) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: "Bearer " + token, ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...more.headers },
    body: more.raw || (body === undefined ? undefined : JSON.stringify(body)),
  });
  if (more.file && r.ok) return r.blob();
  const got = await r.json();
  if (r.status === 401 && path !== "/api/enter") outside();
  if (!r.ok) throw new Error(got.error || r.status);
  return got;
}

function outside() {
  token = ""; sessionStorage.removeItem("token"); run++;
  $("inside").hidden = true; $("enter").hidden = false; $("passphrase").focus();
}

function inside() {
  $("enter").hidden = true; $("inside").hidden = false;
  $("rows").replaceChildren(); heard = said = busy = "";
  follow(++run); waiting(); $("words").focus();
}

async function follow(mine) {
  let first = true;
  while (mine === run) {
    try {
      const got = await call(`/api/chat?heard=${heard}&said=${said}&busy=${encodeURIComponent(busy)}${first ? "" : "&wait=1"}`);
      if (mine !== run) return;
      heard = got.heard; said = got.said; busy = got.busy; first = false;
      $("busy").textContent = busy ? `working: ${busy}` : "";
      $("trouble").textContent = "";
      const rows = $("rows"), down = rows.scrollHeight - rows.scrollTop - rows.clientHeight < 80;
      for (const r of got.rows) rows.append(line(r));
      if (got.rows.length) { if (down) rows.scrollTop = rows.scrollHeight; waiting(); }
    } catch (e) {
      if (mine !== run) return;
      $("trouble").textContent = `The body can't be reached (${e.message}). Trying again.`;
      await new Promise((ok) => setTimeout(ok, 3000));
    }
  }
}

function line(r) {
  const li = el("li", undefined, r.who);
  li.append(el("small", `${{ operator: "You", agent: "Agent", body: "The body" }[r.who]} · ${r.on} · ${r.at.slice(0, 16).replace("T", " ")}`), r.text || "");
  if (r.file) {
    const b = el("button", r.file, "quiet");
    b.onclick = async () => {
      try {
        const a = el("a"); a.href = URL.createObjectURL(await call(`/api/file?key=${r.key}`, undefined, { file: true }));
        a.download = r.file; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      } catch (e) { $("trouble").textContent = e.message; }
    };
    li.append(el("br"), b);
  }
  return li;
}

async function say(text, more = {}) { await call("/api/say", { text, ...more }); }

async function waiting() {
  try {
    const open = (await call("/api/proposals")).filter((p) => p.status === "open");
    $("waiting").textContent = open.length ? `(${open.length})` : "";
  } catch { /* said elsewhere */ }
}

async function proposals() {
  const list = $("list"), rows = await call("/api/proposals");
  list.replaceChildren(...rows.map((p) => {
    const b = el("button", `${p.title} — ${p.status}${p.files ? `, ${p.files} file(s)` : ""}`, "quiet");
    b.onclick = () => one(p.id);
    const d = el("div", undefined, "row"); d.append(b); return d;
  }));
  if (!rows.length) list.replaceChildren(el("p", "Nothing waits for you."));
  $("one").replaceChildren();
}

async function one(id) {
  const box = $("one");
  let p;
  try { p = await call("/api/proposal", { id }); } catch (e) { box.replaceChildren(el("p", e.message, "note")); return; }
  const acts = el("div", undefined, "row");
  for (const [word, name] of [["ok", "Approve"], ["later", "Later"], ["no", "Decline"]]) {
    const b = el("button", name, word === "ok" ? "" : "quiet");
    b.onclick = async () => {
      try { await say(`${word} ${id}`, word === "ok" ? { of: id, seen: p.seen } : {}); acts.replaceChildren(el("p", `Sent: ${word} ${id}. The chat shows what came of it.`)); setTimeout(waiting, 2000); }
      catch (e) { acts.append(el("p", e.message, "note")); }
    };
    acts.append(b);
  }
  box.replaceChildren(el("h2", id), el("div", p.text, "item"), el("p", p.told.split("\n")[1] || ""),
    ...p.changes.flatMap((c) => {
      const pre = el("pre");
      for (const l of c.lines) pre.append(el("span", l, l.startsWith("+") ? "more" : l.startsWith("-") ? "less" : ""));
      return [el("h3", c.name), ...(c.watched ? [el("p", "This file keeps the agent in bounds, or runs where the bounds are kept.", "note")] : []), pre];
    }), acts);
  box.scrollIntoView();
}

function table(heads, rows) {
  const t = el("table"), h = el("tr");
  h.append(...heads.map((x) => el("th", x)));
  t.append(h, ...rows.map((r) => { const tr = el("tr"); tr.append(...r.map((x) => el("td", String(x ?? "")))); return tr; }));
  return t;
}

async function plan() {
  const p = await call("/api/plan");
  const acts = el("div", undefined, "row"), note = el("p", p.held ? `Nothing starts by itself: ${p.held}.` : "", "note");
  for (const [word, name] of p.held ? [["go", "Go on"], ["stop", "Stop what runs"]] : [["pause", "Pause"], ["stop", "Stop everything"]]) {
    const b = el("button", name, word === "go" ? "" : "quiet");
    b.onclick = async () => {
      try { await say(`/${word}`); note.textContent = "Sent. The chat shows what came of it."; setTimeout(plan, 2500); } catch (e) { note.textContent = e.message; }
    };
    acts.append(b);
  }
  $("plan").replaceChildren(acts, note,
    el("h2", "Today"), table(["At", "What", "Kind", ""], p.drives.filter((d) => d.today).map((d) => [d.at, d.name, d.kind, d.status])),
    el("h2", "It wants to be woken"), p.wakes.length ? table(["At", "For"], p.wakes.map((w) =>
      [(w.at || "").slice(5, 16).replace("T", " "), `${w.on ? `${w.on}: ` : ""}${w.note}${w.every ? ` (every ${w.every} min)` : ""}`])) : el("p", "Nothing is set."),
    el("h2", "Last breaths"), table(["Ended", "Kind", "What", "Mind", "Turns", "Written"], p.breaths.map((b) =>
      [(b.ended || "").slice(5, 16).replace("T", " "), b.kind, b.label, b.model, b.turns, b.output_tokens])));
}

async function memory() {
  const rows = await call(`/api/memory?q=${encodeURIComponent($("query").value)}`);
  $("found").replaceChildren(...(rows.length ? rows.map(entry) : [el("p", "Nothing was found.")]));
}

async function mend(what, ref, text) {
  try { $("done").textContent = (await call("/api/memory", { do: what, ref, text })).done; await memory(); }
  catch (e) { $("done").textContent = e.message; }
}

function entry(r) {
  const box = el("div", undefined, "item"), acts = el("div", undefined, "row");
  const act = (name, run, cls = "quiet") => { const b = el("button", name, cls); b.onclick = run; acts.append(b); return b; };
  box.append(el("small", [r.at, r.kind, r.ref, r.origin, r.later && `superseded by ${r.later}`].filter(Boolean).join(" · ")), el("div", r.text), acts);
  act("In its place", async () => {
    try { acts.replaceWith(el("pre", (await call(`/api/entry?ref=${encodeURIComponent(r.ref)}`)).text)); } catch (e) { $("done").textContent = e.message; }
  });
  if (!r.own) return box;
  act("Correct", () => {
    const t = el("textarea", r.text); t.rows = 3; t.setAttribute("aria-label", "As it should be");
    acts.replaceChildren(); act("Save", () => mend("correct", r.ref, t.value), ""); act("Leave it", memory); box.insertBefore(t, acts); t.focus();
  });
  act("Let it fade", () => mend("fade", r.ref));
  const gone = act("Erase", () => { gone.textContent = "Erase for good"; gone.className = ""; gone.onclick = () => mend("erase", r.ref); });
  return box;
}

const open = { proposals, plan, memory: async () => { $("query").focus(); await memory(); }, chat: async () => $("words").focus() };
for (const b of document.querySelectorAll("nav button")) b.onclick = async () => {
  for (const o of document.querySelectorAll("nav button")) { o.toggleAttribute("aria-current", o === b); $(o.dataset.tab).hidden = o !== b; }
  try { await open[b.dataset.tab](); } catch (e) { $(b.dataset.tab).append(el("p", e.message, "note")); }
};

$("enter").onsubmit = async (ev) => {
  ev.preventDefault();
  try { token = (await call("/api/enter", { passphrase: $("passphrase").value })).token; sessionStorage.setItem("token", token); $("passphrase").value = ""; $("wrong").textContent = ""; inside(); }
  catch (e) { $("wrong").textContent = e.message; }
};
$("leave").onclick = async () => { try { await call("/api/leave", {}); } finally { outside(); } };
$("look").onsubmit = async (ev) => { ev.preventDefault(); $("done").textContent = ""; try { await memory(); } catch (e) { $("done").textContent = e.message; } };
$("keep").onsubmit = async (ev) => { ev.preventDefault(); const t = $("new").value; if (t.trim()) { $("new").value = ""; await mend("keep", "", t); } };
$("say").onsubmit = async (ev) => {
  ev.preventDefault();
  const text = $("words").value;
  if (!text.trim()) return;
  try { await say(text); $("words").value = ""; } catch (e) { $("trouble").textContent = `Not sent: ${e.message}`; }
};
$("words").onkeydown = (ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("say").requestSubmit(); } };
$("file").onchange = async () => {
  const f = $("file").files[0]; $("file").value = "";
  if (!f) return;
  try { await call("/api/file", {}, { raw: f, headers: { "Content-Type": f.type || "application/octet-stream", "X-Name": encodeURIComponent(f.name) } }); }
  catch (e) { $("trouble").textContent = `Not sent: ${e.message}`; }
};
if (token) inside(); else outside();
