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

const VIEWS = {
  places(data, act) {
    const list = el("ul", { className: "list" });
    data.items.forEach((item) => {
      const row = el("button", { type: "button", className: "row" },
        picture(item, "small"),
        el("span", { className: "what" },
          el("span", { className: "name" }, item.name, item.pick ? el("em", { textContent: "My pick" }) : null,
            item.lane ? el("em", { className: "lane", textContent: item.lane }) : null),
          line(rating(item), item.price, item.kind),
          line(item.area, item.km && `${item.km} km`, item.veg, item.open),
          item.why ? el("span", { className: "why", textContent: item.why }) : null));
      const more = el("div", { className: "more" },
        el("dl", {}, ...item.details.flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })])),
        el("div", { className: "acts" },
          el("button", { type: "button", className: "main", textContent: "I'll go here", onclick: () => act("going", { place_id: item.id }) }),
          link(item.map, "Directions", "plain"),
          el("button", { type: "button", className: "plain", textContent: "Not for me", onclick: () => act("no", { place_id: item.id }) })));
      const li = el("li", {}, row, more);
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
    return [list, el("button", { type: "button", className: "plain wide", textContent: "Show me other styles", onclick: () => act("other_styles") })];
  },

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
  const now = JSON.stringify(data);
  if (now === board.shown) return;
  board.shown = now;
  const act = (action, what = {}) => {
    board.root.classList.add("busy");
    window.foodGuideOrb?.makeWay();
    setTriggerValue("tap", { id: crypto.randomUUID?.() ?? String(Math.random()), action, ...what });
  };
  // Marking a pick mustn't close the place they're reading.
  const same = board.title === data.title && board.kind === data.kind;
  const reading = board.root.querySelector("li.open .name")?.firstChild.textContent;
  Object.assign(board, { title: data.title, kind: data.kind });
  board.root.className = same ? "" : "arrive";
  board.root.replaceChildren(...[data.title ? el("h2", { textContent: data.title }) : null, ...VIEWS[data.kind](data, act)].filter(Boolean));
  if (reading) [...board.root.querySelectorAll(".row")].find((r) => r.querySelector(".name").firstChild.textContent === reading)?.click();
}
