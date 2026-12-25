// Draws what the guide shows. Everything from outside goes in as text, never as markup.

const ART = "app/static/art/";
const boards = new WeakMap();

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  const { dataset, ...rest } = props;
  Object.assign(node, rest);
  Object.assign(node.dataset, dataset);
  node.append(...children.filter((c) => c != null && c !== ""));
  return node;
}

const link = (href, text, className) => el("a", { href, className, target: "_blank", rel: "noopener", textContent: text });

function picture(item, className) {
  const box = el("span", { className: `pic ${className}`, dataset: { art: item.art } });
  const drawing = () => box.replaceChildren(el("img", { src: `${ART}${item.art}.webp`, alt: "", className: "art" }));
  if (item.image) {
    // If a photo doesn't load, fall back to the drawing.
    box.append(el("img", { src: item.image, alt: "", className: "photo", referrerPolicy: "no-referrer", onerror: drawing }));
  } else {
    drawing();
  }
  return box;
}

function rating(item) {
  if (!item.rating) return null;
  return el("span", { className: "stars" }, `${item.rating} ★`, item.ratings ? ` (${item.ratings.toLocaleString("en-IN")}) on Google Maps` : " on Google Maps");
}

const line = (...parts) => {
  const shown = parts.filter(Boolean);
  return el("span", { className: "line" }, ...shown.flatMap((p, i) => (i ? [" · ", p] : [p])));
};

// Straight-line kilometres between two places.
function apart(a, b) {
  const rad = Math.PI / 180;
  const x = (b.at[1] - a.at[1]) * rad * Math.cos(((a.at[0] + b.at[0]) / 2) * rad);
  return Math.hypot((b.at[0] - a.at[0]) * rad, x) * 6371;
}
// Without an exact address, a place sits at the middle of its area.
const away = (a, b) => !(a.exact && b.exact) && apart(a, b) < 0.1 ? "in the same area"
  : `${a.exact && b.exact ? "" : "about "}${apart(a, b).toFixed(1)} km away`;

// A list of places. `pick` puts a button beside each one, for a plan. `from` gives distances from another place.
function placeList(items, act, { pick, from } = {}) {
  const list = el("ul", { className: "list" });
  items.forEach((item) => {
    const distance = from ? away(from, item) : item.km && `${item.km} km`;
    const row = el("button", { type: "button", className: "row" },
      picture(item, "small"),
      el("span", { className: "what" },
        el("span", { className: "name" }, item.name, item.pick ? el("em", { textContent: "My pick" }) : null,
          item.lane ? el("em", { className: "lane", textContent: item.lane }) : null),
        line(rating(item), item.price, item.kind),
        line(item.area, distance, item.veg, item.open),
        item.why ? el("span", { className: "why", textContent: item.why }) : null));
    const more = el("div", { className: "more" },
      el("dl", {}, ...item.details.flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })])),
      el("div", { className: "acts" },
        pick ? null : el("button", { type: "button", className: "main", textContent: "I'll go here", onclick: () => act("going", { place_id: item.id }) }),
        link(item.map, "Directions", "plain"),
        el("button", { type: "button", className: "plain", textContent: "Not for me", onclick: () => act("no", { place_id: item.id }) })));
    const choose = pick && el("button", { type: "button", className: "plain choose", textContent: "Pick", ariaLabel: `Pick ${item.name}`, onclick: () => pick(item.id) });
    const li = el("li", { className: pick ? "choice" : "" }, row, choose, more);
    const open = (yes) => {
      li.classList.toggle("open", yes);
      row.setAttribute("aria-expanded", yes);
      more.hidden = !yes;
    };
    open(false);
    row.onclick = () => {
      const yes = !li.classList.contains("open");
      list.querySelectorAll("li.open > .row").forEach((r) => r !== row && r.click());
      open(yes);
    };
    list.append(li);
  });
  return list;
}

const SHORT = 4; // places to show at a stop before "Show more"

const plans = new Map(); // what they picked in each plan. Kept outside the board, because Streamlit sometimes builds the board afresh.

// Several stops. What they pick lives here, so choosing is instant. Python is told each time, so the guide knows too.
function planView(data, act, tell) {
  if (!plans.has(data.id)) plans.set(data.id, { picks: data.stops.map((s) => s.chosen), all: new Set(), open: data.open ?? undefined });
  const state = plans.get(data.id);
  const box = el("div", { className: "plan" });
  const place = (i, id) => data.stops[i].items.find((p) => p.id === id);
  state.picks = data.stops.map((s, i) => (place(i, state.picks[i]) ? state.picks[i] : null)); // one may have been turned down

  const draw = (focus) => {
    const picked = data.stops.map((s, i) => place(i, state.picks[i]));
    const next = data.stops.findIndex((s, i) => !picked[i] && s.items.length);
    const open = state.open === undefined ? next : state.open;
    const set = (picks, now) => {
      Object.assign(state, { picks, open: now });
      tell("picks", { picks: { ...picks } });
      draw(true);
    };
    const trip = (places) => places.slice(1).reduce((sum, p, i) => sum + apart(places[i], p), 0).toFixed(1);

    const ideas = data.stops.map((s, i) => place(i, s.suggested));
    const idea = ideas.filter(Boolean);
    const offer = idea.length > 1 && !picked.some(Boolean) ? el("div", { className: "idea" },
      el("p", {}, el("em", { textContent: "My pick" }), el("b", { textContent: idea.map((p) => p.name).join(", then ") }), `. About ${trip(idea)} km between them.`),
      el("button", { type: "button", className: "plain", textContent: "Use this", onclick: () => set(ideas.map((p) => p?.id ?? null), undefined) })) : null;

    const stops = el("ol", { className: "stops" }, ...data.stops.map((s, i) => {
      const mine = picked[i];
      // Distances count from the stop before, or else from any other stop they've chosen.
      const before = picked.slice(0, i).findLast(Boolean);
      const from = before || picked.find((p, n) => p && n !== i);
      const isOpen = open === i;
      const under = mine ? line(el("b", { textContent: mine.name }), before && away(before, mine))
        : line(s.items.length ? `${s.items.length} to choose from${isOpen ? "" : `, such as ${s.items.slice(0, 2).map((p) => p.name).join(" and ")}`}` : "Nothing found. Ask me to try something else.");
      const head = el("button", { type: "button", className: "stop", disabled: !s.items.length, onclick: () => { state.open = isOpen ? -1 : i; draw(true); } },
        el("span", { className: "n", textContent: mine ? "✓" : i + 1 }),
        el("span", { className: "what" }, el("span", { className: "name", textContent: s.what }), under),
        s.items.length ? el("span", { className: "turn", textContent: isOpen ? "Close" : mine ? "Change" : "Choose" }) : null);
      head.setAttribute("aria-expanded", isOpen);
      const li = el("li", { className: mine ? "done" : "" }, head);
      if (isOpen) {
        // A place they've picked for another stop isn't on offer again.
        const sorted = s.items.filter((p) => !state.picks.some((id, n) => id === p.id && n !== i)).map((p) => ({ ...p, pick: p.id === s.suggested }));
        // A stop with an area of its own stays there, so its distance from the others doesn't matter.
        const nearby = from && !s.own_area;
        // What came last is on top, and the earlier choices follow.
        sorted.sort((a, b) => a.older - b.older || (nearby ? apart(from, a) - apart(from, b) : b.pick - a.pick));
        const all = state.all.has(i);
        li.append(el("div", { className: "options" },
          nearby ? el("p", { className: "order", textContent: `${sorted.some((p) => p.older) ? "New ones first, closest" : "Closest"} to ${from.name}${sorted.some((p) => p.older) ? "" : " first"}` }) : null,
          placeList(all ? sorted : sorted.slice(0, SHORT), act, { from: nearby ? from : null, pick: (id) => set(state.picks.with(i, id), undefined) }),
          el("div", { className: "acts" },
            !all && sorted.length > SHORT ? el("button", { type: "button", className: "plain", textContent: `Show ${sorted.length - SHORT} more`, onclick: () => { state.all.add(i); draw(); } }) : null,
            nearby && sorted.length && apart(from, sorted[0]) > 3 ? el("button", { type: "button", className: "plain", textContent: `Find some closer to ${from.name}`, onclick: () => act("closer", { stop: i, place_id: from.id }) }) : null)));
      }
      return li;
    }));

    const going = picked.filter(Boolean);
    const go = el("button", { type: "button", className: "main wide", disabled: !going.length,
      textContent: !going.length ? "Pick a place for each stop" : going.length < data.stops.length ? `Go with ${going.length === 1 ? "just this one" : `these ${going.length}`}` : `Go with this plan${going.length > 1 ? `, about ${trip(going)} km` : ""}`,
      onclick: () => act("plan", { picks: { ...state.picks } }) });
    box.replaceChildren(...[offer, stops, go].filter(Boolean));
    if (focus) { // on to the next stop, or to the button once every stop is chosen
      const at = box.querySelector(".stop[aria-expanded=true]") || go;
      at.focus({ preventScroll: true });
      at.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  };
  draw();
  return [box];
}

const VIEWS = {
  places(data, act) {
    return [placeList(data.items, act), el("button", { type: "button", className: "plain wide", textContent: "Show me other styles", onclick: () => act("other_styles") })];
  },

  plan: planView,

  styles(data, act) {
    const chosen = new Set();
    const go = el("button", { type: "button", className: "main wide", disabled: true, textContent: "Pick one or more" });
    go.onclick = () => act("styles", { styles: [...chosen] });
    const grid = el("div", { className: "styles" }, ...data.cards.map((c) => {
      const card = el("button", { type: "button", className: "style" }, picture(c, "large"),
        el("span", { className: "label", textContent: c.label }), el("span", { className: "count", textContent: `${c.count} places` }));
      card.setAttribute("aria-pressed", "false");
      card.dataset.art = c.art;
      card.onclick = () => {
        const on = !chosen.delete(c.label);
        if (on) chosen.add(c.label);
        card.setAttribute("aria-pressed", on);
        go.disabled = !chosen.size;
        go.textContent = chosen.size ? `Suggest places for ${chosen.size === 1 ? "this" : `these ${chosen.size}`}` : "Pick one or more";
      };
      return card;
    }));
    return [grid, go];
  },

  route(data) {
    const stops = data.items.map((item, i) => el("li", {},
      el("div", { className: "row" }, el("span", { className: "n", textContent: i + 1 }), picture(item, "small"),
        el("span", { className: "what" }, el("span", { className: "name", textContent: item.name }), line(item.area, item.price, item.veg),
          el("span", { className: "why", textContent: item.why })), link(item.map, "Directions", "plain"))));
    return [el("ol", { className: "list" }, ...stops), data.whole ? link(data.whole, "Open the whole route in Maps", "main wide") : null];
  },

  note: (data) => [el("ul", { className: "note" }, ...data.lines.map((textContent) => el("li", { textContent })))],
};

export default function ({ data, parentElement, setTriggerValue }) {
  let board = boards.get(parentElement);
  if (!board) {
    boards.set(parentElement, (board = { root: el("section") }));
    parentElement.append(board.root);
  }
  // The page refreshes several times a second while the guide talks. Redraw only when something changed.
  // What they pick in a plan is on the page already, so hearing it back from Python changes nothing.
  const now = JSON.stringify(data, (key, value) => (key === "chosen" ? undefined : value));
  if (now === board.shown) return;
  board.shown = now;
  const tell = (action, what = {}) => setTriggerValue("tap", { id: crypto.randomUUID?.() ?? String(Math.random()), action, ...what });
  const act = (action, what) => {
    board.root.classList.add("busy");
    window.foodGuideOrb?.makeWay();
    tell(action, what);
  };
  // Marking a pick mustn't close the place they're reading.
  const same = board.title === data.title && board.kind === data.kind;
  const reading = board.root.querySelector("li.open .name")?.firstChild.textContent;
  Object.assign(board, { title: data.title, kind: data.kind });
  board.root.className = same ? "" : "arrive";
  board.root.replaceChildren(...[data.title ? el("h2", { textContent: data.title }) : null, ...VIEWS[data.kind](data, act, tell)].filter(Boolean));
  if (reading) [...board.root.querySelectorAll(".row")].find((r) => r.querySelector(".name").firstChild.textContent === reading)?.click();
}
