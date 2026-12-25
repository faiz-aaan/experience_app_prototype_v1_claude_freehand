// The voice of the app: listens with the browser's speech recognition, speaks with its speech synthesis.
// Streamlit calls the default export again whenever `data` changes, so the state lives in one Orb per mount.

const orbs = new WeakMap();

const SILENCE = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
const PAUSE = 1200;       // ms of quiet that mean they've finished
const PATIENCE = 8000;    // ms to wait for them to start
const LONGEST = 30000;    // ms of talking in one go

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
    this.player = new Audio();
    this.heard = null;   // the last recording the app told us about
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

  // While a reply is on its way, ask for the next look only after the last one arrived. Streamlit's own timer doesn't wait,
  // and on a busy computer its refreshes overlapped and crashed the page.
  refresh(wait) {
    clearTimeout(this.ticking);
    if (!wait) return;
    this.ticking = setTimeout(() => {
      this.emit("tick", { at: Date.now() });
      this.refresh(3000); // in case that one got lost
    }, wait);
  }

  send(type, more = {}) {
    clearTimeout(this.ticking);
    this.set("thinking");
    const cut = this.cut;
    this.cut = null;
    this.emit("event", { type, id: newId(), ...(cut && { cut }), ...more });
  }

  tap() {
    if (!this.started) {
      this.started = true;
      this.player.src = SILENCE;
      this.player.play().catch(() => {});
      // Browsers allow speech only after a tap, so use this one to unlock it.
      window.speechSynthesis?.speak(new SpeechSynthesisUtterance(""));
      this.locate();
      this.send("start");
    } else if (this.state === "listening") {
      this.take ? this.take.end(true) : this.rec?.stop();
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
    if (this.data.better && !this.earsDown && window.MediaRecorder && navigator.mediaDevices) return this.record();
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
      } else {
        this.nobody();
      }
    };
    rec.onstart = () => { this.deaf = false; };
    this.set("listening");
    rec.start();
  }

  // Voice mode: record until they stop talking, then let the app work out the words.
  async record() {
    const take = (this.take = { end: () => { take.dropped = true; } });
    this.set("listening");
    let mic;
    try {
      mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
    } catch (e) {
      if (this.take !== take) return;
      this.take = null;
      return this.noMic("I can't use the microphone. Allow it in the browser's address bar, or type here.", e.name);
    }
    if (take.dropped) return mic.getTracks().forEach((t) => t.stop());
    this.deaf = false;
    const mime = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((m) => MediaRecorder.isTypeSupported(m));
    const rec = new MediaRecorder(mic, { mimeType: mime, audioBitsPerSecond: 32000 });
    const parts = [];
    const sound = new AudioContext();
    const meter = sound.createAnalyser();
    meter.fftSize = 1024;
    sound.createMediaStreamSource(mic).connect(meter);
    const wave = new Float32Array(meter.fftSize);
    const began = performance.now();
    let floor = 0.01, loud = 0, last = 0, before = began;
    const timer = setInterval(() => {
      meter.getFloatTimeDomainData(wave);
      const level = Math.sqrt(wave.reduce((sum, x) => sum + x * x, 0) / wave.length);
      const now = performance.now();
      if (level > Math.max(0.012, floor * 3)) {
        loud += now - before;
        last = now;
        this.blob.pulse(Math.min(1, level * 9));
      } else {
        floor += (level - floor) * 0.05;  // learn how noisy the room is
      }
      before = now;
      const spoke = loud > 200;
      if (now - began > LONGEST || (spoke ? now - last > PAUSE : now - began > PATIENCE)) take.end(spoke);
    }, 50);
    take.end = (keep) => {
      take.end = () => {};
      clearInterval(timer);
      if (this.take === take) this.take = null;
      rec.onstop = async () => {
        mic.getTracks().forEach((t) => t.stop());
        sound.close();
        if (keep === null) return;
        if (!keep) return this.nobody();
        this.set("thinking");
        const audio = await new Promise((done) => {
          const reader = new FileReader();
          reader.onload = () => done(reader.result.split(",")[1]);
          reader.readAsDataURL(new window.Blob(parts, { type: mime }));
        });
        this.send("said", { audio, format: /webm|mp4|ogg/.exec(mime)[0].replace("mp4", "m4a"), seconds: (performance.now() - began) / 1000, how: "voice mode" });
      };
      rec.stop();
    };
    rec.ondataavailable = (e) => parts.push(e.data);
    rec.start();
  }

  // They said nothing, so listen once more and then rest.
  nobody() {
    if (this.quiet++ < 1) this.listen();
    else this.set("idle", "Tap when you want me");
  }

  // What the app made of a recording.
  understood({ id, text, failed }) {
    if (id === this.heard) return;
    this.heard = id;
    if (text) {
      this.quiet = 0;
      this.show(text, true);
    } else if (failed) {
      this.earsDown = true;  // use the browser's ears from here on
      this.set("idle", "I couldn't hear that. Tap me and say it again, or type it.");
      this.showForm();
    } else if (this.state === "thinking") {
      this.nobody();
    }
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

  // `clip` is the sound made by the app in voice mode. Without one, the browser speaks.
  speak(text, clip, then) {
    this.set("speaking");
    this.show(text);
    this.saying = text;
    let over = false;
    let timer;
    const finish = () => {
      if (over) return;
      over = true;
      clearTimeout(timer);
      this.finish = null;
      then();
    };
    this.finish = () => { over = true; clearTimeout(timer); };
    if (clip) {
      this.voiceName = "voice mode";
      const player = this.player;
      const beat = setInterval(() => this.blob.pulse(0.8), 260);
      timer = setTimeout(() => { clearInterval(beat); finish(); }, 8000 + text.length * 130);
      this.finish = () => { over = true; clearTimeout(timer); clearInterval(beat); };
      player.onended = () => { clearInterval(beat); finish(); };
      player.onerror = () => {
        if (over) return;
        this.finish();
        if (!this.unplayed) this.emit("trouble", { id: newId(), what: `Voice mode made the sound, but the browser couldn't play it (${player.error?.message || "blocked"})` });
        this.unplayed = true; // say so only once
        this.speak(text, "", then);
      };
      player.src = clip;
      player.play().catch((e) => e.name === "AbortError" || player.onerror());
      return;
    }
    if (this.data.better && !this.data.before && clip === "") this.set("speaking", "Voice mode isn't working right now, so this is the browser's voice");
    const lang = this.data.lang || "en-IN";
    const voice = this.voice(lang);
    // If the browser never reports the end, or has no voice, move on after a reading pause.
    timer = setTimeout(finish, voice ? 4000 + text.length * 130 : 600 + text.length * 45);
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
    this.player.onended = this.player.onerror = null;
    this.player.pause();
    this.take?.end(null);
    this.take = null;
    if (this.rec) {
      const rec = this.rec;
      this.rec = null;
      rec.abort();
    }
  }

  // Speak whatever is ready, then listen again once the reply is complete.
  advance() {
    const { turn = 0, sentences = [], clips = [], better, done } = this.data;
    if (!turn || turn <= this.muted || this.finish) return;
    if (this.next < sentences.length) {
      const clip = clips[this.next];
      if (better && clip == null) return this.set("thinking");  // its sound is still being made
      this.speak(sentences[this.next++], clip, () => this.advance());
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
    this.refresh(data.poll ? 300 : 0);
    if (data.heard && this.started) this.understood(data.heard);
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
    for (const k of ["started", "turn", "next", "waiting", "muted", "quiet", "deaf", "heard", "earsDown", "player"]) this[k] = old[k];
    this.show(old.caption.textContent, old.caption.classList.contains("theirs"));
    if (!old.form.hidden) this.showForm();
    if (old.state === "thinking") this.set("thinking");
  }

  // Stop without giving up the reply: a cut-off sentence or question is picked up again later.
  pause() {
    if (this.finish) this.next--;
    if (this.rec || this.take) this.waiting = true;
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
