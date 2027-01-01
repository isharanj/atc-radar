<!-- README.md: project overview and run steps. Stub; completed in Phase 10 (SRS 14.2). -->
# ATC Radar Simulator

A browser-based air traffic control radar with conflict detection, live ADS-B data, traffic analytics, and typed or spoken commands parsed by Gemini.

For education and demonstration only. It never instructs real aircraft.

**Status:** Phase 9 (evaluation of the command parsers) complete. Only the final polish is left.

## Requirements

- Python 3.10+ (standard library only)
- Node.js 18+ (only for the JavaScript tests)
- Chrome or Edge for voice input; any modern browser otherwise
- Optional: a Gemini API key. Without one, commands use the rule-based parser.

## Setup

Copy `.env.example` to `.env` and set `GEMINI_API_KEY`. Never commit `.env`.

Live data needs no account. To use an OpenSky account, also set `OPENSKY_CLIENT_ID` and `OPENSKY_CLIENT_SECRET`.

## Run

`python server.py`, then open http://localhost:8000

## Record traffic

- `python server.py --collect EGLL,OMDB` records while the radar runs
- `python -m pipeline.collector --airports EGLL --minutes 60` records on its own
- `python -m pipeline.seed_demo --airport VIDP --days 7` writes synthetic demo history

Traffic is stored in `data/atc.db`. In January 2027 adsb.lol allowed 500 requests a day. Each airport uses one per cycle, so the default 15 s lasts about two hours; add `--interval 180` to record one airport all day.

## Analyse traffic

Open http://localhost:8000/analytics.html, or run `python -m pipeline.analytics --airport VIDP --days 7`. Add `--csv DIR` or `--json FILE` to export. Every query is in `analysis/queries.sql`.

Without the server, the dashboard shows `web/data/demo-report.json`. To rebuild it, run `seed_demo` with `ATC_DB` set to a new file, then `python -m pipeline.analytics --airport VIDP --json web/data/demo-report.json`.

## Commands

Type in the bar under the radar, or press Speak in Chrome or Edge: "IndiGo 6516, climb flight level 360 and turn left heading 270". `/` jumps to the bar, and Up and Down recall earlier commands. Without a callsign, the command goes to the selected aircraft. A command that would create a new conflict asks first. Commands work only on simulated aircraft.

The rules in `ai/rules.py` answer what they fully understand, and Gemini reads the rest when a key is set; the result card says which. With `PARSER_MODE = "gemini-first"` in `ai/config.py`, Gemini reads every command.

"Descend to 2000 feet" means that level, and "descend by 2000 feet" a change. Without either word it is a level too, but the radar asks if that is more than 10,000 ft away; answer "to" or "by".

When something is missing, the radar asks, and "Answering: …" shows above the bar. Reply with just the missing part ("IndiGo 6516", "three four zero", "by"), or give a new command, which replaces the unfinished one. The question ends after 30 s, or with Escape or Cancel. To correct yourself, say "correction" and the new value: "flight level three four, correction, three six zero".

A key added to or removed from `.env` counts at once, without a restart. The terminal shows why Gemini was not used. Every command is stored in the `command_log` table.

With Speak, the browser sends the sound to its own speech service (Google's in Chrome). With a Gemini key, the text and the simulated traffic go to Google.

The prompt is `ai/prompts/command_parser.md`; raise the version in its first line whenever you change it.

## Evaluate the parsers

`python -m ai.evals.run --parser both` scores the rules and Gemini on the 107 labelled cases in `ai/evals/commands.jsonl` and the 15 held-out cases in `ai/evals/holdout.jsonl`, and writes `ai/evals/report.md`. `--models A B` compares models. Raw results go to `data/eval_results.json`.

Gemini's answers are cached in `data/eval_cache.json`, so a second run is quick and gives the same scores. `--no-cache` asks again: about 10 minutes and 122 requests or more per model. Google's free tier allowed 500 requests a day per model in January 2027, shared with the app. A run that hits the limit continues later without `--no-cache`.

To add a case, copy a line and give it a new `id`. Use `"source": "real"` only for text from `command_log`. `also_acceptable` lists other outcomes that are right too. `tests.test_schema` checks every label.

## Test

`node tests/conflict.test.js`

`node tests/command.test.js`

`python -m unittest tests.test_pipeline`

`python -m unittest tests.test_api`

`python -m unittest tests.test_phraseology tests.test_schema tests.test_gemini`

## Documentation

- `SRS.md`: requirements and build plan (current)
- `SRS.docx`: original Word version, without later amendments
- `CLAUDE.md`: rules for Claude Code sessions
