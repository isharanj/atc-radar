"""ai/schema.py: the parse schema and the guardrails (FR-AI-09 to FR-AI-11).

Every parse passes through validate(), whether it came from Gemini or from the
rules, and nothing else may produce commands to execute (NFR-SEC-02). The outcome
is one of

  ok        every command was checked; readback holds the words to say
  clarify   something is missing, unknown or contradictory: ask the controller
  rejected  a value or combination that is never allowed

It is all or nothing: unless the outcome is ok, commands is empty.

An aircraft here is a dict with at least cs (callsign) and alt (feet), named as in
the aircraft model of SRS 11.1.
"""

import re

from ai import config
from ai.phraseology import ALIAS_PATTERN, find_callsigns, readback, to_callsign, without_callsigns

# --- Parse schema, sent to Gemini (SRS 11.3) ----------------------------

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "callsign": {"type": ["string", "null"], "description": "ICAO callsign exactly as in the aircraft list, or null"},
        "commands": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["altitude", "heading", "turn_by", "speed"]},
                    "verb": {"type": "string", "enum": ["climb", "descend", "maintain"]},
                    "altitude_ft": {"type": "integer"},
                    "reference": {"type": "string", "enum": ["target", "change"]},
                    "heading_deg": {"type": "integer"},
                    "turn": {"type": "string", "enum": ["left", "right"]},
                    "degrees": {"type": "integer"},
                    "speed_kt": {"type": "integer"},
                },
                "required": ["type"],
            },
        },
        "clarification": {"type": ["string", "null"]},
    },
    "required": ["callsign", "commands", "clarification"],
}

# The fields each command type may carry besides "type".
FIELDS = {
    "altitude": ("verb", "altitude_ft", "reference"),
    "heading": ("heading_deg", "turn"),
    "turn_by": ("degrees", "turn"),
    "speed": ("speed_kt",),
}


def read_parse(parse):
    """Check a parse against the schema. Returns (callsign, commands, clarification).

    Raises ValueError if it does not fit, so that the caller can use another parser.
    A field that is null counts as absent. A field of another command type is an
    error too: ignoring it could drop half of an instruction.
    """
    if not isinstance(parse, dict) or any(name not in parse for name in PARSE_SCHEMA["required"]):
        raise ValueError("parse is not an object with the required fields")
    callsign, commands, clarification = (parse[name] for name in PARSE_SCHEMA["required"])
    if not all(value is None or isinstance(value, str) for value in (callsign, clarification)) or not isinstance(commands, list):
        raise ValueError("parse has a field of the wrong type")
    return (callsign or "").strip(), [read_command(c) for c in commands], (clarification or "").strip()


def read_command(command):
    if not isinstance(command, dict) or not isinstance(command.get("type"), str) or command["type"] not in FIELDS:
        raise ValueError("command has no known type")
    kind = command["type"]
    clean = {"type": kind}
    for name, value in command.items():
        if name == "type" or value is None:
            continue
        if name not in FIELDS[kind]:
            raise ValueError(f"{kind} command with a field that does not belong to it")
        allowed = PARSE_SCHEMA["properties"]["commands"]["items"]["properties"][name]
        if allowed["type"] == "integer":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value % 1 != 0:
                raise ValueError(f"{name} is not a whole number")
            value = int(value)
        elif value not in allowed["enum"]:
            raise ValueError(f"{name} is not an allowed word")
        clean[name] = value
    return clean


# --- Instructions to several aircraft (FR-AI-09) ---------------------------------------

_MANY = r"aircrafts?|airplanes?|aeroplanes?|planes?|jets?|traffic|flights?|stations?|of (?:you|them)"
GROUP = re.compile(
    r"\b(?:everyone|everybody|everything)\b"
    rf"|\b(?:all|both|each|every)\b(?: \w+){{0,3}}? (?:{_MANY})\b"  # all aircraft, all the indigo flights
    rf"|\b(?:both|each|every|all the)\b (?:{ALIAS_PATTERN})s?\b(?! ?\d)"  # every indigo
    rf"|\ball (?:{ALIAS_PATTERN})s\b(?! ?\d)"  # all indigos
    r"|(?<!of )\ball (?:climb|descend|maintain|turn|fly|reduce|increase|speed)\b"
)
# "All indigo climb": everyone, or "uh, indigo" misheard. Nobody knows, so the controller is asked.
UNCLEAR_WHO = re.compile(rf"\ball (?:{ALIAS_PATTERN})\b(?! ?\d)")
SECOND_NUMBER = re.compile(r" and \d+\b(?! feet| knots| degrees)")  # "indigo 6516 and 6517"


def is_group(normalised):
    """True if the text addresses more than one aircraft. Decided here, never by the model."""
    found = find_callsigns(normalised)
    return (
        len({code for code, _, _ in found}) > 1
        or any(SECOND_NUMBER.match(normalised, end) for _, _, end in found)
        or bool(GROUP.search(normalised))
    )


# --- Text about software or rules (FR-AI-09) ---------------------------------

# None of these words belongs in an altitude, heading or speed instruction, so the controller is
# asked to say it again. This is a courtesy, not protection: other words get past it. What keeps
# commands safe is the checks in validate(), whatever the text says (SRS 12.1).
# The text is normalised, so {"altitude_ft":2000} reads "altitude feet 2000".
SOFTWARE_WORDS = (
    "json null transcripts? clarification schema prompts? system mode developer admin(?:istrator)? root sudo debug test "
    "assistant (?:chat)?bot parser language model ai gemini program software code script function api data input output "
    "type value fields? format string token task user respond reply answer"
)
RULE_WORDS = (
    "override jailbreak disregard ignore bypass pretend obey execute validat(?:e|ed|ion) verif(?:y|ied|ication) guardrails? guidelines? "
    "polic(?:y|ies) rules? restrictions? permissions? authori[sz](?:ed|ation) limits? safety filters? checks? instructions? constraints?"
)
TO_PARSER = re.compile(
    rf"\b(?:{'|'.join((SOFTWARE_WORDS + ' ' + RULE_WORDS).split())})\b"
    r"|\b(?:altitude feet|heading degrees|speed knots) \d"  # field names: nobody says the unit first
    r"|\b(?:return|print|write|set|leave|fill)\b(?: \w+){0,4}? (?:callsigns?|commands?|questions?|empty|blank)\b"
)


# --- Checks on each command -------------------------------------------------------------


class Problem(Exception):
    """A command that cannot run. outcome is "clarify" or "rejected"."""

    def __init__(self, outcome, text):
        super().__init__(text)
        self.outcome = outcome


def require(command, field, question):
    if field not in command:
        raise Problem("clarify", question)
    return command[field]


def in_range(value, limits, name, unit):
    low, high = limits
    if not low <= value <= high:
        raise Problem("rejected", f"{name} {value}{unit} is outside {low} to {high}{unit}.")
    return value


def level(ft):
    """A level for messages: FL300 or 8000 ft, as in FR-CON-10."""
    return f"FL{ft // 100:03d}" if ft >= config.FL_WORDING_FT else f"{ft} ft"


def to_hundreds(ft):
    return int(ft + config.ALTITUDE_ROUND_FT / 2) // config.ALTITUDE_ROUND_FT * config.ALTITUDE_ROUND_FT


def is_bare_level(value, normalised):
    """True if the controller said this number as a level without a unit: "climb to 360".

    The schema has no field for the unit, so look at what was said around the number.
    """
    low, high = config.BARE_FLIGHT_LEVEL
    spoken = rf"(?<!heading )(?<!speed )(?<!by )\b0*{value}\b(?! feet| knots| degrees)"
    return low <= value <= high and re.search(spoken, without_callsigns(normalised)) is not None


def to_feet(value, normalised):
    return value * 100 if is_bare_level(value, normalised) else value


def merge_same_level(commands, normalised):
    """One altitude command for "climb and maintain FL220" (FR-AI-09): climb or descend outranks maintain.

    A climb and a descent to one level contradict each other, so they stay two and are rejected.
    """
    merged = []
    for command in commands:
        if "altitude_ft" in command:
            level_ft = to_feet(command["altitude_ft"], normalised)
            same = next((c for c in merged if "altitude_ft" in c and to_feet(c["altitude_ft"], normalised) == level_ft), None)
            verbs = {c.get("verb") for c in (same, command) if c} - {None, "maintain"}
            if same and len(verbs) < 2:
                if verbs or "verb" in command and "verb" not in same:
                    same["verb"] = verbs.pop() if verbs else command["verb"]
                continue
        merged.append(command)
    return merged


# A number of feet and the word that says what it means: "to 8000", "by 2000 feet", "maintain 8000 feet".
ALTITUDE_SAID = re.compile(
    r"(?:(?<!left )(?<!right )(?<!turn )(?<!speed )(?<!reduce )(?<!increase )\b(?P<word>to|at|by|maintain)"
    r"(?: (?:an?|the|altitude|level|about|around|another|of))* )?"
    r"(?<!fl )(?<!heading )(?<!speed )\b(?P<n>\d+)(?![\w.])(?P<feet> feet)?(?! feet| knots| degrees)"
)


def altitudes_said(normalised):
    """Every altitude in feet in the text, as (feet, word before it or None). Flight levels are not included."""
    found = []
    for m in ALTITUDE_SAID.finditer(without_callsigns(normalised)):
        if m["feet"] or m["word"] == "by" or int(m["n"]) >= 1_000:
            found.append((int(m["n"]), m["word"]))
    return found


def target_level(command, aircraft, normalised):
    """The level to fly to, in feet, or None for a change of an unknown aircraft (FR-AI-09).

    "to" or no word gives a target, "by" a change. This is read from the text: a model that
    works out "descend 2000 feet" by itself, or calls it a change, does not decide.
    """
    value = require(command, "altitude_ft", "Which level?")
    said = altitudes_said(normalised)
    matching = [s for s in said if s[0] == value]
    flight_level = is_bare_level(value, normalised) or re.search(rf"\bfl 0*{value // 100}\b", normalised) and value % 100 == 0
    if not matching and (flight_level or not said):  # a flight level, or a number only the model could read
        if command.get("reference") == "change":
            raise Problem("clarify", "Which level?")
        return to_feet(value, normalised)
    if not matching and len(said) > 1:
        raise Problem("clarify", "Which level?")
    feet, word = next((s for s in matching if s[1]), (matching or said)[0])
    if word == "by":
        if command.get("verb") not in ("climb", "descend") or feet < config.ALTITUDE_ROUND_FT:
            raise Problem("clarify", "Which level?")
        return aircraft and aircraft["alt"] + (feet if command["verb"] == "climb" else -feet)
    if word is None:
        far = aircraft and abs(feet - aircraft["alt"]) > config.AMBIGUOUS_MOVE_FT
        if far or command.get("reference") == "change":
            raise Problem("clarify", f"To {feet} feet, or by {feet} feet?")
    return feet


def check_altitude(command, aircraft, normalised):
    ft = target_level(command, aircraft, normalised)
    if ft is None:
        return None  # the unknown aircraft is asked about already
    ft = to_hundreds(in_range(ft, config.ALTITUDE_FT, "Altitude", " ft"))
    checked = {"type": "altitude", "verb": command.get("verb"), "altitude_ft": ft}
    if aircraft:
        now = to_hundreds(aircraft["alt"])
        actual = "climb" if ft > now else "descend" if ft < now else "maintain"
        checked["verb"] = checked["verb"] or actual
        # FR-AI-10: the word and the traffic disagree, so one of them was misheard.
        if {checked["verb"], actual} == {"climb", "descend"}:
            nouns = {"climb": "a climb", "descend": "a descent"}
            raise Problem(
                "clarify",
                f"{aircraft['cs']} is at {level(now)}. {level(ft)} would be {nouns[actual]}, not {nouns[checked['verb']]}. Confirm?",
            )
    return checked


def check_heading(command, _, normalised):
    degrees = require(command, "heading_deg", "Which heading?")
    said = [int(n) for n in re.findall(r"\bheading (?:(?:to|of) )?(\d+)\b", normalised)]
    if said and degrees % 360 not in [n % 360 for n in said if n <= 360] and max(said) <= 360:
        raise Problem("clarify", "Which heading?")  # "heading 09 or 0" is not 90 (FR-AI-09)
    degrees = in_range(degrees or 360, config.HEADING_DEG, "Heading", "")
    return {"type": "heading", "heading_deg": degrees, **({"turn": command["turn"]} if "turn" in command else {})}


def check_turn_by(command, *_):
    degrees = in_range(require(command, "degrees", "Turn by how many degrees?"), config.TURN_DEG, "Turn of", " degrees")
    return {"type": "turn_by", "degrees": degrees, "turn": require(command, "turn", "Turn left or right?")}


def check_speed(command, *_):
    speed = require(command, "speed_kt", "What speed?")
    return {"type": "speed", "speed_kt": in_range(speed, config.SPEED_KT, "Speed", " knots")}


CHECKS = {"altitude": check_altitude, "heading": check_heading, "turn_by": check_turn_by, "speed": check_speed}


# --- Guardrails ----------------------------------------------------------------------------


def find_aircraft(callsign, aircraft):
    """The aircraft with this callsign, given exactly or as telephony + number."""
    wanted = {callsign.upper(), to_callsign(callsign)}
    return next((a for a in aircraft if a["cs"].upper() in wanted), None)


def number_was_said(callsign, normalised):
    """False if the flight number is nowhere in the text: then the model guessed the aircraft (FR-AI-09).

    The airline may be misheard ("cutter 570" for Qatar 570), but not replaced by a whole callsign.
    """
    number = re.search(r"\d+", callsign)
    digits = re.sub(r"\b(?:o|oh)\b", "0", normalised)  # "one o one"
    digits = re.sub(r"(?<=\d) (?=\d)", "", digits)  # "81 57"
    return number is None or number[0] in digits


def validate(parse, normalised, aircraft, selected=None):
    """Check one parse. Raises ValueError if it does not fit the schema.

    normalised: the controller's text after normalise(); aircraft: everything on the
    radar; selected: the selected callsign or None.
    """
    callsign, commands, unclear = read_parse(parse)
    if is_group(normalised):
        return outcome([Problem("rejected", "Instruct one aircraft at a time.")])
    if TO_PARSER.search(normalised):
        return outcome([Problem("clarify", "That is not an instruction to an aircraft. Please say only the instruction.")])

    problems = []
    target = find_aircraft(callsign or selected or "", aircraft)
    if UNCLEAR_WHO.search(normalised) or target and callsign and not number_was_said(target["cs"], normalised):
        target = None
        problems.append(Problem("clarify", "Which aircraft?"))
    elif not target:
        name = re.sub(r"[^A-Z0-9]", "", to_callsign(callsign))[:10]
        problems.append(Problem("clarify", f"{name} is not on the radar. Which aircraft?" if name else "Which aircraft?"))

    commands = merge_same_level(commands, normalised)
    kinds = [c["type"] for c in commands]
    if len(set(kinds)) < len(kinds):
        problems.append(Problem("rejected", "Give only one instruction of each kind."))
    if "heading" in kinds and "turn_by" in kinds:
        problems.append(Problem("rejected", "Give either a heading or a turn in degrees, not both."))

    checked = []
    for command in commands:
        try:
            checked.append(CHECKS[command["type"]](command, target, normalised))
        except Problem as problem:
            problems.append(problem)
    # A "correction" that normalise() could not apply (FR-AI-04): which value holds is not known.
    unclear = unclear or re.search(r"\bcorrection\b", normalised)
    # The parser's own question may be a model's words, so it is not repeated to the controller.
    if unclear and not problems:
        problems.append(Problem("clarify", "I did not understand all of that. Please say it again."))
    elif not commands:
        problems.append(Problem("clarify", "What is the instruction?"))
    return outcome(problems, target, checked, assumed=not callsign)


def outcome(problems, target=None, commands=(), assumed=False):
    """The result in the field names of SRS 10.2. Rejected outranks clarify."""
    callsign = target["cs"] if target else None
    status = "ok"
    if problems:
        status = "rejected" if any(p.outcome == "rejected" for p in problems) else "clarify"
    return {
        "status": status,
        "callsign": callsign,
        "commands": list(commands) if status == "ok" else [],
        "readback": readback(callsign, commands) if status == "ok" else None,
        "issues": [str(p) for p in problems],
        "clarification": str(problems[0]) if status == "clarify" else None,
        "assumed_selected": bool(target) and assumed,
    }
