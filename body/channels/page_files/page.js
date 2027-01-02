"use strict";
// What the agent and others have written is only ever set as text, never as a part of the page.
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token") || "", heard = "", said = "", busy = "", run = 0, name = "Agent", unseen = 0;
const IDEAS = ["What can you do for me here?", "Every weekday at 8, tell me what the weather will be.", "Have a look at my Downloads folder and tell me what could go. Delete nothing yet."];

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

// The agent writes Markdown. As much of it as a talk needs is built here, node by node. An address is always shown: a link could call itself something else.
const MARK = /(`+)(.+?)\1|\*\*(.+?)\*\*|\*([^*\s](?:[^*]*[^*\s])?)\*(?!\w)|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>"'`)\]]+[^\s<>"'`)\].,;:!?])/g;

function inline(into, text) {
  if (text.length > 5000) { into.append(text); return into; }         // nothing that somebody would read: not worth the time it would take
  let at = 0;
  for (const m of text.matchAll(MARK)) {
    into.append(text.slice(at, m.index)); at = m.index + m[0].length;
    if (m[2]) into.append(el("code", m[2].trim()));
    else if (m[3]) inline(into.appendChild(el("strong")), m[3]);
    else if (m[4]) inline(into.appendChild(el("em")), m[4]);
    else {
      const a = el("a", m[5] || m[7]); a.href = m[6] || m[7]; a.target = "_blank"; a.rel = "noopener noreferrer";
      into.append(a);
      if (m[5] && m[5] !== m[6]) into.append(el("small", ` (${m[6]})`, "where"));
    }
  }
  into.append(text.slice(at));
  return into;
}

function markdown(text) {
  const box = el("div", undefined, "md"), lines = text.replace(/\r/g, "").split("\n");
  let p = null, lists = [];
  const end = () => { p = null; lists = []; };
  for (let k = 0; k < lines.length; k++) {
    const l = lines[k], fence = l.match(/^\s*(```+|~~~+)/);
    let m;
    if (fence) {
      const held = [];
      while (++k < lines.length && !lines[k].trim().startsWith(fence[1])) held.push(lines[k]);
      end(); box.append(el("pre", held.join("\n")));
    } else if (!l.trim()) { p = null; }
    else if ((m = l.match(/^(#{1,6})\s+(.*)/))) { end(); box.append(inline(el(m[1].length < 3 ? "h3" : "h4"), m[2])); }
    else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { end(); box.append(el("hr")); }
    else if (/^\s*\|.*\|\s*$/.test(l) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[k + 1] || "")) {
      const cells = (x) => x.trim().slice(1, -1).split("|").map((c) => c.trim()), rows = [];
      const t = el("table"), h = t.appendChild(el("tr"));
      for (const c of cells(l)) h.append(inline(el("th"), c));
      for (k++; /^\s*\|.*\|\s*$/.test(lines[k + 1] || "");) rows.push(cells(lines[++k]));
      for (const r of rows) { const tr = t.appendChild(el("tr")); for (const c of r) tr.append(inline(el("td"), c)); }
      end(); box.append(t);
    } else if ((m = l.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)/))) {
      const deep = m[1].length, kind = /\d/.test(m[2]) ? "ol" : "ul";
      while (lists.length && lists.at(-1).deep > deep) lists.pop();
      if (!lists.length || lists.at(-1).deep < deep || lists.at(-1).list.localName !== kind) {
        if (lists.length && lists.at(-1).deep === deep) lists.pop();
        const list = el(kind);
        if (kind === "ol") list.start = parseInt(m[2], 10);
        (lists.length ? lists.at(-1).list.lastElementChild : box).append(list);
        lists.push({ deep, list });
      }
      p = inline(lists.at(-1).list.appendChild(el("li")), m[3]);
    } else if (lists.length && /^\s/.test(l)) { const li = lists.at(-1).list.lastElementChild; li.append(el("br")); inline(li, l.trim()); }
    else if ((m = l.match(/^\s*>\s?(.*)/))) { if (!p || p.localName !== "blockquote") { end(); p = box.appendChild(el("blockquote")); } else p.append(el("br")); inline(p, m[1]); }
    else if (p && !lists.length && p.localName === "p") { p.append(el("br")); inline(p, l); }
    else { end(); p = inline(box.appendChild(el("p")), l); }
  }
  return box;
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
  const mine = ++run;
  $("words").focus();
  call("/api/state").then((s) => { name = s.name; $("name").textContent = name; titled(); }).catch(() => {}).finally(() => { if (mine === run) { follow(mine); waiting(); } });
}

function titled() { document.title = (unseen ? `(${unseen}) ` : "") + name; }
document.addEventListener("visibilitychange", () => { if (!document.hidden) { unseen = 0; titled(); } });

async function follow(mine) {
  let first = true;
  while (mine === run) {
    try {
      const got = await call(`/api/chat?heard=${heard}&said=${said}&busy=${encodeURIComponent(busy)}${first ? "" : "&wait=1"}`);
      if (mine !== run) return;
      const fresh = first;
      heard = got.heard; said = got.said; busy = got.busy; first = false;
      $("busy").textContent = busy ? `working: ${busy}` : "";
      $("trouble").textContent = "";
      const rows = $("rows"), talk = $("talk"), down = talk.scrollHeight - talk.scrollTop - talk.clientHeight < 80;
      for (const r of got.rows) rows.append(line(r));
      if (got.rows.length) { if (down) talk.scrollTop = talk.scrollHeight; waiting(); }
      if (document.hidden && !fresh) { unseen += got.rows.filter((r) => r.who !== "operator").length; titled(); }
      $("welcome").hidden = rows.children.length > 0;
    } catch (e) {
      if (mine !== run) return;
      $("trouble").textContent = `The runtime can't be reached (${e.message}). Trying again.`;
      await new Promise((ok) => setTimeout(ok, 3000));
    }
  }
}

function line(r) {
  const li = el("li", undefined, r.who);
  li.append(el("small", `${{ operator: "You", agent: name, body: "Runtime" }[r.who]} · ${r.on} · ${r.at.slice(0, 16).replace("T", " ")}`), r.who === "agent" ? markdown(r.text || "") : r.text || "");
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
    $("waiting").textContent = open.length || "";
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
  t.append(...(heads.length ? [h] : []), ...rows.map((r) => { const tr = el("tr"); tr.append(...r.map((x) => el("td", String(x ?? "")))); return tr; }));
  return t;
}

const KINDS = { self: "agent", housekeeping: "background job", script: "script", drive: "scheduled task", conversation: "message" };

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
    el("h2", "Today"), table(["At", "What", "Kind", ""], p.drives.filter((d) => d.today).map((d) => [d.at, d.name, KINDS[d.kind] || d.kind, d.status])),
    el("h2", "Reminders it has set"), p.wakes.length ? table(["At", "For"], p.wakes.map((w) =>
      [(w.at || "").slice(5, 16).replace("T", " "), `${w.on ? `${w.on}: ` : ""}${w.note}${w.every ? ` (every ${w.every} min)` : ""}`])) : el("p", "Nothing is set."),
    el("h2", "Recent runs"), table(["Ended", "Kind", "What", "Model", "Turns", "Tokens written"], p.breaths.map((b) =>
      [(b.ended || "").slice(5, 16).replace("T", " "), KINDS[b.kind] || b.kind, b.label, b.model, b.turns, b.output_tokens])));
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
  const act = (name, run, cls = "quiet") => { const b = el("button", name, cls); b.onclick = async () => { b.disabled = true; try { await run(); } finally { b.disabled = false; } }; acts.append(b); return b; };
  box.append(el("small", [r.at, r.kind, r.ref, r.origin, r.later && `superseded by ${r.later}`].filter(Boolean).join(" · ")), el("div", r.text), ...(r.since ? [el("small", r.since)] : []), acts);
  act("In context", async () => {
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

async function skills() {
  const s = await call("/api/skills"), box = $("skills"), note = el("p", "", "note");
  const act = (into, label, what, k, cls = "quiet") => {
    const b = el("button", label, cls);
    b.onclick = async () => { try { await call("/api/skill", { do: what, name: k.name }); await skills(); } catch (e) { note.textContent = e.message; } };
    into.append(b);
  };
  const card = (k, where, facts, acts) => {
    const d = el("div", undefined, "item"), row = el("div", undefined, "row"), read = el("button", "Read", "quiet");
    read.onclick = async () => {
      try {
        const got = await call(`/api/skill?where=${where}&name=${encodeURIComponent(k.name)}`);
        read.replaceWith(); d.append(el("pre", got.text), ...(got.beside.length ? [el("small", `Beside it: ${got.beside.join(", ")}`)] : []));
      } catch (e) { note.textContent = e.message; }
    };
    row.append(read); acts(row);
    d.append(el("h3", k.name), el("div", k.when), ...facts.filter(Boolean).map((f) => el("small", f)), row);
    return d;
  };
  const part = (title, rows, none) => [el("h2", title), ...(rows.length ? rows : none ? [el("p", none)] : [])];
  box.replaceChildren(note,
    el("p", "A skill is how a thing is done, worked out once and kept, so that the next time is easier. The agent keeps one when something took several tries or comes back. Once a week a background job looks through a month of work for more.", "soft"),
    ...(s.drafts.length ? part("Drafts", s.drafts.map((k) => card(k, "drafts", [k.from && `Done on ${k.from}`, k.change && "It has a skill of this name. What is new in this one is for the agent to put into its own."],
      (row) => { if (!k.change) act(row, "Accept", "take", k, ""); act(row, "Decline", "aside", k); }))) : []),
    ...part("In use", s.live.map((k) => card(k, "live", [`Opened ${k.opened === 1 ? "once" : `${k.opened} times`} in 30 days${k.last ? `, last on ${k.last}` : ""} · since ${k.made}${k.idle ? " · not opened for a month" : ""}`,
      k.from && `From: ${k.from}`, k.trial && `Trial: ${k.trial.split("\n").at(-1)}`], (row) => act(row, "Retire", "aside", k))), "None yet."),
    ...(s.aside.length ? part("Retired", s.aside.map((k) => card(k, "aside", [], (row) => act(row, "Bring back", "back", k)))) : []));
}

async function exam(minds, now) {
  const s = await call("/api/exam"), box = $("exam") || el("div"), g = s.going, note = el("p", "", "soft");
  box.id = "exam"; note.setAttribute("role", "status");
  const out = [el("p", "See what another model would lose, before you switch or after. Everyday messages are made from the agent's own rules, memories, skills and promises. The current model and the other one answer them in a copy of its home, where nothing is sent and nothing is kept, and the grader doesn't know whose answers they are.", "soft")];
  if (g.doing) out.push(el("p", `Running with ${g.to} since ${g.since.slice(11, 16)}. Now: ${g.doing}${g.of ? `, ${g.did} of ${g.of}` : ""}.`));
  else {
    if (g.trouble) out.push(el("p", `The last exam failed: ${g.trouble}.`, "note"));
    const f = el("form", undefined, "field"), c = el(minds.length ? "select" : "input"), b = el("button", "Start the exam", "quiet");
    for (const [value, text] of minds) { const o = el("option", text); o.value = value; c.append(o); }
    c.setAttribute("aria-label", "Model to test"); c.value = minds.length ? (minds.find(([v]) => v !== now) || minds[0])[0] : "";
    f.append(el("span", `Model to test. Up to ${s.most} short runs, one after another. They count towards your account's limit.`), c, b);
    f.onsubmit = async (ev) => { ev.preventDefault(); b.disabled = true; try { await call("/api/exam", { to: c.value }); await exam(minds, now); } catch (e) { note.textContent = e.message; note.className = "note"; b.disabled = false; } };
    out.push(f);
  }
  if (s.last.report) {
    const d = el("details", undefined, "all");
    d.append(el("summary", `Last result (${s.last.at.slice(0, 10)}${s.last.to ? `, ${s.last.to}` : ""})`), el("pre", s.last.report)); out.push(d);
  }
  box.replaceChildren(...out, note);
  if (g.doing) setTimeout(() => { if (box.isConnected && !$("settings").hidden) exam(minds, now).catch(() => {}); }, 15000);
  return box;
}

async function settings(done = "") {
  const s = await call("/api/state"), box = $("settings"), note = el("p", done, "soft"), wasOpen = !!box.querySelector("details.all[open]");
  note.setAttribute("role", "status");
  const set = async (what, value, which = "") => { try { await settings((await call("/api/set", { what, which, value })).done); } catch (e) { note.textContent = e.message; note.className = "note"; } };
  const choice = (label, what, now, rows) => {
    const l = el("label", label, "field"), c = el("select");
    for (const [value, text] of rows) { const o = el("option", text); o.value = value; o.selected = value === now; c.append(o); }
    c.onchange = () => set(what, c.value); l.append(c);
    return l;
  };
  const typed = (label, now, run) => {
    const f = el("form", undefined, "field"), i = el("input");
    i.value = now; i.setAttribute("aria-label", label); f.append(el("span", label), i, el("button", "Set", "quiet"));
    f.onsubmit = (ev) => { ev.preventDefault(); run(i.value); };
    return f;
  };
  const facts = (rows) => table([], rows.filter((r) => r[1] !== undefined && r[1] !== ""));
  const out = [note];
  if (s.day && s.mind) {
    const d = s.day, m = s.mind, acts = el("div", undefined, "row");
    for (const [word, label] of d.held ? [["go", "Go on"]] : [["pause", "Pause"]]) {
      const b = el("button", label, word === "go" ? "" : "quiet");
      b.onclick = async () => { try { await say(`/${word}`); setTimeout(() => settings("The chat shows what came of it."), 2000); } catch (e) { note.textContent = e.message; } };
      acts.append(b);
    }
    out.push(el("h2", "Status"), facts([["Now", busy || "idle until a message or the next task"], ["Paused", d.held && `nothing starts by itself: ${d.held}`], ["Today", `${d.breaths} runs, ${d.used.toLocaleString("en")} tokens`],
      ["Messages waiting", d.waiting || ""], ["Usage limit", m.capped && `reached; tried again at ${m.capped}`], ["Sign-in", m.signin],
      ...(s.channels || []).map((c) => [c.label, c.trouble ? `no messages come in: ${c.trouble}` : `works${c.approves ? "" : "; can't approve proposals there"}`]), ["Backup", s.copies && s.copies.there],
      ["Version", s.body && s.body.version], ["Agent home", s.home]]), ...(s.copies && s.copies.trouble ? [el("p", `${s.copies.trouble}.`, "note")] : []), acts);
    const long = s.lasting || {}, part = (title, rows) => rows && rows.length ? [el("h3", title), table([], rows)] : [];
    const going = [...part("Projects, and what comes next", long.projects), ...part("Running beside it", (long.side || []).map((t) => [t])),
      ...part("Promised, and the day by which", long.owes), ...part("Expected, and the day on which it is looked at", long.expects), ...part("Uncertain", (long.unsure || []).map((t) => [t]))];
    if (going.length) out.push(el("h2", "Long work"), ...going, ...(long.record ? [el("p", long.record, "soft")] : []));
    const minds = Object.entries(m.minds).map(([short, full]) => [full, `${short} (${full})`]);
    if (m.chosen && !minds.some(([full]) => full === m.chosen)) minds.push([m.chosen, m.chosen]);
    out.push(el("h2", "Model"), el("p", `Runs on ${m.engine}. Changes apply from the next run on. The agent can change these itself, too.`, "soft"),
      Object.keys(m.minds).length ? choice("Model", "mind", m.chosen, [["", `default (${m.usual || "the engine's own choice"})`], ...minds])
        : typed(`Model, by its exact name. Empty: the default (${m.usual || "the engine's own choice"})`, m.chosen, (v) => set("mind", v)),
      choice("Effort", "effort", m.effort, [["", "set per task"], ...m.efforts.map((e) => [e, e])]));
    out.push(typed("Daily token limit. Once it is reached, nothing more starts by itself, and you still get answers. 2M is two million, 0 is no limit.", d.limit, (v) => set("limit", v)),
      typed("Quiet hours for reminders that a sign-in is ending, such as 23-8. When the agent itself may write is between you two: tell it in the chat.", d.quiet, (v) => set("quiet", v)),
      el("h2", "Model exam"), await exam(minds, m.now || m.chosen || m.usual));
  }
  if (s.parts) {
    out.push(el("h2", "Prompt aids"), el("p", "Reminders and overviews that help the model along. Each is there because something went wrong without it, and costs tokens in every session. A stronger model may do as well without. Changes apply from the next session on.", "soft"), ...(s.parts.trouble ? [el("p", s.parts.trouble, "note")] : []));
    const all = el("details", undefined, "all");
    all.open = wasOpen; all.append(el("summary", `${s.parts.rows.filter((p) => p.on).length} of ${s.parts.rows.length} are on`));
    out.push(all);
    for (const p of s.parts.rows) {
      const d = el("div", undefined, "switch"), l = el("label"), c = el("input"), more = el("details");
      c.type = "checkbox"; c.checked = p.on; c.onchange = () => set("part", c.checked ? "on" : "off", p.name);
      l.append(c, ` ${p.what}`);
      more.append(el("summary", "why"), el("p", `Without it: ${p.why}.`), el("p", p.shown ? `Tested: ${p.shown}.` : "Not tested yet."));
      d.append(l, more); all.append(d);
    }
  }
  out.push(el("h2", "Chat commands"), table([], s.words));
  if (s.lately && s.lately.length) out.push(el("h2", "Recent errors"), el("pre", s.lately.join("\n")));
  if (s.unread) out.push(el("p", `Could not be read: ${s.unread}`, "note"));
  out.push(el("h2", "Changed in the setup"), el("p", "Keys, channels (Telegram on your phone, say) and who you are can only be changed with the setup: setup.cmd or setup.sh in the folder of the runtime. Keys are typed there and never into a page or a chat."));
  box.replaceChildren(...out);
}

const open = { proposals, plan, skills, settings: () => settings(), memory: async () => { $("query").focus(); await memory(); }, chat: async () => $("words").focus() };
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
for (const i of IDEAS) { const b = el("button", i, "quiet"); b.onclick = () => { $("words").value = i; $("words").focus(); }; $("ideas").append(b); }
if (token) inside(); else outside();
