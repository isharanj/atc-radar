<!-- README.md: project overview and run steps. Stub; completed in Phase 10 (SRS 14.2). -->
# ATC Radar Simulator

A browser-based air traffic control radar with conflict detection, live ADS-B data, traffic analytics, and typed or spoken commands parsed by Gemini.

For education and demonstration only. It never instructs real aircraft.

**Status:** Phase 6 (command parsing rules and guardrails) complete. Commands are not connected to the radar page yet.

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

## Test

`node tests/conflict.test.js`

`python -m unittest tests.test_pipeline`

`python -m unittest tests.test_api`

`python -m unittest tests.test_phraseology tests.test_schema`

## Documentation

- `SRS.md`: requirements and build plan (current)
- `SRS.docx`: original Word version, without later amendments
- `CLAUDE.md`: rules for Claude Code sessions
