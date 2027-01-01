<!-- CLAUDE.md: rules every Claude Code session in this project must follow. -->
# ATC Radar Simulator: session rules

`SRS.md` is the specification. This folder is the `atc-radar/` root of SRS section 3.1.

`SRS.docx` is the original Word version, kept for reference only. `SRS.md` has approved amendments (Appendix E) that the Word file lacks, so never work from `SRS.docx`.

## Stack
- Python 3.10+, standard library only at runtime. No pip packages (C-02).
- Vanilla HTML, CSS and JavaScript. No frameworks, no build step (C-03).
- Node.js is used only to run JavaScript tests.

## Structure and data
- Follow the folder structure in SRS section 3.1 and the data models in section 11 exactly.
- If the SRS contradicts itself or needs a file, field or column it does not list, ask; do not invent one silently. Decisions go into SRS.md first, then into code (SRS 14.3).

## Secrets
- The Gemini API key is read from `.env` on the server only. It must never reach the browser, logs or responses (C-04, NFR-SEC-01).
- Never print, commit or ask for the key. `.env` stays git-ignored.

## Code
- Put a header comment in every file saying what it does. Formats without comments (JSON, JSONL) are exempt.
- Cite requirement IDs (e.g. `FR-CON-04`) in comments next to the code that implements them, and in tests.
- Put constants in config files (SRS Appendix B, NFR-MNT-02), not scattered literals.

## Phases
- Build one phase at a time (SRS 14.2), implementing only its requirement IDs. Never start a later phase unless asked.
- Each phase ends with its tests from SRS section 13.1 passing. Where 13.1 lists no suite for a phase, check its "Done when" column in 14.2.
- Do not change earlier phases' behaviour unless a requirement says so.
- Finish with a table (requirement ID | file | function) and list anything not done.

## Tests (from the project root, once they exist)
- `node tests/conflict.test.js`
- `node tests/command.test.js`
- `node tests/live.test.js`
- `python -m unittest tests.test_pipeline` (also `test_phraseology`, `test_schema`, `test_gemini`, `test_api`, `test_public`)
