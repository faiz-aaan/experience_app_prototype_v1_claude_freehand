"""Voice mode: better listening and talking than the browser's own, through OpenRouter.

Each job has a short list of models, best first. If one stops working, the next takes over. If none are left, the page
goes back to the browser's voice.
"""

from __future__ import annotations

import io
import logging
import re
import time
import wave
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

from .config import Settings
from .memory import Memory

log = logging.getLogger(__name__)

EARS = ("openai/whisper-large-v3", "openai/whisper-large-v3-turbo")
EAR_PRICE = 0.0000085  # dollars a second, used only if the reply doesn't say what it cost
STRIKES = 2  # failures in a row before a model is left alone for a while
REST = 300  # seconds


@dataclass(frozen=True)
class Speaker:
    model: str
    voices: dict[str, str] = field(default_factory=dict)  # by language; "" is for any other
    price: float = 0.0  # dollars per million units
    by_bytes: bool = False

    def cost(self, text: str) -> float:
        return self.price * len(text.encode() if self.by_bytes else text) / 1e6


SPEAKERS = (
    Speaker("fish-audio/s3-pro:free", {"": "933563129e564b19a115bedd57b7406a"}),  # Fish calls this voice Sarah
    Speaker("hexgrad/kokoro-82m", {"en": "af_heart", "hi": "hf_alpha"}, 0.99),  # speaks no other Indian language
)


def for_ears(text: str) -> str:
    """Write out what a voice would stumble over."""
    text = re.sub(r"₹\s*(\d[\d,]*(?<!,))", r"\1 rupees", text)
    text = re.sub(r"(?<=\d)\s*km\b", " kilometres", text)
    return re.sub(r"\s+", " ", text).strip()


def as_wav(pcm: bytes, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


class Speech:
    def __init__(self, settings: Settings, memory: Memory, words: list[str]):
        """`words` are names it should expect to hear, such as the city's areas."""
        self.settings, self.memory = settings, memory
        self.hint = "Talking about where to eat. Names you may hear: " + ", ".join(words)[:500]
        self.ready = settings.provider == "openrouter"
        self.problem = ""
        self._failed: Counter = Counter()
        self._failed_at: dict[str, float] = {}
        self._pool = ThreadPoolExecutor(3)

    def _post(self, path: str, body: dict, timeout: int) -> requests.Response:
        r = requests.post(self.settings.base_url.rstrip("/") + "/v1/audio/" + path, json=body, timeout=timeout,
                          headers={"Authorization": f"Bearer {self.settings.api_key}"})
        if not r.ok:
            self.problem = f"{body['model']} answered {r.status_code}: {r.text[:200]}"
        r.raise_for_status()
        return r

    def _gave_up(self, model: str, error: Exception) -> None:
        self._failed[model] += 1
        self._failed_at[model] = time.monotonic()
        if not isinstance(error, requests.HTTPError):  # an HTTP error has already left its reason
            self.problem = f"{model}: {type(error).__name__}"
        log.warning("Voice mode: %s", self.problem)

    def _resting(self, model: str) -> bool:
        """True while a model that keeps failing is left alone. After that it gets one more try at a time."""
        return self._failed[model] >= STRIKES and time.monotonic() - self._failed_at[model] < REST

    def _can_pay(self) -> bool:
        return self.memory.spent() < self.settings.spend_limit

    # Listening
    def hear(self, audio: str, kind: str, language: str, seconds: float = 0) -> str | None:
        """Turn a base64 recording into words. An empty answer means nobody spoke, and None that it didn't work."""
        if not self._can_pay():
            self.problem = "The spending limit is reached"
            return None
        for model in EARS:
            if self._resting(model):
                continue
            try:
                reply = self._post("transcriptions", {
                    "model": model, "language": language, "prompt": self.hint, "temperature": 0,
                    "input_audio": {"data": audio, "format": kind}}, 20).json()
                text = " ".join((reply.get("text") or "").split())
            except (requests.RequestException, ValueError, AttributeError) as e:
                self._gave_up(model, e)
                continue
            self._failed[model] = 0
            cost = (reply.get("usage") or {}).get("cost")
            self.memory.add_spend(cost if isinstance(cost, (int, float)) else seconds * EAR_PRICE, "Voice")
            return "" if len(text.split()) > 5 and text in self.hint else text  # given silence, it can repeat the hint
        return None

    # Talking
    def say(self, text: str, language: str) -> Future:
        """Start making the sound for a sentence. It gives (sound, type), or None if it didn't work."""
        return self._pool.submit(self._speak, for_ears(text), language)

    def _speak(self, text: str, language: str) -> tuple[bytes, str] | None:
        for speaker in SPEAKERS:
            voice = speaker.voices.get(language) or speaker.voices.get("")
            if not voice or self._resting(speaker.model) or (speaker.price and not self._can_pay()):
                continue
            body = {"model": speaker.model, "input": text, "voice": voice}
            try:
                try:
                    r = self._post("speech", {**body, "response_format": "mp3"}, 12)
                except requests.HTTPError as e:
                    if e.response is None or e.response.status_code != 400:
                        raise
                    r = self._post("speech", {**body, "response_format": "pcm"}, 12)  # some only have raw sound
                sound, kind = r.content, r.headers.get("content-type", "").lower()
                if not sound or "json" in kind:
                    raise ValueError("no sound came back")
            except (requests.RequestException, ValueError) as e:
                self._gave_up(speaker.model, e)
                continue
            self._failed[speaker.model] = 0
            self.memory.add_spend(speaker.cost(text), "Voice")
            if "pcm" in kind or "l16" in kind:
                rate = re.search(r"rate=(\d+)", kind)
                return as_wav(sound, int(rate[1]) if rate else 24000), "audio/wav"
            return sound, "audio/mpeg"
        return None
