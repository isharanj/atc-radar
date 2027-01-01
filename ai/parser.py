"""ai/parser.py: from the controller's words to a checked command, and its log entry.

  read_request()   check the body of POST /api/command (FR-AI-03, NFR-SEC-04)
  parse_command()  normalise -> Gemini or rules, in the order of PARSER_MODE -> guardrails
  handle()         parse_command() plus a command_log row (FR-AI-17, NFR-OBS-01)

Whatever goes wrong with Gemini, the rules answer instead (FR-AI-07). Both answers
pass the same guardrails, and those write every word the controller sees.
"""

import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime

from ai import config, rules, schema
from ai.gemini import Gemini, GeminiError, extract_json
from ai.phraseology import find_callsigns, normalise
from pipeline import db
from pipeline.config import AIRPORTS

log = logging.getLogger(__name__)
gemini = Gemini()  # one for the whole server: it remembers the output mode and rate limits

LIVE_REFUSAL = "Live aircraft can’t be instructed. Switch to Simulation."  # FR-AI-18

# The parts of a result that the browser receives (SRS 10.2), besides id.
ANSWER_FIELDS = (
    "status", "callsign", "commands", "readback", "issues", "clarification", "assumed_selected", "source",
    "fallback_reason", "model", "prompt_version", "latency_ms", "normalized",
)
ID_MAX = 2**63 - 1  # the largest SQLite id


# --- Request (FR-AI-03) ------------------------------------------------------------------

# An aircraft in the context is named as in SRS 11.1: cs, alt, tAlt, hdg, tHdg, gs, type.
AIRCRAFT_NUMBERS = ("alt", "tAlt", "hdg", "tHdg", "gs")


def need(condition):
    if not condition:
        raise ValueError("bad request")


def is_code(value):
    """A callsign or type. Nothing else is let into the prompt (NFR-SEC-03)."""
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9]{1,10}", value) is not None


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e6  # also false for NaN


def read_request(body):
    """Returns (text, context) from {text, context}. Raises ValueError if anything is wrong."""
    need(isinstance(body, dict) and isinstance(body.get("text"), str) and isinstance(body.get("context"), dict))
    text, context = body["text"], body["context"]
    need(text.strip() and len(text) <= config.TEXT_MAX_CHARS)
    text.encode("utf-8")  # raises ValueError for half a character pair, which SQLite cannot store
    need(context.get("mode") in ("sim", "live"))
    if context["mode"] == "live":
        return text, {"mode": "live"}  # refused before anything else is read (FR-AI-18)

    need(isinstance(context.get("airport"), str) and context["airport"] in AIRPORTS)
    need(context.get("selected") is None or is_code(context["selected"]))
    need(isinstance(context.get("aircraft"), list))
    for a in context["aircraft"]:
        need(isinstance(a, dict) and is_code(a.get("cs")) and is_number(a.get("alt")))
        need(all(a.get(name) is None or is_number(a[name]) for name in AIRCRAFT_NUMBERS))
        need(not a.get("type") or is_code(a["type"]))
    return text, context


# --- Parsing --------------------------------------------------------------------------------


def build_prompt(normalised, aircraft):
    """The user message. The transcript sits between tags as data (NFR-SEC-03).

    It cannot close its tag early: normalise() leaves only letters, digits, commas and points.
    """
    lines = []
    for a in aircraft:
        numbers = ("-" if a.get(name) is None else str(round(a[name])) for name in AIRCRAFT_NUMBERS)
        lines.append(" | ".join([a["cs"], *numbers, a.get("type") or "-"]))
    return "\n".join(["<aircraft>", *lines, "</aircraft>", "<transcript>", normalised, "</transcript>"])


def keep_callsign(parse, normalised, aircraft):
    """Put back a callsign that code can read in the text if the model lost or changed it.

    Without this, "speedbird 99 climb" with a null callsign would go to the selected
    aircraft, though FR-AI-09 allows that only when no callsign was said.
    """
    heard = {code for code, _, _ in find_callsigns(normalised)}
    if len(heard) == 1:
        code = heard.pop()
        if not (parse["callsign"] or "").strip() or schema.find_aircraft(code, aircraft):
            return {**parse, "callsign": code}
    return parse


def read_with_rules(normalised, aircraft, selected):
    """The checked result of the rule-based parser (FR-AI-08), with its parse as raw_output."""
    parse = rules.parse(normalised)
    return {**schema.validate(parse, normalised, aircraft, selected), "raw_output": json.dumps(parse)}


def ms_since(start):
    return round((time.perf_counter() - start) * 1000)


def parse_command(text, context):
    """Parse and check one instruction. Returns everything command_log stores except ts."""
    start = time.perf_counter()
    normalised = normalise(text)
    aircraft, selected = context["aircraft"], context.get("selected")
    by_rules = None
    if config.PARSER_MODE == "rules-first":
        by_rules = read_with_rules(normalised, aircraft, selected)
        if by_rules["status"] == "ok":
            by_rules |= {"source": "rules", "model": None, "prompt_version": None, "output_mode": None, "fallback_reason": None}
            return {"text": text, "normalized": normalised, **by_rules, "latency_ms": ms_since(start)}
    used = {"source": "gemini", "model": config.model(), "prompt_version": config.PROMPT_VERSION, "output_mode": None, "fallback_reason": None}
    try:
        raw, used["output_mode"] = gemini.ask(build_prompt(normalised, aircraft))
        parse = extract_json(raw)
        schema.read_parse(parse)  # only output that fits the schema goes on (NFR-SEC-03)
        checked = schema.validate(keep_callsign(parse, normalised, aircraft), normalised, aircraft, selected)
    except (GeminiError, ValueError) as err:
        reason = err.reason if isinstance(err, GeminiError) else "error"
        if reason in ("no_key", "daily_limit"):  # Gemini had no part in this
            used["model"] = used["prompt_version"] = None
        else:
            log.warning("Gemini: %s, using the rules", err if isinstance(err, GeminiError) else "answer does not fit the schema")
        used |= {"source": "rules", "fallback_reason": reason, "output_mode": None}
        checked = by_rules or read_with_rules(normalised, aircraft, selected)
        raw = checked["raw_output"]
    return {"text": text, "normalized": normalised, **used, **checked, "raw_output": raw, "latency_ms": ms_since(start)}


# --- API (SRS 10.2) ------------------------------------------------------------------------------


def refuse_live():
    """FR-LIV-09, FR-AI-18: refused before parsing, and not logged."""
    return {
        **dict.fromkeys(("id", *ANSWER_FIELDS)),
        "status": "rejected", "commands": [], "issues": [LIVE_REFUSAL], "assumed_selected": False, "latency_ms": 0,
    }


def handle(text, context, session=None):
    """The answer to POST /api/command. session is logged in public mode only (FR-PUB-07)."""
    if context["mode"] == "live":
        return refuse_live()
    result = parse_command(text, context)
    row = {**result, "ts": time.time(), "issues": json.dumps(result["issues"]), "session": session}
    try:
        with closing(db.connect()) as conn, conn:
            command_id = db.save_command(conn, row)
    except sqlite3.Error as err:  # the controller still gets the answer
        log.error("command not logged: %s", err)
        command_id = None
    return {"id": command_id, **{name: result[name] for name in ANSWER_FIELDS}}


def record_outcome(body, session=None):
    """POST /api/command/outcome: {id, executed, safety_warning}. Raises ValueError if it does not fit a command."""
    need(isinstance(body, dict))
    command_id, flags = body.get("id"), (body.get("executed"), body.get("safety_warning"))
    need(type(command_id) is int and 1 <= command_id <= ID_MAX and all(isinstance(f, bool) for f in flags))
    with closing(db.connect()) as conn, conn:
        need(db.save_outcome(conn, command_id, *flags, session))


def status():
    """GET /api/ai/status (FR-AI-17). Today starts at midnight on this computer."""
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with closing(db.connect()) as conn:
        answer = {**gemini.status(), "commands_today": db.count_commands(conn, midnight)}
    if config.daily_budget() is not None:  # public mode only
        answer["daily_limit_reached"] = gemini.budget_used_up()
    return answer
