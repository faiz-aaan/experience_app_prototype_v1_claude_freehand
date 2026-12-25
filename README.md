# Food guide

A friend who knows where to eat in Chennai. You talk, it talks back, and what it finds appears as a list with pictures for you to choose from.

- It remembers what you eat, what you like and where you've been, and asks later how a place was.
- It doesn't send you back to a place you've visited unless you ask.
- When you're open to ideas, it adds a few hidden gems and a twist: your taste, fused with a cuisine next door.
- Ask for more and you get places you haven't seen yet, not the same ones again.
- Ask anything about a place, or compare a few. It reads recent Google reviews and details and tells you what they say.
- **How it thinks** opens a side panel that shows each step behind a reply while it happens: what it thought, searched, filtered and scored. Its Memory tab shows what's saved about you, every change, and what each thing is used for.
- **Voice mode** gives it a better voice and better hearing, in any browser. Off, it uses your browser's own.
- When it can't suggest well, it shows style cards. Tap the kinds of food you fancy and it searches for those.

## Run it

You need Python 3.10 or newer, Chrome or Edge, and an [OpenRouter key](https://openrouter.ai/settings/keys).

Windows (PowerShell):

```powershell
git clone https://github.com/faiz-aaan/experience_app_prototype_v1_claude_freehand
cd experience_app_prototype_v1_claude_freehand
python -m venv ..\.venv
..\.venv\Scripts\python -m pip install --no-compile -r requirements.txt
copy .env.example .env
notepad .env
..\.venv\Scripts\python -m streamlit run app.py --server.address localhost
```

The packages go in `.venv` one folder up, and `--no-compile` skips some extra files, because Windows refuses very long paths.

On macOS or Linux, run `python3 -m venv .venv`, then use `.venv/bin/python` and `cp`.

Put your key after `OPENROUTER_API_KEY=` when Notepad opens the file, and save it. Then tap the coloured shape, allow the microphone, and talk. Location is optional and lets it answer "near me". Edge usually has the most natural voices.

## Share a conversation

**Download chat** gives you a readable `.md` file: what you both said, what the guide searched, showed and saved, how long it took, what each reply cost, and any problems. It has no keys, but it does include what the guide knows about you, so read it before you share it.

## Sharing it

The app runs on Streamlit Community Cloud as it is. Put the lines from your `.env` under **Secrets**, written as `NAME = "value"`. Use a separate OpenRouter key with its own credit limit, because the app's memory and its spending counter can start again when the host restarts.

## What it costs

It uses Claude Haiku 5.5, which OpenRouter lists at $0.10 per million input tokens and $0.50 per million output tokens. The app adds up what it spends, shows it live on the small card in the corner (tap it to fold it), and stops calling the AI at `SPEND_LIMIT_USD` (default $1.50). A reply already in progress can go slightly past that. For a hard stop, also set a credit limit on the key in OpenRouter.

Maps are free, and so is the browser's own voice. Your browser's maker may process your speech online.

**Voice mode** uses the same OpenRouter key and counts towards the same limit. It works in Brave too.

| Job | First choice | If that stops working |
|---|---|---|
| Listening | Whisper Large v3, about $0.03 an hour of speech | Whisper Large v3 Turbo, then the browser |
| Talking | Fish Audio S3 Pro, the free version | Kokoro at $0.99 per million letters (English and Hindi), then the browser |

In voice mode, OpenRouter and the company running each model get your recording or the guide's words. The app doesn't keep recordings. Run `python -m checks.voice` to hear each voice and check that your key can use them.

## Where places come from

1. A starter list of 159 places in `data/chennai.json`, gathered from public web pages. Their distances are measured from the neighbourhood, so they are approximate.
2. OpenStreetMap, downloaded once and refreshed every 30 days. It needs no key. Many entries have no opening hours.
3. Google Places, only if you add `GOOGLE_PLACES_API_KEY`. It adds photos, ratings, reviews, prices, live opening hours and many more places. A question about a place, or a twist, is one more search. Without it, the list shows drawings of the food. To get a key, create a project in the [Google Cloud console](https://console.cloud.google.com/), turn on billing, enable **Places API (New)** and create an API key restricted to that API. The app stops using Google at 6,500 searches or 6,500 photos a month, below the 7,000 of each that Google gives free in India. A free [Maps Demo Key](https://developers.google.com/maps/demo-key) also works, without billing, for 100 searches a day and no photos. Google lists [free monthly usage for India](https://developers.google.com/maps/billing-and-pricing/india).

When Google can't answer, or you ask what's new, the guide can search the web through OpenRouter. OpenRouter lists that at $0.007 a search, plus the AI's reading. The app allows 100 a month, and counts them in the spending limit.

## How it fits together

| File | What it does |
|---|---|
| `app.py` | The page: the orb, what the guide shows, and the **You** menu |
| `style.css` | How the page looks |
| `guide/voice/` | The moving shape, and listening and speaking in the browser |
| `guide/meter/` | The cost card |
| `guide/trace.py`, `guide/inside/` | The record of each reply's steps, and the How it thinks panel |
| `guide/screen/` | The list, style cards, plans, routes and notes |
| `guide/styles.py` | The kinds of food on the style cards |
| `guide/agent.py` | The conversation with Claude and the tools it can use |
| `guide/prompt.py` | The guide's character and rules |
| `guide/places.py` | Finds places and applies the firm rules: visited, diet, budget, distance, something new |
| `guide/mixer.py` | Decides how much luck, how many hidden gems and which twists go in a list |
| `guide/plan.py` | For several stops, such as biryani and then dessert: which places go well together |
| `guide/speech.py` | Voice mode: turns recordings into words, and sentences into sound |
| `guide/web.py` | Searches the web when Google can't answer |
| `guide/report.py` | Writes the file you get from **Download chat** |
| `guide/memory.py` | What it remembers, in `guide.db` on your computer |

For another city, copy `data/chennai.json`, change its contents and set `CITY_FILE`.

## Tests

```
pip install pytest
pytest
```

The tests use a stand-in for Claude, so they cost nothing.

`checks/` tries the guide on 41 very different requests, such as a first date, an allergy, a food crawl and Tamil mixed with English:

| Command | What it does | Cost |
|---|---|---|
| `python -m checks.offline` | Puts each one through the search, without the AI | Free |
| `python -m checks.live` | Asks the real guide with your keys, and saves the answers in `check-results.md`. Add `--cases 3,6` for only those | Stops at $0.15 |
| `python -m checks.voice` | Lets you hear each voice mode voice, and tests the listening | Under 1 cent |
| `python -m checks.mixer OUT --google` | Makes lists with and without the mixer for six personas, to compare | About 60 Google searches |
