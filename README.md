# Food guide

A friend who knows where to eat in Chennai. You talk, it talks back, and the screen stays empty until something is worth seeing.

- It remembers what you eat, what you like and where you've been, and asks later how a place was.
- It doesn't send you back to a place you've visited unless you ask.
- When it suggests, it mixes something near your taste with something new.

## Run it

You need Python 3.10 or newer, Chrome or Edge, and an [OpenRouter key](https://openrouter.ai/settings/keys).

Windows (PowerShell):

```powershell
git clone https://github.com/faiz-aaan/experience_app_prototype_v1_claude_freehand
cd experience_app_prototype_v1_claude_freehand
python -m venv $HOME\food-guide-env
& $HOME\food-guide-env\Scripts\python -m pip install -r requirements.txt
copy .streamlit\secrets.toml.example .streamlit\secrets.toml
notepad .streamlit\secrets.toml
& $HOME\food-guide-env\Scripts\python -m streamlit run app.py --server.address localhost
```

The packages go in a folder with a short path because Windows refuses very long ones.

On macOS or Linux, run `python3 -m venv .venv`, then use `.venv/bin/python` and `cp`.

Put your key in `secrets.toml` when Notepad opens it. Then tap the orb, allow the microphone, and talk. Location is optional and lets it answer "near me". Edge usually has the most natural voices.

## What it costs

It uses Claude Haiku 5.5, which OpenRouter lists at $0.10 per million input tokens and $0.50 per million output tokens. The app adds up what it spends, shows it under **You**, and stops calling the AI at `SPEND_LIMIT_USD` (default $1.50). A reply already in progress can go slightly past that. For a hard stop, also set a credit limit on the key in OpenRouter.

Voice and maps are free. Your browser's maker may process your speech online.

## Where places come from

1. A starter list of 74 places in `data/chennai.json`, gathered from public web pages. Their distances are measured from the neighbourhood, so they are approximate.
2. OpenStreetMap, downloaded once and refreshed every 30 days. It needs no key. Many entries have no opening hours.
3. Google Places, only if you add `GOOGLE_PLACES_API_KEY`. It adds ratings and live opening hours. To get a key, create a project in the [Google Cloud console](https://console.cloud.google.com/), turn on billing, enable **Places API (New)** and create an API key restricted to that API. Google lists [free monthly usage for India](https://developers.google.com/maps/billing-and-pricing/india).

## How it fits together

| File | What it does |
|---|---|
| `app.py` | The page: the orb, what the guide shows, and the **You** menu |
| `guide/voice/` | The orb: listening and speaking in the browser |
| `guide/agent.py` | The conversation with Claude and the tools it can use |
| `guide/prompt.py` | The guide's character and rules |
| `guide/places.py` | Finds places and applies the firm rules: visited, diet, budget, distance, something new |
| `guide/memory.py` | What it remembers, in `guide.db` on your computer |

For another city, copy `data/chennai.json`, change its contents and set `CITY_FILE`.

## Tests

```
pip install pytest
pytest
```

The tests use a stand-in for Claude, so they cost nothing.
