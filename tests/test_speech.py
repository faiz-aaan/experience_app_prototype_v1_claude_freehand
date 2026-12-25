import pytest
import requests

from guide import speech as module
from guide.speech import Speech, for_ears
from guide.web import names_in


class Reply:
    def __init__(self, status=200, content=b"", kind="audio/mpeg", body=None):
        self.status_code, self.content, self.headers, self.text, self.ok = status, content, {"content-type": kind}, "no", status < 400
        self.json = lambda: body

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError("no", response=self)


@pytest.fixture
def voice(guide, memory, monkeypatch):
    """Voice mode with a stand-in for OpenRouter. Tests set `answer`: a function from a request to a reply."""
    v = Speech(guide.settings, memory, ["Adyar", "Mylapore"])
    v.sent = []

    def post(url, json, **k):
        v.sent.append((url, json))
        return v.answer(json)

    monkeypatch.setattr(requests, "post", post)
    return v


def test_hears_words_and_counts_the_cost(voice, memory):
    voice.answer = lambda body: Reply(body={"text": " biryani near\nAdyar ", "usage": {"cost": 0.0004}})
    assert voice.hear("AAAA", "webm", "en", 3) == "biryani near Adyar"
    url, body = voice.sent[0]
    assert url.endswith("/v1/audio/transcriptions") and body["input_audio"] == {"data": "AAAA", "format": "webm"}
    assert "Mylapore" in body["prompt"] and memory.spent() == pytest.approx(0.0004)


def test_listening_moves_on_when_a_model_fails(voice):
    voice.answer = lambda body: Reply(500) if body["model"] == module.EARS[0] else Reply(body={"text": "dosa"})
    assert voice.hear("A", "webm", "en", 3) == "dosa"
    voice.answer = lambda body: Reply(402)
    assert voice.hear("A", "webm", "en", 3) is None and "402" in voice.problem


def test_silence_and_a_repeated_hint_are_nothing(voice):
    voice.answer = lambda body: Reply(body={"text": voice.hint})
    assert voice.hear("A", "webm", "en") == ""
    voice.answer = lambda body: Reply(body={"text": "Adyar"})
    assert voice.hear("A", "webm", "en") == "Adyar"


def test_speaks_with_the_free_voice_first(voice, memory):
    voice.answer = lambda body: Reply(content=b"mp3")
    assert voice.say("It's ₹1,200, and 2 km away.", "ta").result() == (b"mp3", "audio/mpeg")
    assert voice.sent[0][1]["input"] == "It's 1,200 rupees, and 2 kilometres away." and memory.spent() == 0


def test_the_next_voice_takes_over_and_stays(voice, memory):
    voice.answer = lambda body: Reply(429) if ":free" in body["model"] else Reply(content=b"k")
    for _ in range(3):
        assert voice.say("Hello.", "en").result() == (b"k", "audio/mpeg")
    assert [b["model"] for _, b in voice.sent].count(module.SPEAKERS[0].model) == module.STRIKES
    assert memory.spent() > 0
    assert voice.say("வணக்கம்", "ta").result() is None  # so the browser speaks


def test_raw_sound_gets_a_header(voice):
    voice.answer = lambda body: Reply(400) if body["response_format"] == "mp3" else Reply(content=b"\0\0" * 9, kind="audio/pcm;rate=16000")
    sound, kind = voice.say("Hi.", "en").result()
    assert sound[:4] == b"RIFF" and kind == "audio/wav" and int.from_bytes(sound[24:28], "little") == 16000


def test_nothing_is_bought_past_the_limit(voice, memory):
    memory.add_spend(5)
    voice.answer = lambda body: Reply(429)
    assert voice.hear("A", "webm", "en") is None and voice.say("Hi.", "en").result() is None
    assert not any("kokoro" in b["model"] for _, b in voice.sent)


def test_what_a_voice_would_stumble_over():
    assert for_ears("₹200 to ₹400,  1.6 km off") == "200 rupees to 400 rupees, 1.6 kilometres off"


@pytest.mark.parametrize("notes, names", [
    ("Names: Avasyah; Soo Full Café by Sharon.\n\n- **Avasyah**, Egmore", ["Avasyah", "Soo Full Café by Sharon"]),
    ("**Names:** One Cafe; Two (ECR)", ["One Cafe", "Two"]),
    ("Six opened.\n- **Avasyah, Egmore:** nice\n- **CLAP Café**, ECR", ["Avasyah", "CLAP Café"]),
    ("Nothing found.", []),
])
def test_names_in_web_notes(notes, names):
    assert names_in(notes) == names


def test_a_voice_that_failed_gets_another_chance(voice, monkeypatch):
    voice.answer = lambda body: Reply(429) if ":free" in body["model"] else Reply(content=b"k")
    for _ in range(3):
        voice.say("Hello.", "en").result()
    tried = len([1 for _, b in voice.sent if b["model"] == module.SPEAKERS[0].model])
    now = module.time.monotonic()
    monkeypatch.setattr(module.time, "monotonic", lambda: now + module.REST + 1)
    voice.say("Hello again.", "en").result()
    assert len([1 for _, b in voice.sent if b["model"] == module.SPEAKERS[0].model]) == tried + 1
