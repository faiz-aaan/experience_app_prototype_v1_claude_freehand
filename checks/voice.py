"""Tries every voice mode model with your key: each voice says a line, and each listener writes down what it heard.

    python -m checks.voice

It costs less than a cent. The sounds go in voice-samples/, so you can compare the voices.
"""

from __future__ import annotations

import base64
import tempfile
import time
from pathlib import Path

from guide import config, speech
from guide.config import ROOT
from guide.memory import Memory
from guide.places import Places

LINES = {"en": "For biryani near Adyar, I'd go to Nair Mess. It's about ₹300 each, and only 2 km away.",
         "hi": "अड्यार के पास कैलाश पर्वत अच्छा रहेगा।", "ta": "அடையாறு பக்கத்தில் நல்ல பிரியாணி கிடைக்கும்."}
OUT = ROOT / "voice-samples"


def main() -> None:
    settings = config.load()
    if settings.provider != "openrouter":
        raise SystemExit("Voice mode needs an OpenRouter key in .env.")
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        memory, real = Memory(Path(folder) / "check.db"), Memory(settings.db_path)
        areas = list(Places(settings.city_file, memory).areas)
        speakers, ears, sample = speech.SPEAKERS, speech.EARS, None
        for speaker in speakers:
            for language, line in LINES.items():
                speech.SPEAKERS = (speaker,)
                tool, began = speech.Speech(settings, memory, areas), time.monotonic()
                if not (speaker.voices.get(language) or speaker.voices.get("")):
                    continue
                made = tool.say(line, language).result()
                took = time.monotonic() - began
                if not made:
                    print(f"FAILED  {speaker.model} ({language}): {tool.problem}")
                    continue
                kind = "wav" if made[1] == "audio/wav" else "mp3"
                file = OUT / f"{speaker.model.split('/')[1].replace(':', '-')}-{language}.{kind}"
                file.write_bytes(made[0])
                print(f"ok      {speaker.model} ({language}): {took:.1f} s, saved {file.name}")
                if language == "en":
                    sample = sample or (base64.b64encode(made[0]).decode(), kind)
        for ear in ears if sample else ():
            speech.EARS = (ear,)
            tool, began = speech.Speech(settings, memory, areas), time.monotonic()
            text = tool.hear(*sample, "en", 6)
            print(f"{'ok     ' if text else 'FAILED '} {ear}: {time.monotonic() - began:.1f} s, heard: {text or tool.problem}")
        real.add_spend(memory.spent(), "Tests")
        print(f"\nSpent ${memory.spent():.5f}. Play the files in {OUT} to compare the voices.")


if __name__ == "__main__":
    main()
