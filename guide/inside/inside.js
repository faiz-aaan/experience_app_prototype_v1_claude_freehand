// The "How it thinks" panel. Python sends plain data about each step, and this turns it into words anyone can follow.
// "Technical" adds the exact inputs, numbers and results to the same steps.

const COLOUR = { heard: "#f6f6f0", memory: "#ff8fb8", think: "#ff8a5c", search: "#d2e85a", web: "#ffc93c", screen: "#9fd0ff", problem: "#ff6b4a" };
// What each tool is, in words: while it runs, once it's done, and as a decision.
const TOOL = {
  find_places: ["Searching for places", "Searched for places", "search for places", "search"],
  plan_stops: ["Planning the stops", "Planned the stops", "plan several stops", "screen"],
  find_stop: ["Searching for one stop", "Searched for one stop", "search for one stop", "search"],
  update_plan: ["Updating the plan", "Updated the plan", "update the plan", "screen"],
  look_up_names: ["Looking up the names from the web", "Looked up the names from the web", "look up names", "search"],
  check_place: ["Looking closer", "Looked closer at a few places", "look closer at a place", "search"],
  search_web: ["Searching the web", "Searched the web", "search the web", "web"],
  offer_styles: ["Choosing style cards", "Put style cards on the screen", "show you style cards", "screen"],
  show: ["Changing the screen", "Changed what's on the screen", "change what's on the screen", "screen"],
  remember: ["Saving to memory", "Saved something about you", "save something about you", "memory"],
  forget: ["Removing from memory", "Forgot something", "forget something", "memory"],
  log_visit: ["Saving to memory", "Saved a place to your list", "save a place to your list", "memory"],
};
const KIND = { name: "Name", diet: "Diet", allergy: "Allergy", like: "Likes", dislike: "Dislikes", budget: "Budget", home_area: "Home area",
  work_area: "Work area", about: "About you", planned: "Plans to go", visited: "Has been to", "turned down": "Said no to", skipped: "Didn't go" };
const panels = new WeakMap();

function el(tag, props = {}, ...children) {
  const { style, ...rest } = props;
  const node = Object.assign(document.createElement(tag), rest);
  for (const [k, v] of Object.entries(style || {})) node.style.setProperty(k, v);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}
const text = (tag, textContent, className = "") => el(tag, { textContent, className });
const secs = (s) => `${s < 0.05 ? "0" : s.toFixed(1)} s`;
const usd = (x) => `$${x.toFixed(4)}`;
const many = (n, one, more = `${one}s`) => `${n.toLocaleString("en-IN")} ${n === 1 ? one : more}`;
const signed = (n) => `${n > 0 ? "+" : "−"}${Math.abs(n).toFixed(1)}`;
const and = (list) => list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list.at(-1)}`;

const block = (title, aside, ...rest) => el("div", {}, title ? el("h3", {}, title, aside ? el("em", {}, ` ${aside}`) : null) : null, ...rest);
const chips = (rows) => el("div", { className: "chips" }, rows.map((r) => Array.isArray(r) ? el("span", {}, text("i", `${r[0]}: `), r[1]) : text("span", r)));
const table = (rows) => el("table", {}, rows.filter((r) => r[1] !== undefined && r[1] !== null && r[1] !== "").map((r) => el("tr", {}, text("td", r[0]), text("td", String(r[1])))));
const raw = (value) => text("pre", typeof value === "string" ? value : JSON.stringify(value, null, 2));
const quote = (words, by = "") => el("div", { className: "quote" }, by ? text("small", by) : null, words);

// Searching: what was asked of whom, what was dropped and why, and who came out on top.
function searchBlocks(s) {
  const out = [];
  if (s.filters) out.push(block("Filters it used", "", chips(s.filters)));
  if (s.memory_used?.length) out.push(block("What your memory changed", "", s.memory_used.map(([what, does]) => quote(does, what))));
  if (s.google?.length) {
    out.push(block("Typed into Google", "", s.google.map((g) => quote(g.phrase, g.state === "live" ? "Waiting for Google…"
      : g.state === "failed" ? "Google didn't answer" : `${many(g.found, "place")} in ${secs(g.seconds)}. This one ${g.why === "what was asked" ? "is what was asked for" : g.why}.`))));
  } else if (s.google_on === false) out.push(block("Google", "", text("p", "Not connected, so it used its own list.", "say")));
  if (s.checked !== undefined) {
    let left = s.checked;
    const wide = (n) => ({ width: `${(n / Math.max(1, s.checked)) * 100}%` });
    const rows = [text("b", left.toLocaleString("en-IN")), el("div", {}, el("i", { style: wide(left) }), s.google?.length ? (s.own ? "places from Google and its own list" : "places from Google") : "places on its own list")];
    for (const [why, n] of s.dropped) {
      left -= n;
      rows.push(text("b", `−${n.toLocaleString("en-IN")}`), el("div", {}, el("i", { style: wide(left) }), why));
    }
    rows.push(text("b", String(s.kept)), text("div", "on your list", "end"));
    out.push(block("How it narrowed them down", "", el("div", { className: "rows funnel" }, rows)));
    if (s.widened) out.push(text("p", "Too few were close by, so it looked across the whole city.", "say"));
  }
  if (s.picks?.length) {
    out.push(block("Top scores", "The AI picks from the list. Open one for its points.", el("div", { className: "rows" }, s.picks.slice(0, 5).map((p, i) => {
      const facts = [p.lane, p.area, p.km !== null ? `${p.km} km` : "", p.rating ? `${p.rating} stars from ${p.ratings?.toLocaleString("en-IN")}` : ""].filter(Boolean);
      return el("details", { className: "pickrow" }, el("summary", {}, text("span", String(i + 1)), text("b", p.name), text("span", `${p.points.toFixed(1)} points`), text("small", facts.join(" · "))),
        el("div", { className: "pts" }, p.parts.flatMap(([why, n]) => [text("span", why), text("span", signed(n))]),
          text("span", "Total", "sum"), text("span", p.points.toFixed(1), "sum")));
    }))));
  }
  return out;
}

function changeWords(c) {
  const what = KIND[c.kind] || c.kind;
  if (c.did === "forgot") return `${what}: removed. The words are gone from the log too.`;
  if (c.did === "changed") return `${what}: “${c.was}” became “${c.value}”`;
  if (c.did === "kept") return `${what}: ${c.value}. It knew this already.`;
  return `${what}: ${c.value}`;
}

// One step in words: colour, title, one line, then blocks for everyone and blocks for technical readers.
function describe(s) {
  const live = s.state === "live";
  const tech = [];
  if (s.kind === "heard") {
    const how = { opened: "You opened the app", tapped: "You tapped the screen", spoken: "You said" }[s.how] || (s.how === "typed" ? "You typed" : "You said");
    tech.push(table([["Language", s.language], ["Speech recognition is sure", s.sure ? `${Math.round(s.sure * 100)}%` : ""], ["Time to turn speech into words", s.listened ? secs(s.listened) : ""]]));
    return { c: "heard", title: how, line: s.text && `“${s.text}”`, body: [], tech };
  }
  if (s.kind === "recall") {
    const known = [s.facts ? many(s.facts, "fact") : "", s.visits ? many(s.visits, "place") : ""].filter(Boolean);
    const line = `${known.length ? `Knows ${and(known)} about you.` : "Nothing saved about you yet."} ${s.fresh ? "New chat, so it read its saved memory first." : "It still has this chat in mind."}`;
    if (s.situation) tech.push(block("Added to your words", "", raw(s.situation)));
    tech.push(table([["Earlier messages sent along", s.earlier]]));
    return { c: "memory", title: "Checked its memory", line: live ? "" : line, body: s.remembered ? [block("What it was told about you", "", raw(s.remembered))] : [], tech };
  }
  if (s.kind === "think") {
    const tools = (s.tools || []).map((t) => TOOL[t.name]?.[2] || t.name);
    const title = live ? (s.text ? "Writing" : "Thinking") : s.state === "stopped" ? "Stopped, because you spoke" : s.state === "failed" ? "The AI didn't answer"
      : tools.length ? `Decided to ${and([...new Set(tools)])}` : "Wrote the answer";
    const t = s.tokens;
    tech.push(table([["Model", s.model], ["Effort", s.effort], ["Messages sent", s.history], ["Tokens read", t && `${t.new.toLocaleString("en-IN")} new, ${t.reused.toLocaleString("en-IN")} reused from cache`],
      ["Tokens written", t && t.written.toLocaleString("en-IN")], ["Cost", s.cost !== undefined ? usd(s.cost) : ""], ["Stopped because", s.stop]]));
    if (s.tools?.length) tech.push(block("Exact tool calls", "", raw(s.tools)));
    return { c: "think", title, line: s.text && `“${s.text.trim()}”`, body: s.thought ? [block("Its thinking", "summed up by the AI itself", quote(s.thought))] : [], tech, open: Boolean(s.thought) };
  }
  if (s.kind === "noted") {
    const line = [s.lines ? `Kept ${many(s.lines, "line")} of this chat for next time.` : "", s.suggested?.length ? `Noted that it suggested ${and(s.suggested)}, so it won't repeat them soon.` : ""].filter(Boolean).join(" ");
    return { c: "memory", title: "Updated its notes", line, body: [], tech };
  }
  if (s.kind === "problem") return { c: "problem", title: "Something went wrong", line: s.what, body: [], tech };

  const [doing, done, , c] = TOOL[s.tool] || ["Using a tool", "Used a tool", "", "think"];
  const a = s.input || {};
  const r = s.result || {};
  let line = "";
  let body = [];
  let title = live ? doing : done;
  if (s.tool === "plan_stops") {
    line = `${and((a.stops || []).map((x) => x.what))}, all at the same time.`;
    if (s.names) {
      body = [block("Goes well together", "", chips(s.names)), text("p", `It tried every combination of the top five places at each stop. This one is high on each list with little travel, about ${s.km} km in all.`, "say")];
      if (s.again?.length) body.push(text("p", `The first results for ${and(s.again)} were far away, so it looked again closer to the first stop.`, "say"));
    }
  } else if (s.tool === "update_plan") {
    if (s.names) body = [chips(s.names)];
  } else if (s.tool === "find_places" || s.tool === "find_stop" || s.tool === "look_up_names") {
    if (s.tool === "find_stop") title = `${live ? "Searching" : "Searched"} for ${a.what.toLowerCase()}`;
    line = s.checked === undefined ? `Looking for ${a.query || and(a.names || []) || "anything good"}` : `${many(s.kept, "place")} made the list, out of ${many(s.checked, "place")} looked at.`;
    body = searchBlocks(s);
  } else if (s.tool === "check_place") {
    line = `Wanted to know: ${a.question}`;
    const reviews = (r.places || []).reduce((n, p) => n + (p.reviews_used || 0), 0);
    body = [block("Places", "", chips(s.names || []))];
    if (r.places) body.push(text("p", reviews ? `Read ${many(reviews, "Google review")}.` : "Google sent no reviews, so it used the other details.", "say"));
  } else if (s.tool === "search_web") {
    line = a.question;
    if (r.notes) body.push(block("What it found", "", quote(r.notes)));
    if (r.sites?.length) body.push(block("Sites it read", "", chips(r.sites)));
    if (s.cost) tech.push(table([["Cost", usd(s.cost)]]));
  } else if (s.tool === "offer_styles") {
    line = a.title;
    if (r.on_screen) body = [chips(r.on_screen)];
  } else if (s.tool === "show") {
    line = a.kind === "clear" ? "Cleared the screen" : a.title;
    if (s.names || a.lines) body = [chips(s.names || a.lines)];
  } else if (s.change) {
    line = changeWords(s.change);
  }
  const bad = r.error || (s.state === "failed" ? s.problem : "");
  if (bad) {
    title = `${doing} didn't work`;
    body.unshift(text("p", bad, "bad"));
  }
  if (s.change) tech.push(table([["Stored in", s.change.ref.startsWith("fact") ? "facts table" : "visits table"], ["Row", s.change.ref.split(" ")[1]], ["What happened", s.change.did]]));
  tech.push(block("Exact input", "", raw(a)));
  if (s.result) tech.push(block("Exact result, as the AI got it", "", raw(JSON.stringify(s.result, null, 2).slice(0, 9000))));
  return { c, title, line, body, tech, open: c === "search" };
}

class Panel {
  constructor(parent, send) {
    this.open = new Map(); // what they opened or closed by hand
    this.runs = new Map();
    this.view = this.saved("view", "simple");
    this.tab = "steps";
    this.main = el("main", { tabIndex: 0 });
    this.tabs = this.choice(["steps", "Steps"], ["memory", "Memory"], "tab");
    this.views = this.choice(["simple", "Simple"], ["technical", "Technical"], "view");
    parent.append(el("aside", { className: "panel", ariaLabel: "How it thinks" }, el("header", {}, el("div", { className: "head" }, text("h2", "How it thinks"),
      el("button", { type: "button", className: "close", ariaLabel: "Close", textContent: "×", onclick: () => send("close", Date.now()) })),
    el("div", { className: "bar" }, this.tabs, this.views)), this.main));
    this.list = el("div");
    this.memory = el("div");
    this.timer = setInterval(() => this.tick(), 100);
  }

  saved(name, otherwise) {
    try {
      return localStorage.getItem(`food-guide-inside-${name}`) || otherwise;
    } catch {
      return otherwise;
    }
  }

  choice(one, two, field) {
    const box = el("div", { className: "pick", role: "group" });
    for (const [value, label] of [one, two]) {
      const b = el("button", { type: "button", textContent: label, ariaPressed: String(this[field] === value) });
      b.onclick = () => {
        this[field] = value;
        for (const x of box.children) x.ariaPressed = String(x === b);
        try {
          localStorage.setItem(`food-guide-inside-${field}`, value);
        } catch { /* it's only a preference */ }
        this.runs.clear();
        this.list.replaceChildren();
        this.memoryKey = "";
        this.draw();
        if (field === "tab") this.main.scrollTop = 0;
      };
      box.append(b);
    }
    return box;
  }

  update(data) {
    this.data = data;
    this.got = performance.now();
    this.draw();
  }

  draw() {
    if (!this.data) return;
    const { traces, memory } = this.data;
    const shown = this.tab === "steps" ? this.list : this.memory;
    if (this.main.firstChild !== shown) this.main.replaceChildren(shown);
    // A dot on the tab when the memory changed while they were looking at the steps.
    const newest = memory?.changes[0]?.id || 0;
    this.seen = this.tab === "memory" || this.seen === undefined ? newest : this.seen;
    this.tabs.children[1].classList.toggle("fresh", newest > this.seen);
    if (this.tab === "memory") this.drawMemory(memory);
    else this.drawRuns(traces);
  }

  // Steps
  drawRuns(traces) {
    if (!traces.length) {
      this.list.replaceChildren(text("p", "Say or type something. Each step shows up here while it happens.", "empty"));
      return;
    }
    this.list.querySelector(".empty")?.remove();
    const keep = new Set(traces.map((t) => t.number));
    for (const [n, run] of this.runs) if (!keep.has(n)) { run.root.remove(); this.runs.delete(n); }
    traces.forEach((t, i) => this.drawRun(t, i === traces.length - 1));
  }

  drawRun(t, latest) {
    let run = this.runs.get(t.number);
    if (!run) {
      const head = el("button", { type: "button" });
      run = { root: el("div", { className: "run" }, head), head, inner: el("div"), steps: new Map(), was: null };
      head.onclick = () => {
        this.open.set(`run${t.number}`, run.inner.hidden);
        run.key = "";
        this.draw();
      };
      run.root.append(run.inner);
      this.runs.set(t.number, run);
      this.list.prepend(run.root); // the newest on top
    }
    run.trace = t;
    const open = this.open.get(`run${t.number}`) ?? latest;
    const key = JSON.stringify([open, latest, t.done, t.steps]);
    if (key === run.key) return;
    run.key = key;
    run.inner.hidden = !open;
    run.head.ariaExpanded = String(open);
    const heard = t.steps.find((s) => s.kind === "heard");
    const searches = t.steps.filter((s) => ["find_places", "find_stop", "look_up_names", "search_web"].includes(s.tool)).length;
    run.clock = text("span", t.done ? secs(t.seconds) : "", "time");
    const foot = t.done ? [t.stopped ? "Stopped early" : t.first_words !== null ? `First words after ${secs(t.first_words)}` : "", many(t.steps.length, "step"), searches ? many(searches, "search", "searches") : "", usd(t.cost)] : ["Working on it"];
    run.head.replaceChildren(text("b", heard?.text || "You opened the app"), run.clock, text("span", foot.filter(Boolean).join(" · ")));
    if (!open) return;
    if (!run.list) {
      run.line = el("div", { className: "line", ariaHidden: "true" });
      run.scale = text("span", "");
      run.list = el("ol");
      run.inner.append(run.line, el("div", { className: "scale" }, text("span", "0 s"), run.scale), run.list);
    }
    t.steps.forEach((s, i) => this.drawStep(run, s, i, t.number));
    this.drawLine(run);
  }

  drawStep(run, s, i, number) {
    const id = `${number}.${s.id}`;
    const old = run.steps.get(s.id);
    const key = JSON.stringify([s, this.open.get(id), this.view]);
    if (old?.key === key) return;
    const d = describe(s);
    const technical = this.view === "technical";
    const body = [...d.body, ...(technical ? d.tech.filter((n) => n.childElementCount || n.tagName === "PRE") : [])];
    const open = body.length > 0 && (this.open.get(id) ?? Boolean(d.open));
    const time = text("span", s.end === null ? "" : secs(s.end - s.start));
    const node = el("li", { className: `step ${s.state}${old ? "" : " new"}`, style: { "--c": COLOUR[d.c] } }, text("span", String(i + 1), "dot"),
      el("div", {}, el("div", { className: "title" }, d.title, time), d.line ? text("p", d.line, "say") : null,
        body.length ? el("button", { type: "button", className: "more", textContent: open ? "Hide details" : "Show details", ariaExpanded: String(open),
          onclick: () => { this.open.set(id, !open); run.key = ""; this.draw(); } }) : null,
        open ? el("div", { className: "body" }, body) : null));
    if (old) {
      // Keep opened places open, and keep the keyboard where it was.
      const opened = [...old.node.querySelectorAll("details")].map((x) => x.open);
      node.querySelectorAll("details").forEach((x, n) => { x.open = Boolean(opened[n]); });
      const focused = old.node.contains(old.node.getRootNode().activeElement);
      old.node.replaceWith(node);
      if (focused) node.querySelector(".more")?.focus({ preventScroll: true });
    } else run.list.append(node);
    run.steps.set(s.id, { key, node, time, step: s });
  }

  // Where the time went: one bar for each step, side by side when they ran together.
  drawLine(run) {
    const t = run.trace;
    const now = t.done ? t.seconds : t.now + (performance.now() - this.got) / 1000;
    const total = Math.max(now, 0.1);
    const lanes = [];
    run.line.replaceChildren(...t.steps.map((s) => {
      const end = s.end ?? now;
      let lane = lanes.findIndex((until) => until <= s.start + 0.005);
      if (lane < 0) lane = lanes.length;
      lanes[lane] = end;
      const bar = el("i", { title: `${describe(s).title}, ${secs(end - s.start)}`, style: { "--c": COLOUR[describe(s).c], left: `${(s.start / total) * 100}%`, width: `calc(${((end - s.start) / total) * 100}% - 2px)`, top: `${lane * 10}px` } });
      bar.onclick = () => run.steps.get(s.id)?.node.scrollIntoView({ block: "center", behavior: "smooth" });
      return bar;
    }));
    run.line.style.setProperty("--lanes", Math.max(1, lanes.length));
    run.scale.textContent = secs(now);
  }

  tick() {
    if (!this.main.isConnected) {
      this.gone = (this.gone || 0) + 1;
      if (this.gone > 20) clearInterval(this.timer);
      return;
    }
    this.gone = 0;
    for (const run of this.runs.values()) {
      if (run.trace.done || !run.list) continue;
      const now = run.trace.now + (performance.now() - this.got) / 1000;
      run.clock.textContent = secs(now);
      for (const { step, time } of run.steps.values()) if (step.end === null) time.textContent = secs(now - step.start);
      this.drawLine(run);
    }
  }

  // Memory
  drawMemory(m) {
    const key = JSON.stringify([m, this.view]);
    if (key === this.memoryKey) return;
    this.memoryKey = key;
    if (!m) {
      this.memory.replaceChildren(text("p", "Say hello first. What it learns about you shows up here.", "empty"));
      return;
    }
    const technical = this.view === "technical";
    const last = m.changes.find((c) => c.did !== "forgot" && c.value);
    const known = this.known;
    this.known = new Set([...m.facts.map((f) => `f${f.id}${f.value}`), ...m.places.map((p) => `p${p.id}${p.value}`), ...m.changes.map((c) => `c${c.id}`)]);
    const fresh = (id) => known && !known.has(id) ? " flash" : "";
    const step = (n, c, title, line) => el("li", { className: "step", style: { "--c": COLOUR[c] } }, text("span", String(n), "dot"), el("div", {}, text("div", title, "title"), text("p", line, "say")));
    const guide = last?.by === "guide";
    const flow = el("section", {}, text("h2", "How something gets saved"), text("p", last ? "This is the last thing it saved." : "An example. The real one shows up here after the first save."),
      el("ol", { className: "flow" },
        step(1, "heard", last?.by === "you" ? "You did something" : "You say something", last ? (last.why ? (guide ? `“${last.why}”` : last.why) : "") : "“I'm vegetarian”"),
        step(2, "think", last?.by === "you" ? "No AI needed" : "The AI spots a lasting fact", last?.by === "you" ? "A tap is saved straight away." : `It asks the app to save ${last ? `“${KIND[last.kind] || last.kind}: ${last.value}”` : "“Diet: vegetarian”"}. Small talk isn't saved as a fact.`),
        step(3, "memory", "The app files it", last?.did === "changed" ? `It replaced “${last.was}” with “${last.value}”.` : last?.did === "kept" ? "It was there already, so nothing was doubled." : "It adds it. You have only one diet, name, budget and home, so a new one replaces the old one. Likes add up."),
        step(4, "search", "It's used from then on", last ? this.use(m, last) : "Every search drops places without vegetarian food.")),
      technical ? table([["Kept in", `${m.file}, a SQLite file on this computer`], ["Tables", "facts, visits, suggested, talk, changes"], ["Read by the AI", "once, when a chat starts"], ["Read by searches", "fresh, every time"]]) : null);

    const row = (x, mark) => el("div", { className: `fact${fresh(mark + x.id + x.value)}` }, el("b", {}, text("i", `${KIND[x.kind] || x.kind}: `), x.value, x.rating ? `, ${x.rating}/5` : ""), text("span", technical ? `row ${x.id}` : x.at),
      x.note ? text("p", `You said: ${x.note}`) : null, text("p", x.used));
    const now = el("section", {}, text("h2", "What it remembers now"), text("p", "Kept until you remove it under You, at the top."),
      m.facts.length || m.places.length ? null : text("p", "Nothing about you yet.", "say"),
      m.facts.length ? text("h3", "About you") : null, m.facts.map((f) => row(f, "f")),
      m.places.length ? text("h3", "Your places") : null, m.places.map((p) => row(p, "p")),
      m.suggested.length ? [text("h3", "Suggested in the last 21 days, so ranked lower"), chips(m.suggested.slice(0, 20))] : null,
      m.talk.length ? [text("h3", "The last lines of your chats, read when a new chat starts"), el("div", { className: "body" }, el("div", {}, m.talk.map((t) => quote(t.text, t.who === "them" ? "You" : "Guide"))))] : null);

    const chat = el("section", {}, text("h2", "What it keeps only for this chat"), text("p", "Gone when you close or reload the page."),
      chips([["Messages it can look back on", String(m.chat.messages)], ["Places already shown, so it can skip them", String(m.chat.shown)]]));

    const who = { you: "By you", guide: "By the guide" };
    const did = { added: "Added", changed: "Changed", kept: "Already known", forgot: "Forgotten" };
    const log = el("section", {}, text("h2", "Every change, newest first"), m.changes.length ? null : text("p", "No changes yet. Older facts were saved before this list existed."),
      m.changes.map((c) => el("div", { className: `fact${fresh(`c${c.id}`)}` }, text("b", did[c.did]), text("span", c.at), text("p", changeWords(c)),
        text("p", `${who[c.by]}${c.why ? `. Because: ${c.by === "guide" ? `“${c.why}”` : c.why}` : ""}${technical ? `. ${c.ref}` : ""}`))));
    this.memory.replaceChildren(flow, now, chat, log, technical ? el("section", {}, text("h2", "The exact text the AI reads"), text("p", "When a new chat starts, this goes in with its instructions."), raw(m.prompt)) : "");
  }

  use(m, c) {
    return [...m.facts, ...m.places].find((x) => x.kind === c.kind && x.value === c.value)?.used || "It has been removed or replaced since.";
  }
}

export default function ({ data, parentElement, setTriggerValue }) {
  let panel = panels.get(parentElement);
  if (!panel) panels.set(parentElement, (panel = new Panel(parentElement, setTriggerValue)));
  if (data) panel.update(data);
}
