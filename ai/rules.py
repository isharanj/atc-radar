"""ai/rules.py: the rule-based command parser (FR-AI-08).

Used when Gemini is not available, and as the baseline in the evaluation. It
returns the JSON shape of SRS 11.3, so nothing after it depends on which parser
answered. It checks no values: that is the job of ai/schema.py.

It works through the text from left to right. At each point it takes the first
pattern that fits, or skips a word that adds nothing ("and", "then"). If anything
else is left over ("do not", "after", an unknown airline) it asks, because running
half of an instruction can be worse than running none.
"""

import re

from ai.phraseology import find_callsigns, normalise, without_callsigns

# {n} is a number that is not part of a word or a decimal.
_N = r"(?P<n>\d+)(?![\w.])"
_TO = r"(?: to| at)?"
_DEGREES = r"(?: degrees)?"

# (command type, pattern). Order matters: "maintain 250 knots" is a speed, and a
# pattern without its number comes last, so that the value is reported as missing.
PATTERNS = [(kind, re.compile(pattern.replace("{n}", _N).replace("{to}", _TO).replace("{deg}", _DEGREES))) for kind, pattern in [
    ("speed", r"(?:(?:reduce|increase|maintain) )?speed{to} {n}(?: knots)?"),
    ("speed", r"(?:reduce|increase){to} {n}(?: knots)?(?! feet)"),
    ("speed", r"maintain {n} knots"),
    ("turn_by", r"(?:turn )?(?P<turn>left|right)(?: by)? {n} degrees"),
    ("turn_by", r"turn(?: by)? {n} degrees(?: to the)?(?: (?P<turn>left|right))?"),
    ("heading", r"(?:turn )?(?P<turn>left|right)(?: to| onto)? heading{to} {n}{deg}"),
    ("heading", r"(?:(?:fly|turn)(?: to| onto)? )?heading{to} {n}{deg}"),
    ("altitude", r"(?P<verb>climb|descend|maintain)(?: and maintain)?(?: to| at| (?P<by>by))?(?: altitude| level)? (?P<fl>fl )?{n}(?! knots| degrees)(?: feet)?"),
    # Value missing
    ("altitude", r"(?P<verb>climb|descend|maintain)\b"),
    ("heading", r"turn (?P<turn>left|right)\b(?: heading\b)?"),
    ("heading", r"(?:fly )?heading\b"),
    ("speed", r"(?:(?:reduce|increase) )?speed\b|(?:reduce|increase)\b"),
]]
VALUE_FIELD = {"altitude": "altitude_ft", "heading": "heading_deg", "turn_by": "degrees", "speed": "speed_kt"}
SKIP = re.compile(r"(?:,|(?:and|then|please|now)\b) *")


def parse(normalised):
    """Parse the output of normalise(). Returns {callsign, commands, clarification}."""
    callsigns = list(dict.fromkeys(code for code, _, _ in find_callsigns(normalised)))
    text = without_callsigns(normalised).strip()
    commands = []
    unknown = []
    while text:
        if m := SKIP.match(text):
            text = text[m.end():]
            continue
        kind, m = next(((kind, m) for kind, pattern in PATTERNS if (m := pattern.match(text))), (None, None))
        if m:
            commands.append(to_command(kind, m.groupdict()))
        else:
            m = re.match(r"\S+?(?=,|\s|$)", text)
            unknown.append(m[0])
        text = text[m.end():].strip()
    return {
        "callsign": callsigns[0] if callsigns else None,
        "commands": commands,
        "clarification": f"I did not understand: {' '.join(unknown)}" if unknown else None,
    }


def to_command(kind, found):
    """A command in the shape of SRS 11.3, without the parts that were not said."""
    command = {"type": kind}
    for field in ("verb", "turn"):
        if found.get(field):
            command[field] = found[field]
    if found.get("n"):
        # A level said without "FL" or "feet" is passed on as it is; the guardrails decide (FR-AI-09).
        command[VALUE_FIELD[kind]] = int(found["n"]) * (100 if found.get("fl") else 1)
    if found.get("by"):
        command["reference"] = "change"
    return command


def parse_text(text):
    """normalise() and parse() in one step."""
    return parse(normalise(text))
