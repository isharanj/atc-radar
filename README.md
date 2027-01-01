<!-- README.md: project overview and run steps. Stub; completed in Phase 10 (SRS 14.2). -->
# ATC Radar Simulator

A browser-based air traffic control radar with conflict detection, live ADS-B data, traffic analytics, and typed or spoken commands parsed by Gemini.

For education and demonstration only. It never instructs real aircraft.

**Status:** Phase 2 (conflict detection and resolution) complete. Live data, analytics and commands are not built yet.

## Requirements

- Python 3.10+ (standard library only)
- Node.js 18+ (only for the JavaScript tests)
- Chrome or Edge for voice input; any modern browser otherwise
- Optional: a Gemini API key. Without one, commands use the rule-based parser.

## Setup

Copy `.env.example` to `.env` and set `GEMINI_API_KEY`. Never commit `.env`.

## Run

`python server.py`, then open http://localhost:8000

## Test

`node tests/conflict.test.js`

## Documentation

- `SRS.md`: requirements and build plan (current)
- `SRS.docx`: original Word version, without later amendments
- `CLAUDE.md`: rules for Claude Code sessions
