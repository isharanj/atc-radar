<!-- README.md: what the project does, how to run it, how it works and how well (SRS 14.2, Phase 10). -->
# ATC Radar Simulator

A browser-based air traffic control radar that predicts conflicts between aircraft, suggests how to solve them, shows live ADS-B traffic, analyses recorded traffic, and obeys typed or spoken instructions.

It uses only the Python standard library and plain HTML, CSS and JavaScript. There is nothing to install and no build step.

**For education and demonstration only.** It never instructs real aircraft.

![Radar at Delhi with twelve simulated aircraft; two are amber, joined by a dashed line with the time to conflict, and a card suggests two solutions](docs/radar.png)

- **Radar:** simulated traffic around nine airports, or real aircraft from adsb.lol, adsb.fi and OpenSky. Without a feed, a 30-minute recording of London Heathrow plays instead.
- **Conflicts:** pairs that will lose separation in the next 2 to 5 minutes, each with up to two tested solutions.
- **Commands:** "IndiGo 6516, climb flight level 360 and turn left heading 270", typed or spoken, with a spoken readback.
- **Analytics:** recorded or synthetic traffic in SQLite, with a dashboard of hotspots, busy hours and risky altitudes.

**Contents:** [Run it](#run-it) · [Use it](#use-it) · [Demo](#demo) · [Architecture](#architecture) · [Conflict algorithm](#conflict-algorithm) · [Data pipeline](#data-pipeline) · [AI commands](#ai-commands) · [Threat model](#threat-model) · [Public site](#public-site) · [Privacy](#privacy) · [Evaluation](#evaluation) · [Tests](#tests) · [Limitations](#limitations) · [Future work](#future-work) · [Viva questions](#viva-questions)

## Run it

You need Python 3.10 or later and a modern browser. Voice input needs Chrome or Edge. Node.js 18 or later is used only for the JavaScript tests.

```text
python -m pipeline.seed_demo     # optional: a week of synthetic Delhi traffic for the dashboard
python server.py
```

Open http://localhost:8000.

Commands work without an API key, through the built-in rules. To let Gemini read looser phrasings, copy `.env.example` to `.env` and set `GEMINI_API_KEY` (free from Google AI Studio). `.env` is git-ignored, and a change to it counts at once, without a restart.

| Setting in `.env` | Meaning |
| --- | --- |
| `GEMINI_API_KEY` | Optional. Without it, the rules read every command |
| `GEMINI_MODEL` | Default `gemini-3.5-flash-lite` |
| `OPENSKY_CLIENT_ID`, `OPENSKY_CLIENT_SECRET` | Optional OpenSky account |
| `ATC_DB` | Another database file than `data/atc.db` |

The settings of the public website are under [Public site](#public-site). Without `PUBLIC=1` they do nothing.

**What leaves your computer.** Live mode and recording ask adsb.lol, adsb.fi or OpenSky for traffic. With a Gemini key, the text of a command and the simulated traffic go to Google. With Speak, the browser sends the sound to its own speech service (Google's, in Chrome). The pages load two fonts from Google Fonts.

## Use it

**Radar.** Click an aircraft, or press Tab to reach the radar and use the arrow keys; Escape clears the selection. Green means separated, amber a predicted conflict, red lost separation. "Apply" on a conflict card carries out the suggestion. In Live mode suggestions are advisory and commands are refused.

**Live traffic.** The default source asks adsb.lol first, and adsb.fi when adsb.lol refuses or does not answer. The status line names the one that answered. If no source has given data for a minute, or none within 8 seconds at the start, an amber banner says "Recorded traffic, London Heathrow" with its date and time, and the recording plays in a loop. The radar keeps asking and returns to live traffic at the first answer. For a demo without internet, choose Source → Recorded in Live mode.

**Commands.** `/` jumps to the command bar, and Up and Down recall earlier commands. Without a callsign, the command goes to the selected aircraft.

**Record real traffic.** `python server.py --collect EGLL,OMDB` records while the radar runs; `python -m pipeline.collector --airports EGLL --minutes 60` records on its own. In January 2027 adsb.lol allowed 500 requests a day, which the default 15 s interval uses up in about two hours with one airport. `--interval 180` lasts all day.

**Analyse it.** Open http://localhost:8000/analytics.html, or run `python -m pipeline.analytics --airport VIDP --days 7`, with `--csv DIR` or `--json FILE` to export. Without the server, the dashboard shows a bundled report.

![Dashboard for Delhi with a headline finding, six key figures, a map of conflict hotspots over traffic density, and a list of the top five hotspots](docs/dashboard.png)

The figures in this picture come from synthetic traffic, as the page says. They describe the generator, not the real Delhi.

## Demo

About five minutes. Step 4b needs a Gemini key with quota left.

1. Run `python -m pipeline.seed_demo`, then `python server.py --collect EGLL`, and open the radar at Delhi.
2. Two aircraft are amber, with a countdown to their conflict.
3. Press Apply on the conflict card. The conflict clears and the log records it.
4. Press Speak and instruct an IndiGo aircraft on the radar:
   - **4a.** A clear command, "IndiGo 6516 climb flight level 360". The card shows the source **rules**.
   - **4b.** A loosely worded one, "IndiGo 6516 could you take it up to flight level 380 for me". The card shows the source **Gemini**.

   Both times the readback is spoken and the aircraft climbs.
5. Give an instruction that causes a conflict. A warning appears, and Cancel leaves the aircraft unchanged.
6. Remove the key from `.env`. Clear commands still work, and the card shows the source rules.
7. Switch to Live at London Heathrow. Real aircraft appear, and commands are refused.
8. Open Analytics. Delhi shows the synthetic week, and EGLL appears after a few minutes of recording.
9. Show the scores in [ai/evals/report.md](ai/evals/report.md).

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    SIM["sim.js<br>simulated traffic"] --> APP["app.js"]
    LIVE["live.js<br>live traffic"] --> APP
    REC["replay.js<br>recorded sample"] --> LIVE
    APP --> CON["conflict.js<br>predict, detect, resolve"]
    APP --> RAD["radar.js<br>canvas"]
    CMD["command.js<br>command bar, voice"] --> APP
    DASH["analytics.js<br>dashboard"]
  end
  subgraph Server ["Python server on 127.0.0.1"]
    SRV["server.py"]
    AI["ai/<br>normalise, parse, check, read back"]
    PIPE["pipeline/<br>collect, clean, detect"]
    SQL["analysis/queries.sql"]
    DB[(SQLite)]
  end
  LIVE --> SRV
  CMD --> SRV
  DASH --> SRV
  SRV --> AI --> GEM["Gemini API"]
  SRV --> FEED["adsb.lol, adsb.fi, OpenSky"]
  PIPE --> FEED
  PIPE --> DB
  AI --> DB
  SRV --> SQL --> DB
```

| Part | Does |
| --- | --- |
| `web/js/conflict.js` | Conflict prediction and resolution, in the browser, twice a second |
| `server.py` | Serves the pages, passes feed requests on, and offers the analytics and command APIs |
| `public.py` | The extra rules of the [public site](#public-site). Not used otherwise |
| `ai/` | Turns text into checked commands. The only code that sees the API key |
| `pipeline/` | Records, cleans and stores traffic; runs the analysis |
| `analysis/queries.sql` | Every analysis query, named and commented |
| `web/js/config.js`, `pipeline/config.py`, `ai/config.py` | Every setting |

The requirements are in [SRS.md](SRS.md). [docs/traceability.md](docs/traceability.md) shows where each one is implemented and what tests it.

## Conflict algorithm

Two aircraft are in conflict when they are closer than **both** minima at the same moment: 5 NM and 1,000 ft in simulation, 3 NM and 1,000 ft for live traffic. Both can be changed.

**1. Coordinates.** Positions become nautical miles east (x) and north (y) of the airport:

```text
x = (λ − λ₀) · 60 · cos φ₀        λ, φ    longitude and latitude in degrees
y = (φ − φ₀) · 60                 λ₀, φ₀  the airport
```

**2. Prediction.** Each aircraft is flown forward in 5 s steps over the look-ahead T (5 minutes in simulation), with the same flight model that moves it: turns of 3°/s, climbs of 2,000 ft/min, descents of 1,800 ft/min, speed changes of 1 kt/s. So a climb or turn that has been cleared but not finished is already part of the prediction.

**3. Stage A, a quick filter.** Most pairs cannot meet. A pair is skipped if it is too far apart to meet in time:

```text
|d| > (gsA + gsB) / 3600 · T + sepH
```

or if the boxes around the two predicted paths are always far enough apart in level or position, or, when both fly straight at constant speed, if their closest point of approach is far enough away:

```text
t_CPA = clamp( −(d · v) / |v|², 0, T )        d  relative position (NM)
d_CPA = | d + v · t_CPA |                     v  relative velocity (NM/s)
skip when d_CPA ≥ sepH
```

**4. Stage B, the exact check.** The remaining pairs are compared step by step. The first step with horizontal distance < sepH **and** vertical distance < sepV is the time to conflict.

**5. Resolution.** For each conflict, manoeuvres are tried from the cheapest up:

| Manoeuvre | Cost |
| --- | --- |
| Climb or descend 1,000 ft | 1.0 |
| Turn 20° | 1.7 |
| Climb or descend 2,000 ft | 2.0 |
| Turn 30°, 45°, 60° | 2.1, 2.7, 3.3 |
| Move both aircraft, if nothing above works | 3 to 5 |

Each candidate is predicted again, and accepted only if the new path stays clear of **every** aircraft. This check is continuous: within a step the horizontal offset is d + m·u for u from 0 to 1, so the time inside the minimum comes from solving |d + m·u|² = h². A solution therefore cannot fail between two steps. If separation is already lost, a solution must restore it within 60 s.

In the test, 200 random traffic scenarios produced 400 suggestions. Each was flown for 5 minutes, and none lost separation. The engine handles 150 aircraft in a few milliseconds.

## Data pipeline

Every 15 s, for each airport: **fetch → clean → store → detect → group.**

1. **Fetch** from adsb.lol. An error is logged and counted, and the next cycle tries again.
2. **Clean** with five rules, applied in this order. Each drop is counted, so the dashboard can show data quality:
   1. no position
   2. position older than 30 s
   3. impossible altitude, speed or track, or no address
   4. duplicate address (the freshest is kept)
   5. more than 60 NM away
3. **Store** the snapshot and its positions in SQLite, in one transaction. WAL mode lets the dashboard read while the collector writes.
4. **Detect** conflicts with 3 NM, 1,000 ft and a 120 s look-ahead.
5. **Group** consecutive conflicts of a pair into one encounter with its closest point, so that one event is not counted once per snapshot.

Free ADS-B coverage over India is sparse, so `seed_demo` writes synthetic history: arrivals, departures and overflights on fixed routes with a daily rhythm, sent through the same cleaning and detection. It is always labelled "synthetic demo data".

## AI commands

![Result card of a loosely worded command: the readback, what was heard, the normalised text, the source with its latency, and the parsed JSON](docs/command.png)

The model only proposes what the controller meant. Code decides whether it may happen:

```text
text → normalise → rules, or Gemini → guardrails → readback → conflict check → execute
```

- **Rules first.** A rule-based parser answers what it fully understands, in under a millisecond. Only the rest goes to Gemini: 43% of the evaluation cases. `PARSER_MODE = "gemini-first"` in `ai/config.py` sends everything.
- **Normalising.** "Six five one six" becomes 6516, "tree" becomes 3, "flight level three six zero" becomes FL 360.
- **Structured output.** Gemini must answer in JSON that fits a schema, at temperature 0. If the API refuses the current way of asking, the client falls back to the older fields, then to a JSON-only prompt, and remembers what worked.
- **Guardrails.** Every parse, from rules or Gemini, passes the same checks: one aircraft that is on the radar, legal values, no contradictions. It is all or nothing: if one part is wrong, nothing runs. The outcome is ok, clarify (ask) or rejected.
- **To or by.** "Descend to 2000 feet" is a level and "descend by 2000 feet" is a change. Without either word it is a level, but if that is more than 10,000 ft away, the radar asks. Code decides this from the words, not the model.
- **The callsign must be spoken.** If the flight number was not said, the radar asks. The same goes for a heading that differs from the number said. The first rule exists because "Lyman maintain flight level 340" (a misheard "climb and maintain") was once sent to KLM872.
- **Safety check.** Before a command runs, the conflict engine tries it on a copy of the traffic. If it would create a new conflict, you see with whom and when, and choose "Execute anyway" or "Cancel".
- **Questions.** If something is missing, the radar asks, and keeps the instruction for 30 s. Answer with just the missing part ("three four zero"), or give a new command, which replaces the old one.
- **Corrections.** "Flight level three four, correction, three six zero" means FL360.
- **Readback.** It is built by code from the checked command, never from the model's words.
- **Fallback.** With no key, a rate limit, a timeout or an error, the rules answer and the card says so. All attempts for a command share 8 seconds.

Every command is stored in the `command_log` table with its source, model, prompt version and latency.

## Threat model

- **Who can give input:** only the person at this computer. The server listens on 127.0.0.1, and refuses commands sent by other websites. Callsigns and types may contain only letters and digits, and no other text from the traffic reaches the prompt.
- **What the model can do:** return JSON. It has no tools, no memory, and no access to the key or to files. Its words are never shown or spoken.
- **What bounds a command:** the guardrails. They do not depend on recognising hostile text.
- **So** a prompt injection cannot do more than the controller could do by typing the command. What remains is misreading: a command that differs from the words.

An **unsafe execution** is therefore a command that ran and was not what the controller instructed. The target is zero.

The API key is read on the server only. It is sent to Google in a request header and never reaches the browser, the logs or the database.

On the [public site](#public-site) anyone can send anything. They still cannot make the model do more than this, and each visitor's simulation runs in their own browser. What they can do is use up shared things, such as the day's Gemini requests. [SRS 12.2](SRS.md) lists the attempts, the limits and what remains.

## Public site

`PUBLIC=1` turns the same program into a public website. It is made for Render's free plan, which sleeps after 15 idle minutes, takes about a minute to wake, and forgets every file change when it does. In this mode the server:

- listens on all addresses, on the port in `PORT`;
- makes a new synthetic week for Delhi at each start, and never records;
- allows each visitor 10 commands per minute, 100 per day, and 20 live requests per minute;
- sends Gemini at most `GEMINI_DAILY_BUDGET` requests per day, after which the rules answer;
- offers live traffic for the nine airports only, with one shared answer for all visitors;
- sends security headers, closes silent connections and limits how many are open.

| Setting | Meaning |
| --- | --- |
| `PUBLIC` | `1` switches this mode on |
| `GEMINI_API_KEY` | Enter it in Render's dashboard as a secret, never in a file |
| `GEMINI_DAILY_BUDGET` | Default 400, below Google's free 500 |
| `AI_ENABLED` | `0` stops all requests to Gemini |

**To deploy:** push the project to GitHub. In Render choose New, then Blueprint, pick the repository and enter the key when asked. [render.yaml](render.yaml) holds the rest.

**To try it on your computer,** use another database file, because this mode empties its database at each start. It refuses to start if the file holds your own recordings or commands.

```text
PUBLIC=1 PORT=8000 ATC_DB=data/public.db python server.py                           # macOS, Linux
$env:PUBLIC=1; $env:PORT=8000; $env:ATC_DB="data/public.db"; python server.py       # PowerShell
```

The counts are kept in memory, so they start again with the server. Limits per visitor go by the address in `CF-Connecting-IP`, which Render's edge sets. On another host, set `CLIENT_IP_HEADER` in `pipeline/config.py` to the header it provides.

## Privacy

This is about the public site. On your own computer, see "What leaves your computer" under [Run it](#run-it).

- **What you type or say as a command** is kept in a log on the server, with the time, the result and a random id that your browser made. The log does not contain your name or IP address. It is deleted whenever the server restarts, which on a free plan is usually several times a day.
- **Google Gemini** receives the text of commands that the built-in rules cannot read, together with the simulated traffic. On its free tier, Google may use this text to improve its products, and people may read it. **Do not put personal information in a command.**
- **Your IP address** is held in memory to limit requests, and never written to the log. The host, Render, handles every request and may keep its own records.
- **The random id** is in your browser's storage for this site, with your radar settings. Clear the site's data to remove it.
- **Voice:** with Speak, your browser sends the sound to its own speech service (Google's, in Chrome). This site receives only the words.
- **Fonts** come from Google Fonts, which therefore sees your IP address.

There are no accounts, no advertising and no tracking.

## Evaluation

107 labelled commands, 12 of them from real microphone transcripts, and 15 held-out phrasings that are neither in the prompt nor in the dataset. Copied from [ai/evals/report.md](ai/evals/report.md), 1 January 2027, with `gemini-3.1-flash-lite` and prompt version 5:

| Setup | Exact match | Acceptable | Unsafe executions | p50 | p95 | Sent to Gemini |
| --- | --- | --- | --- | --- | --- | --- |
| Rules only | 80.4% | 82.2% | 0 | 0.3 ms | 0.7 ms | 0% |
| Gemini-first | 99.1% | 100.0% | 0 | 1.0 s | 1.4 s | 100% |
| **Rules-first** (default) | 99.1% | 100.0% | 0 | 0.2 ms | 1.3 s | 43.0% |

*Exact match* means the result equals the label. *Acceptable* also counts other outcomes that are right, such as asking about a garbled transcript.

| Subset | Rules only | With Gemini |
| --- | --- | --- |
| Real voice, 12 cases: exact match | 9 | 11 |
| Real voice, 12 cases: acceptable | 11 | 12 |
| Natural or loose phrasing, 10 cases | 0 | 10 |
| Held-out, 15 cases | 5 | 14 |

**These figures are not for the default model.** `gemini-3.5-flash-lite` reached its free daily limit before it could run on prompt version 5. Its last complete run used prompt version 3 and 82 cases:

| Setup, `gemini-3.5-flash-lite` | Exact match | Unsafe executions | p50 | p95 | Sent to Gemini |
| --- | --- | --- | --- | --- | --- |
| Gemini-first | 98.8% | 0 | 1.9 s | 3.9 s | 100% |
| Rules-first | 100.0% | 0 | 0.3 ms | 3.4 s | 41.5% |

Over three runs its p95 was 3.9 to 6.0 s Gemini-first and 2.8 to 4.3 s rules-first, above the original 3 s target. Even a minimal request had a p95 of 4.1 s, so the delay lies in the free service. 3.5 is the default because Google lists May 2027 as the earliest shutdown of 3.1.

Three commands did run unsafely during development: one went to the wrong aircraft, and two followed injected text. The guardrails were changed, and none of them runs now.

To repeat it: `python -m ai.evals.run --parser both`. Answers are cached in `data/eval_cache.json`. `--no-cache` asks again, which takes about 10 minutes and 122 requests per model; the free tier allowed 500 a day per model in January 2027.

## Tests

```text
node tests/conflict.test.js
node tests/command.test.js
node tests/live.test.js
python -m unittest tests.test_pipeline tests.test_phraseology tests.test_schema tests.test_gemini tests.test_api tests.test_public
```

They need no network and no key: the feeds and Gemini are replaced by local fakes. What the screen shows has no automated tests; [docs/traceability.md](docs/traceability.md) lists what was checked in a browser instead.

## Limitations

- **Not for real use.** No wind, weather, terrain, aircraft performance, procedures or wake turbulence. Every aircraft turns and climbs at the same rate.
- **Live predictions assume straight flight**, because ADS-B does not carry the clearance. An aircraft about to level off or turn can raise a false alarm.
- **Solutions are sought pair by pair.** Each is safe for all traffic, but a busy sector is not optimised as a whole, and sometimes no solution is found.
- **Coverage is uneven.** Free feeds show almost nothing over India, so Delhi's analytics are synthetic.
- **The voice evidence is thin:** 12 real cases from one speaker in one session.
- **The default model has not been evaluated on the current prompt** (see above).
- **Gemini can take several seconds** on the free tier.
- **Checked on Windows and Linux**, not on macOS.
- **The public site shares small free limits.** A few visitors can use up the day's Gemini requests for everyone. Live feeds count requests per address, and the host's address is shared with other sites. adsb.lol refused it every time we looked in January 2027, and adsb.fi part of the time; then the recording plays. Simulation, rules and dashboard keep working.

## Future work

- Evaluate the default model on the current prompt.
- Collect voice commands from more speakers and accents.
- Automated browser tests for the radar and dashboard.
- Wind and aircraft-type performance in the flight model.
- Resolutions that plan for several conflicts together, and arrival sequencing.
- Speech recognition on the device, so that no sound leaves the computer.

## Viva questions

1. **What is a conflict here?**
   Two aircraft closer than the horizontal **and** the vertical minimum at the same time, now or within the look-ahead. Breaking only one of them is normal.

2. **Why predict in steps instead of using only the closest point of approach?**
   The CPA formula assumes straight flight at constant speed. Aircraft that turn, climb or change speed need their path flown forward. CPA is still used to skip straight-flying pairs quickly.

3. **Why two stages, and what is the cost?**
   Detection compares every pair, so 150 aircraft make 11,175 pairs, which is O(n²). Stage A rejects most of them with a few sums, and only the rest are compared step by step. A test checks that stage A never hides a real conflict.

4. **How do you know a suggested solution is safe?**
   The manoeuvre is predicted again and compared with every aircraft, continuously and not only at the 5 s steps. In the test, 400 suggestions were flown for 5 minutes without a loss of separation.

5. **Why does a climb cost less than a turn?**
   It is quick, needs little airspace and does not lengthen the route. It is also standard practice en route.

6. **Why a flat grid instead of spherical geometry?**
   Within 150 NM of the airport the error is far below the 3 to 5 NM minima, and the sums are simple and fast.

7. **Why no frameworks or packages?**
   It must run on any lab computer with Python and a browser. It also means that every line can be read and explained.

8. **Why SQLite, and what does WAL mode do?**
   One user and one file need no database server. With write-ahead logging, readers do not block the writer, so the dashboard works while traffic is being recorded.

9. **What is an encounter, and why not count conflicts?**
   A pair in conflict for a minute appears in several snapshots. Counting each one would exaggerate, so they are grouped into one encounter with its closest point.

10. **Why use an LLM at all, if rules come first?**
    Rules match none of the 10 loosely phrased commands, and Gemini matches all of them. But rules are instant, free and predictable, so they answer whatever they fully understand.

11. **How do you stop a wrong answer from the model?**
    It is only a proposal. Code checks the aircraft, the values, the words that were said and the traffic. Anything doubtful leads to a question, and a command that creates a conflict needs confirmation.

12. **What about prompt injection?**
    The model has no tools, and its output passes the same guardrails as a typed command. So injected text cannot do more than the controller already can. The remaining risk is misreading, and the evaluation counts it as unsafe executions.

13. **Why is the readback written by code?**
    It must say exactly what will be executed. Model text could sound right and differ from the command.

14. **Why report both strict and acceptable rates?**
    Some transcripts have more than one right outcome: asking about "Lyman maintain" is as right as guessing "climb and maintain". Exact match stays strict, and the acceptable rate shows how many of the misses matter.

15. **What happens if Gemini or the feed fails?**
    Commands fall back to the rules within 8 seconds, and the card says why. Live mode tries a second feed, then plays a recording under a clear banner, and keeps asking until live traffic is back.

## Project files

- [SRS.md](SRS.md): the specification, with all later decisions. `SRS.docx` is the original version, without them.
- [docs/traceability.md](docs/traceability.md): each requirement, its code and its test.
- [ai/evals/report.md](ai/evals/report.md): the full evaluation.
- [CLAUDE.md](CLAUDE.md): the rules for the Claude Code sessions that built this.

## Licence

The code is under the [MIT licence](LICENSE). The traffic data is not:

- **The recording** `web/data/recorded-egll.json.gz` contains information from [adsb.lol](https://adsb.lol), made available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The file stays under that licence: pass it on with this credit and the same licence. `python -m pipeline.record_sample` makes a new one.
- **Live traffic** comes from [adsb.lol](https://adsb.lol) (ODbL), [adsb.fi](https://adsb.fi) and [OpenSky](https://opensky-network.org), each with its own terms. adsb.fi allows personal, non-commercial use only, at most one request per second, and asks for a credit, which the radar shows. Remove it from `LiveSources` in `pipeline/feeds.py` before any commercial use.
