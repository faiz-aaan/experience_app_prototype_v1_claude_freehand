// The voice of the app: listens with the browser's speech recognition, speaks with its speech synthesis.
// Streamlit calls the default export again whenever `data` changes, so the state lives in one Orb per mount.

const orbs = new WeakMap();

const HINTS = {
  idle: "Tap to talk",
  listening: "Listening",
  thinking: "",
  speaking: "Tap to interrupt",
};

const MARKUP = `
  <button class="orb" type="button" aria-label="Talk to the guide"><svg viewBox="0 0 200 200" aria-hidden="true"></svg></button>
  <p class="caption" aria-live="polite"></p>
  <p class="hint"></p>
  <form class="typed" hidden><input aria-label="Type what you'd say" autocomplete="off" placeholder="Type what you'd say"><button>Send</button></form>`;

class Orb {
  constructor(parent) {
    // Built here and not passed to Streamlit as html, because Streamlit can rebuild that
    // html without calling this script again, which would leave a dead orb on the page.
    const root = (this.stage = document.createElement("div"));
    root.className = "stage";
    root.innerHTML = MARKUP;
    parent.append(root);
    this.caption = root.querySelector(".caption");
    this.hint = root.querySelector(".hint");
    this.form = root.querySelector(".typed");
    this.state = "idle";
    this.started = false;
    this.turn = 0;       // the reply being spoken
    this.next = 0;       // the next sentence of it to speak
    this.waiting = false;
    this.muted = 0;      // replies up to this number were interrupted
    this.quiet = 0;      // times in a row that nobody spoke
    this.data = {};
    this.draw(root.querySelector("svg"));
    root.querySelector(".orb").onclick = () => this.tap();
    this.form.onsubmit = (e) => {
      e.preventDefault();
      const box = this.form.querySelector("input");
      const text = box.value.trim();
      if (!text) return;
      box.value = "";
      this.hush();
      this.send("said", { text });
    };
    this.set("idle");
  }

  // A kolam of dots
  draw(svg) {
    const ns = "http://www.w3.org/2000/svg";
    [[8, 34, 5], [14, 58, 4.2], [20, 82, 3.4]].forEach(([n, r, size], i) => {
      const g = document.createElementNS(ns, "g");
      g.setAttribute("class", i % 2 ? "ring odd" : "ring");
      g.style.setProperty("--i", i);
      for (let k = 0; k < n; k++) {
        const a = (k / n) * 2 * Math.PI;
        const dot = document.createElementNS(ns, "circle");
        dot.setAttribute("cx", 100 + r * Math.cos(a));
        dot.setAttribute("cy", 100 + r * Math.sin(a));
        dot.setAttribute("r", size);
        g.append(dot);
      }
      svg.append(g);
    });
    const core = document.createElementNS(ns, "circle");
    core.setAttribute("class", "core");
    core.setAttribute("cx", 100);
    core.setAttribute("cy", 100);
    core.setAttribute("r", 15);
    svg.append(core);
  }

  set(state, hint) {
    this.state = state;
    this.stage.dataset.state = state;
    this.hint.textContent = hint ?? HINTS[state];
  }

  show(text, theirs = false) {
    this.caption.textContent = text;
    this.caption.classList.toggle("theirs", theirs);
  }

  send(type, more = {}) {
    this.set("thinking");
    this.emit("event", { type, id: crypto.randomUUID?.() ?? String(Math.random()), ...more });
  }

  tap() {
    if (!this.started) {
      this.started = true;
      // Browsers allow speech only after a tap, so use this one to unlock it.
      window.speechSynthesis?.speak(new SpeechSynthesisUtterance(""));
      this.locate();
      this.send("start");
    } else if (this.state === "listening") {
      this.rec?.stop();
    } else if (this.state === "speaking") {
      this.hush();
      this.listen();
    } else if (this.state === "idle") {
      this.quiet = 0;
      this.listen();
    }
  }

  locate() {
    navigator.geolocation?.getCurrentPosition(
      (p) => this.emit("where", { lat: p.coords.latitude, lng: p.coords.longitude }),
      () => {},
      { maximumAge: 300000, timeout: 10000 },
    );
  }

  // Listening
  listen() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) return this.noMic("This browser can't listen. Use Chrome or Edge to talk, or type here.");
    const rec = (this.rec = new Recognition());
    rec.lang = this.data.lang || "en-IN";
    rec.interimResults = true;
    let heard = "";
    let problem = "";
    rec.onresult = (e) => {
      heard = Array.from(e.results, (r) => r[0].transcript).join(" ").trim();
      this.show(heard, true);
    };
    rec.onerror = (e) => { problem = e.error; };
    rec.onend = () => {
      if (this.rec !== rec) return;
      this.rec = null;
      if (heard) {
        this.quiet = 0;
        this.send("said", { text: heard });
      } else if (["not-allowed", "service-not-allowed", "audio-capture"].includes(problem)) {
        this.noMic("I can't use the microphone. Allow it in the browser's address bar, or type here.");
      } else if (problem && !["no-speech", "aborted"].includes(problem)) {
        this.noMic(navigator.brave
          ? "Brave blocks speech recognition. Open this page in Edge or Chrome to talk, or type here."
          : "Speech recognition isn't working in this browser right now. You can type here.");
      } else if (this.quiet++ < 1) {
        this.listen();
      } else {
        this.set("idle", "Tap when you want me");
      }
    };
    this.set("listening");
    rec.start();
  }

  noMic(why) {
    this.set("idle", why);
    this.form.hidden = false;
  }

  // Speaking
  voice(lang) {
    const all = window.speechSynthesis?.getVoices() ?? [];
    const base = lang.slice(0, 2);
    const fits = all.filter((v) => v.lang.replace("_", "-").startsWith(base));
    const score = (v) =>
      (v.lang.replace("_", "-") === lang ? 4 : 0) + (/natural|neural|online/i.test(v.name) ? 3 : 0) + (/google/i.test(v.name) ? 1 : 0);
    return fits.sort((a, b) => score(b) - score(a))[0];
  }

  speak(text, then) {
    this.set("speaking");
    this.show(text);
    let over = false;
    const finish = () => {
      if (over) return;
      over = true;
      clearTimeout(timer);
      this.finish = null;
      then();
    };
    this.finish = () => { over = true; clearTimeout(timer); };
    const lang = this.data.lang || "en-IN";
    const voice = this.voice(lang);
    // If the browser never reports the end, or has no voice, move on after a reading pause.
    const timer = setTimeout(finish, voice ? 4000 + text.length * 130 : 600 + text.length * 45);
    if (!voice) return;
    const u = (this.utterance = new SpeechSynthesisUtterance(text));
    u.voice = voice;
    u.lang = voice.lang;
    u.rate = 1.03;
    u.onend = u.onerror = finish;
    window.speechSynthesis.speak(u);
  }

  // The person cut in, so drop the rest of this reply.
  hush() {
    this.muted = this.turn;
    this.silence();
  }

  silence() {
    this.finish?.();
    this.finish = null;
    window.speechSynthesis?.cancel();
    if (this.rec) {
      const rec = this.rec;
      this.rec = null;
      rec.abort();
    }
  }

  // Speak whatever is ready, then listen again once the reply is complete.
  advance() {
    const { turn = 0, sentences = [], done } = this.data;
    if (!turn || turn <= this.muted || this.finish) return;
    if (this.next < sentences.length) {
      this.speak(sentences[this.next++], () => this.advance());
    } else if (!done) {
      this.set("thinking");
    } else if (this.waiting) {
      this.waiting = false;
      this.listen();
    }
  }

  update(data, emit) {
    this.data = data;
    this.emit = emit;
    if (data.turn && data.turn !== this.turn) {
      this.turn = data.turn;
      this.next = 0;
      // After a page reload an old reply is still in the data. Don't read it out again.
      if (this.started) this.waiting = true;
      else this.muted = data.turn;
    }
    this.advance();
  }

  // Streamlit can replace the component while a page settles. The new orb carries on from the old one.
  takeOver(old) {
    old.pause();
    for (const k of ["started", "turn", "next", "waiting", "muted", "quiet"]) this[k] = old[k];
    this.show(old.caption.textContent);
    if (old.state === "thinking") this.set("thinking");
  }

  // Stop without giving up the reply: a cut-off sentence or question is picked up again later.
  pause() {
    if (this.finish) this.next--;
    if (this.rec) this.waiting = true;
    this.silence();
  }
}

function personId() {
  try {
    let id = localStorage.getItem("food-guide-person");
    if (!id) localStorage.setItem("food-guide-person", (id = crypto.randomUUID?.() ?? `p${Date.now()}${Math.random()}`));
    return id;
  } catch {
    return "local";
  }
}

export default function ({ data, parentElement, setTriggerValue }) {
  let orb = orbs.get(parentElement);
  if (!orb) {
    orbs.set(parentElement, (orb = new Orb(parentElement)));
    if (window.foodGuideOrb) orb.takeOver(window.foodGuideOrb);
    window.foodGuideOrb = orb;
  }
  orb.update(data ?? {}, (name, value) => setTriggerValue(name, { person: personId(), ...value }));
  return () => {
    // Streamlit may run this before a plain update, so only stop if the orb has really gone.
    setTimeout(() => {
      if (!orb.stage.isConnected && window.foodGuideOrb === orb) orb.pause();
    }, 0);
  };
}
