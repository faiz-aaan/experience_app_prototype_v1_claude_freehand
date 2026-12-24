// The voice of the app: listens with the browser's speech recognition, speaks with its speech synthesis.
// Streamlit calls the default export again whenever `data` changes, so the state lives in one Orb per mount.

const orbs = new WeakMap();

const HINTS = {
  idle: "Tap to talk",
  listening: "Listening",
  thinking: "One second",
  speaking: "Tap to interrupt",
};

const MARKUP = `
  <button class="orb" type="button" aria-label="Talk to the guide"></button>
  <p class="caption" aria-live="polite"></p>
  <p class="hint"></p>
  <button class="type" type="button">Type instead</button>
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
    this.typeButton = root.querySelector(".type");
    this.typeButton.onclick = () => {
      this.showForm();
      this.form.querySelector("input").focus();
    };
    this.state = "idle";
    this.started = false;
    this.turn = 0;       // the reply being spoken
    this.next = 0;       // the next sentence of it to speak
    this.waiting = false;
    this.muted = 0;      // replies up to this number were interrupted
    this.quiet = 0;      // times in a row that nobody spoke
    this.data = {};
    this.blob = new Blob(root.querySelector(".orb"));
    root.querySelector(".orb").onclick = () => this.tap();
    this.form.onsubmit = (e) => {
      e.preventDefault();
      const box = this.form.querySelector("input");
      const text = box.value.trim();
      if (!text) return;
      box.value = "";
      this.started = true;
      this.hush();
      this.send("said", { text, how: "typed" });
    };
    this.set("idle");
    this.show("Where are we eating?");
  }

  set(state, hint) {
    this.state = state;
    this.stage.dataset.state = state;
    this.blob.set(state);
    this.hint.textContent = hint ?? HINTS[state];
  }

  show(text, theirs = false) {
    this.caption.classList.toggle("theirs", theirs);
    this.caption.classList.toggle("long", text.length > 60);
    if (theirs) return void (this.caption.textContent = text);
    this.caption.replaceChildren(...text.split(/\s+/).flatMap((word, i) => {
      const span = document.createElement("span");
      span.textContent = word;
      span.style.setProperty("--n", Math.min(i, 24));
      return i ? [" ", span] : [span];
    }));
  }

  send(type, more = {}) {
    this.set("thinking");
    const cut = this.cut;
    this.cut = null;
    this.emit("event", { type, id: newId(), ...(cut && { cut }), ...more });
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
    if (!Recognition) return this.noMic("This browser can't listen. Use Chrome or Edge to talk, or type here.", "no speech recognition");
    const rec = (this.rec = new Recognition());
    rec.lang = this.data.lang || "en-IN";
    rec.interimResults = true;
    let heard = "";
    let sure;
    let problem = "";
    rec.onresult = (e) => {
      heard = Array.from(e.results, (r) => r[0].transcript).join(" ").trim();
      sure = e.results[e.results.length - 1][0].confidence;
      this.blob.pulse();
      this.show(heard, true);
    };
    rec.onerror = (e) => { problem = e.error; };
    rec.onend = () => {
      if (this.rec !== rec) return;
      this.rec = null;
      if (heard) {
        this.quiet = 0;
        this.send("said", { text: heard, how: "spoken", ...(sure && { sure }) });
      } else if (["not-allowed", "service-not-allowed", "audio-capture"].includes(problem)) {
        this.noMic("I can't use the microphone. Allow it in the browser's address bar, or type here.", problem);
      } else if (problem && !["no-speech", "aborted"].includes(problem)) {
        this.noMic(navigator.brave
          ? "Brave blocks speech recognition. Open this page in Edge or Chrome to talk, or type here."
          : "Speech recognition isn't working in this browser right now. You can type here.", problem);
      } else if (this.quiet++ < 1) {
        this.listen();
      } else {
        this.set("idle", "Tap when you want me");
      }
    };
    rec.onstart = () => { this.deaf = false; };
    this.set("listening");
    rec.start();
  }

  noMic(why, problem) {
    this.deaf = true; // don't try again after every reply, only when they tap
    this.set("idle", why);
    this.showForm();
    this.emit("trouble", { id: newId(), what: `${problem}: ${why}` });
  }

  showForm() {
    this.form.hidden = false;
    this.typeButton.hidden = true;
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
    this.saying = text;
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
    this.voiceName = voice.name;
    const u = (this.utterance = new SpeechSynthesisUtterance(text));
    u.voice = voice;
    u.lang = voice.lang;
    u.rate = 1.03;
    u.onboundary = () => this.blob.pulse(0.8);
    u.onend = u.onerror = finish;
    window.speechSynthesis.speak(u);
  }

  // The person cut in, so drop the rest of this reply.
  hush() {
    this.muted = this.turn;
    if (this.finish) this.cut = this.saying;
    this.silence();
  }

  // They tapped something on the screen, so stop talking and listening, and wait for the answer to that.
  makeWay() {
    this.started = true;
    this.hush();
    this.set("thinking");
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
      if (this.deaf) this.set("idle", "Type your answer, or tap me to try the microphone again");
      else this.listen();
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
    for (const k of ["started", "turn", "next", "waiting", "muted", "quiet", "deaf"]) this[k] = old[k];
    this.show(old.caption.textContent, old.caption.classList.contains("theirs"));
    if (!old.form.hidden) this.showForm();
    if (old.state === "thinking") this.set("thinking");
  }

  // Stop without giving up the reply: a cut-off sentence or question is picked up again later.
  pause() {
    if (this.finish) this.next--;
    if (this.rec) this.waiting = true;
    this.silence();
  }
}

function newId() {
  return crypto.randomUUID?.() ?? String(Math.random());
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
  const emit = (name, value) => setTriggerValue(name, { person: personId(), voice: orb.voiceName, ...value });
  orb.update(data ?? {}, emit);
  // Say who this is straight away, so what it remembers can be seen before the first tap.
  if (data && !data.person && !orb.introduced) {
    orb.introduced = true;
    emit("who", {});
  }
  return () => {
    // Streamlit may run this before a plain update, so only stop if the orb has really gone.
    setTimeout(() => {
      if (!orb.stage.isConnected && window.foodGuideOrb === orb) orb.pause();
    }, 0);
  };
}
