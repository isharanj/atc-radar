"""ai/phraseology.py: how controllers say things, in both directions.

  normalise()       what was typed or heard -> plain lower-case words and digits
                    (FR-AI-04). Both parsers and the guardrails read this form.
  find_callsigns()  airline name or code + number -> ICAO callsign
  readback()        checked commands -> the words the pilot says back (FR-AI-11)

Readbacks are built here from checked values only. No text written by a language
model can reach them.
"""

import re

from ai import config

# --- Numbers (FR-AI-04) ---------------------------------------------------------

DIGITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "tree": 3, "fower": 4, "fife": 5, "niner": 9,  # ICAO pronunciation
}
TEENS = dict(zip("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(10, 20)))
TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))

UNITS = {"ft": "feet", "foot": "feet", "kt": "knots", "kts": "knots", "knot": "knots", "deg": "degrees", "degree": "degrees"}
SHORT_FORMS = {"hdg": "heading", "spd": "speed"}


def read_atom(tokens, i):
    """One spoken piece of a number at tokens[i]: (digits, next position), or None.

    "six" -> "6", "sixteen" -> "16", "sixty five" -> "65", "16" -> "16".
    """
    word = tokens[i] if i < len(tokens) else ""
    if word in DIGITS:
        return str(DIGITS[word]), i + 1
    if word in TEENS:
        return str(TEENS[word]), i + 1
    if word in TENS:
        following = tokens[i + 1] if i + 1 < len(tokens) else ""
        if DIGITS.get(following):  # not zero: "twenty zero" is 2-0-0
            return str(TENS[word] + DIGITS[following]), i + 2
        return str(TENS[word]), i + 1
    if re.fullmatch(r"\d{1,2}", word):
        return word, i + 1
    return None


def read_group(tokens, i):
    """Pieces said one after another join up: "sixty five sixteen" -> "6516", "one twenty" -> "120".

    Returns (digits, number of pieces, next position), or None. A written number of
    three or more digits is complete, so "270 250" stays two numbers.
    """
    if i < len(tokens) and re.fullmatch(r"\d{3,}", tokens[i]):
        return tokens[i], 1, i + 1
    digits, pieces = "", 0
    while atom := read_atom(tokens, i):
        digits += atom[0]
        pieces += 1
        i = atom[1]
        if i < len(tokens) and tokens[i] == "oh" and read_atom(tokens, i + 1):  # "two oh five"
            digits += "0"
            i += 1
    return (digits, pieces, i) if pieces else None


def read_number(tokens, i):
    """A whole number at tokens[i], with thousand and hundred: (digits, next position), or None."""
    group = read_group(tokens, i)
    if not group:
        return None
    digits, _, i = group
    word = tokens[i] if i < len(tokens) else ""
    if word == "hundred":
        rest, i = read_tail(tokens, i + 1, int(digits) * 100)
        return str(rest), i
    if word != "thousand":
        return digits, i
    total = int(digits) * 1000
    i += 1
    rest = read_group(tokens, i)
    if not rest:
        return str(total), i
    digits, pieces, after = rest
    if after < len(tokens) and tokens[after] == "hundred" and len(digits) == 1:
        total, i = read_tail(tokens, after + 1, total + int(digits) * 100)
    elif len(digits) == 3 or (pieces == 1 and len(digits) == 2):  # "five zero zero", "fifty"
        total, i = total + int(digits), after
    return str(total), i


def read_tail(tokens, i, total):
    """Add what may follow "hundred": "sixty", "sixty five", "and twenty"."""
    start = i + 1 if i < len(tokens) and tokens[i] == "and" else i
    rest = read_group(tokens, start)
    if rest and rest[1] == 1 and len(rest[0]) <= 2:
        after = tokens[rest[2]] if rest[2] < len(tokens) else ""
        if after not in ("hundred", "thousand"):
            return total + int(rest[0]), rest[2]
    return total, i


# --- Normalising text (FR-AI-04) ---------------------------------------------------


def normalise(text):
    """"IndiGo six five one six, climb flight level tree six zero" -> "indigo 6516, climb fl 360"."""
    text = text.lower().replace("°", " degrees ").replace("'", "").replace("’", "")
    text = re.sub(r"\b(\d{1,2}),(\d{3})\b", r"\1\2", text)  # 8,000
    text = re.sub(r"\bflight\s*levels?\b", " fl ", text)
    # Words, whole or decimal numbers, and separators. Sentence ends count as commas.
    tokens = []
    for token in re.findall(r"\d+\.\d+k?|[^\W_]+|[,.;!?]", text):
        tokens += split_token(token, tokens)
    out = []
    i = 0
    while i < len(tokens):
        number = read_number(tokens, i)
        if number:
            out.append(number[0])
            i = number[1]
        else:
            out.append(tokens[i])
            i += 1
    return apply_corrections(re.sub(r"(?: ?,)+", ",", " ".join(out)).strip(", "))


def split_token(token, before):
    """Separate what is often written together: fl360, hdg270, 250kts, 8k."""
    if token in ",.;!?":
        return [","]
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)k", token):
        thousands = float(m[1]) * 1000
        # "speedbird 12k" is a callsign, not 12,000.
        if thousands.is_integer() and not ALIAS_AT_END.search(" ".join(before)):
            return [str(int(thousands))]
    if m := re.fullmatch(r"(fl|hdg|heading|spd|speed)(\d+)", token):
        return [SHORT_FORMS.get(m[1], m[1]), m[2]]
    if m := re.fullmatch(r"(\d+)(ft|feet|kts?|knots|deg|degrees)", token):
        return [m[1], UNITS.get(m[2], m[2])]
    return [UNITS.get(token) or SHORT_FORMS.get(token) or token]


# --- Callsigns (Appendix C) ----------------------------------------------------------


def _aliases():
    """{name without spaces: code} and one pattern for all names, longest first, so that
    "air india express" is not read as "air india"."""
    names = {}
    for code, (telephony, others) in config.TELEPHONY.items():
        for name in (code, telephony, *others):
            names[name.lower()] = code
    names["6 e"] = "IGO"  # "six e", as 6E is spoken
    longest_first = sorted(names, key=lambda n: len(n.replace(" ", "")), reverse=True)
    pattern = "|".join(n.replace(" ", " ?") for n in longest_first)
    return {n.replace(" ", ""): code for n, code in names.items()}, pattern


ALIASES, ALIAS_PATTERN = _aliases()
ALIAS_AT_END = re.compile(rf"\b(?:{ALIAS_PATTERN})$")
CALLSIGN = re.compile(
    rf"\b(?P<alias>{ALIAS_PATTERN}) ?(?P<number>\d[0-9a-z]*)\b"  # known airline
    r"|\b(?P<code>[a-z]{3}\d[0-9a-z]*)\b"  # any other ICAO callsign, e.g. klm31a
)


def find_callsigns(normalised):
    """Every callsign in normalised text, as (ICAO callsign, start, end)."""
    found = []
    for m in CALLSIGN.finditer(normalised):
        code = ALIASES[m["alias"].replace(" ", "")] + m["number"] if m["alias"] else m["code"]
        found.append((code.upper(), m.start(), m.end()))
    return found


def without_callsigns(normalised):
    """The text with a comma in place of each callsign."""
    return CALLSIGN.sub(",", normalised)


def to_callsign(text):
    """"IndiGo 6516", "IFLY 6516" or "igo6516" -> "IGO6516". Other text is only tidied."""
    normalised = normalise(text)
    found = find_callsigns(normalised)
    if len(found) == 1 and found[0][1:] == (0, len(normalised)):
        return found[0][0]
    return normalised.replace(" ", "").upper()


# --- "Correction" (FR-AI-04) ---------------------------------------------------------------

# A value with the words that belong to it: "fl 340", "heading 270 degrees", "speed to 250 knots", "2000 feet", "360".
VALUE = re.compile(r"(?:\b(?P<name>fl|heading|speed)(?P<link>(?: to| at| of)?) )?(?<![\w.])(?P<n>\d+)(?![\w.])(?: (?P<unit>feet|knots|degrees)\b)?")
KINDS = {"fl": "altitude", "feet": "altitude", "heading": "heading", "degrees": "degrees", "speed": "speed", "knots": "speed"}
VERB_KINDS = {"climb": "altitude", "descend": "altitude", "maintain": "altitude", "reduce": "speed", "increase": "speed"}
VERB_BEFORE = re.compile(r"\b(climb|descend|maintain|reduce|increase)(?: to| at| by| altitude| level)* $")
CORRECTION = re.compile(r",? ?\bcorrection\b,? ?")
# Words repeated before the new value: "climb 340, correction, climb 360".
REPEATED = re.compile(r"(?:(?:climb|descend|maintain|turn|fly|left|right|reduce|increase|to|at|by) )*")


def apply_corrections(text):
    """"climb fl 34, correction, 360" -> "climb fl 360".

    The value after "correction" replaces the one before it. Whatever is less clear than
    that stays as it is, with the word "correction", and the guardrails ask.
    """
    start = 0
    while m := CORRECTION.search(text, start):
        corrected = correct(text[:m.start()], text[m.end():])
        if corrected is None:
            start = m.end()
        else:
            text, start = corrected, 0
    return text


def correct(before, after):
    """The text with the first value of `after` in place of one in `before`, or None."""
    callsigns = find_callsigns(before)
    new = CALLSIGN.match(after)
    if new:
        if not callsigns:
            return None
        _, start, end = callsigns[-1]
        return before[:start] + new[0] + before[end:] + after[new.end():]

    repeated = REPEATED.match(after)[0]
    new = VALUE.match(after, len(repeated))
    words = set(repeated.split()) - {"to", "at"}
    if not new or not words <= set(before.split()) or "by" in before.split() and "to" in repeated.split():
        return None  # another verb or side, or a change that became a target: not only the value differs
    rest = after[new.end():]
    if callsigns and callsigns[-1][2] == len(before):  # "indigo 6516, correction, 6517"
        return re.sub(r"\d\w*$", new["n"], before) + rest if new[0] == new["n"] and not repeated else None

    olds = [m for m in VALUE.finditer(before) if not any(start <= m.start() < end for _, start, end in callsigns)]
    kind = kind_of(new, "")
    last = olds[-1] if olds and olds[-1].end() == len(before) else None
    old = last if last and fits(kind, kind_of(last, before)) else None
    if not old and kind:  # said later: "climb fl 340, turn left heading 270, correction, fl 360"
        old = next((m for m in reversed(olds) if kind_of(m, before) == kind), None)
    if not old:
        return None
    if not kind:  # a number alone keeps the words around the old one
        value = before[old.start():old.start("n")] + new["n"] + (f" {old['unit']}" if old["unit"] else "")
    elif old["name"] in ("heading", "speed") and not new["name"]:
        value = f"{old['name']}{old['link']} {new[0]}"
    else:
        value = new[0]
    return before[:old.start()] + value + before[old.end():] + rest


def kind_of(value, before):
    """altitude, heading, degrees or speed, from the value's own words or the verb before it. Else None."""
    word = value["name"] or value["unit"]
    verb = None if word else VERB_BEFORE.search(before[:value.start()])
    return KINDS[word] if word else VERB_KINDS[verb[1]] if verb else None


def fits(new, old):
    """May a value of kind `new` replace one of kind `old`? "Heading 270, correction, 280 degrees" may."""
    return new is None or old is None or new == old or (new, old) == ("degrees", "heading")


# --- Readback (FR-AI-11) -----------------------------------------------------------------


def say_level(ft):
    """Flight levels from 10,000 ft up, feet below."""
    return f"flight level {ft // 100:03d}" if ft >= config.FL_WORDING_FT else f"{ft} feet"


def say_callsign(callsign):
    """"IGO6516" -> "IFLY 6516". Airlines outside Appendix C keep their code."""
    airline = config.TELEPHONY.get(callsign[:3])
    return f"{airline[0]} {callsign[3:]}" if airline else callsign


def say_command(command):
    kind = command["type"]
    if kind == "altitude":
        return f"{command['verb']} {say_level(command['altitude_ft'])}"
    if kind == "heading":
        turn = f"turn {command['turn']}" if "turn" in command else "fly"
        return f"{turn} heading {command['heading_deg']:03d}"
    if kind == "turn_by":
        return f"turn {command['turn']} {command['degrees']} degrees"
    return f"speed {command['speed_kt']} knots"


def readback(callsign, commands):
    """Words for checked commands: "IFLY 6516, climb flight level 360, turn left heading 270"."""
    return ", ".join([say_callsign(callsign), *map(say_command, commands)])
