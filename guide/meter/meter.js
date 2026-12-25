// Shows spending as it happens. Python sends the totals, and this counts up to them.

const COLOURS = { Thinking: "#ff5a2b", Voice: "#ff8fb8", "Web search": "#ffc93c", Tests: "#d2e85a", Earlier: "#b9b9b0" };
const cards = new WeakMap();
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const money = (x, digits = 3) => `$${x.toFixed(digits)}`;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

class Card {
  constructor(parent) {
    this.amount = el("b");
    this.of = el("span");
    this.percent = el("em");
    this.bar = el("div", { className: "bar" });
    this.more = el("div", { className: "more" });
    this.note = el("div", { className: "note" });
    this.root = el("button", { type: "button", className: "card" },
      el("div", { className: "top" }, this.amount, this.of, this.percent), this.bar, this.more, this.note);
    this.root.onclick = () => this.fold(!this.folded, !this.tight);
    this.parts = {};
    this.shown = 0;
    let folded = matchMedia("(max-width: 820px), (max-height: 690px)").matches;
    try {
      folded = JSON.parse(localStorage.getItem("food-guide-cost-folded")) ?? folded;
    } catch { /* start with the usual size */ }
    this.usual = folded;
    this.fold(folded, false);
    parent.append(this.root);
  }

  fold(folded, keep = true) {
    this.folded = folded;
    this.root.classList.toggle("small", folded);
    this.root.setAttribute("aria-expanded", String(!folded));
    try {
      if (keep) this.usual = folded;
      if (keep) localStorage.setItem("food-guide-cost-folded", String(folded));
    } catch { /* it's only a preference */ }
  }

  // Count up to the new total.
  count(to) {
    cancelAnimationFrame(this.frame);
    const from = this.shown;
    const began = performance.now();
    const step = (now) => {
      const t = calm ? 1 : Math.min(1, Math.max(0, now - began) / 700);
      this.shown = from + (to - from) * (1 - (1 - t) ** 3);
      this.amount.textContent = money(this.shown);
      if (t < 1) this.frame = requestAnimationFrame(step);
    };
    step(began);
  }

  update({ spent, limit, parts, turn, google, tight }) {
    if (tight !== this.tight) {  // less room beside the "How it thinks" panel
      this.tight = tight;
      this.fold(tight || this.usual, false);
    }
    const key = JSON.stringify([spent, limit, parts, turn, google]);
    if (key === this.key) return;
    this.key = key;
    // What this reply costs: everything since the one before it.
    if (turn !== this.turn) this.before = this.turn === undefined ? spent : this.spent;
    this.turn = turn;
    if (this.spent !== undefined && spent > this.spent && !calm) {
      this.root.classList.remove("bump");
      void this.root.offsetWidth;
      this.root.classList.add("bump");
    }
    this.spent = spent;
    this.count(spent);

    const used = limit > 0 ? spent / limit : 1;
    const left = Math.max(0, limit - spent);
    this.of.textContent = `of ${money(limit, 2)}`;
    this.percent.textContent = `${used > 0 && used < 0.01 ? "<1" : Math.min(100, Math.floor(used * 100))}%`;
    for (const [name, usd] of Object.entries(parts)) {
      this.parts[name] ??= this.bar.appendChild(el("i", { style: `--c:${COLOURS[name]}` }));
      const width = `${Math.min(100, (usd / Math.max(limit, spent, 1e-9)) * 100)}%`;
      requestAnimationFrame(() => { this.parts[name].style.width = width; });
    }
    const row = (name, value) => el("div", {}, el("i", { style: `--c:${COLOURS[name]}` }), name, el("b", { textContent: value }));
    this.more.replaceChildren(...Object.entries(parts).map(([name, usd]) => row(name, money(usd))));
    if (google) {
      const free = el("div", { className: "free" }, "Google, free", el("b", { textContent: `${google.used.toLocaleString("en-IN")} of ${google.free.toLocaleString("en-IN")}` }));
      free.title = "Searches this month. The app stops before Google starts charging.";
      this.more.append(free);
    }
    this.root.classList.toggle("warn", used >= 0.8);
    const reply = spent - this.before;
    this.note.textContent = used >= 1 ? "Limit reached. Raise SPEND_LIMIT_USD in .env to go on."
      : `${money(left, 2)} left${reply > 0 ? `. This reply: ${money(reply, 4)}` : ""}`;
    this.root.setAttribute("aria-label", `Spent ${money(spent)} of your ${money(limit, 2)} limit. ${this.note.textContent}`);
  }
}

export default function ({ data, parentElement }) {
  let card = cards.get(parentElement);
  if (!card) cards.set(parentElement, (card = new Card(parentElement)));
  if (data) card.update(data);
}
