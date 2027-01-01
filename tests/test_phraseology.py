"""tests/test_phraseology.py: tests for ai/phraseology.py and ai/rules.py (SRS 13.1).

Run with: python -m unittest tests.test_phraseology

Covers normalising (FR-AI-04), callsigns (Appendix C), the rule-based parser
(FR-AI-08) and readbacks (FR-AI-11).
"""

import re
import unittest
from pathlib import Path

from ai import config, rules
from ai.phraseology import find_callsigns, normalise, readback, to_callsign

SRS = (Path(__file__).parent.parent / "SRS.md").read_text(encoding="utf-8")

PHRASES = [
    # ICAO pronunciation
    ("tree", "3"),
    ("fower", "4"),
    ("fife", "5"),
    ("niner", "9"),
    ("flight level tree six zero", "fl 360"),
    ("heading zero niner zero", "heading 090"),
    ("speed two fife zero", "speed 250"),
    # Digit by digit
    ("six five one six", "6516"),
    ("speedbird two two", "speedbird 22"),
    ("heading two seven zero", "heading 270"),
    ("two oh five", "205"),
    # Grouped
    ("five eleven", "511"),
    ("one twenty", "120"),
    ("three sixty", "360"),
    ("sixty five sixteen", "6516"),
    ("two fifty", "250"),
    ("twenty", "20"),
    ("forty five", "45"),
    # Thousand and hundred
    ("one zero thousand five hundred", "10500"),
    ("eight thousand", "8000"),
    ("eleven thousand", "11000"),
    ("twenty five thousand", "25000"),
    ("four thousand five hundred", "4500"),
    ("eight thousand five zero zero", "8500"),
    ("three hundred", "300"),
    ("three hundred sixty", "360"),
    ("two hundred and twenty knots", "220 knots"),
    ("one thousand two hundred fifty", "1250"),
    ("sixty five hundred", "6500"),
    ("10 thousand 5 hundred", "10500"),
    # Flight level forms
    ("FL360", "fl 360"),
    ("FL 360", "fl 360"),
    ("Flight Level 360", "fl 360"),
    ("flight level one zero zero", "fl 100"),
    ("flight level two hundred", "fl 200"),
    # "Correction"
    ("flight level three four, correction, three six zero", "fl 360"),
    ("climb flight level 3 4 correction 360 and turn left heading 270", "climb fl 360 and turn left heading 270"),
    ("climb fl340 correction climb fl360", "climb fl 360"),
    ("climb fl340, correction, 8000 feet", "climb 8000 feet"),
    ("climb fl340, turn left heading 270, correction, flight level 360", "climb fl 360, turn left heading 270"),
    ("turn left heading 270 correction 280 degrees", "turn left heading 280 degrees"),
    ("speed 250 knots correction two three zero", "speed 230 knots"),
    ("speed 250 correction 230 knots, turn left", "speed 230 knots, turn left"),
    ("descend by 2000 feet, correction, 3000 feet", "descend by 3000 feet"),
    ("climb to 340 correction 36 correction 380", "climb to 380"),
    ("indigo 6516, correction, 6517 climb", "indigo 6517 climb"),
    ("indigo 6516 climb correction emirates 511", "emirates 511 climb"),
    # Not clear enough to replace anything: the word stays and the guardrails ask
    ("climb fl340 correction descend fl320", "climb fl 340 correction descend fl 320"),
    ("turn left heading 270 correction right heading 280", "turn left heading 270 correction right heading 280"),
    ("descend by 2000 feet correction to 3000 feet", "descend by 2000 feet correction to 3000 feet"),
    ("climb 340 correction heading 270", "climb 340 correction heading 270"),
    ("indigo 6516 climb correction 340", "indigo 6516 climb correction 340"),
    ("fl 34 correction 3v60", "fl 34 correction 3v60"),
    # k, commas and units
    ("8k", "8000"),
    ("8.5k", "8500"),
    ("8,000", "8000"),
    ("10,500 ft", "10500 feet"),
    ("250kts", "250 knots"),
    ("hdg270", "heading 270"),
    ("turn left 20°", "turn left 20 degrees"),
    # Split by speech recognition
    ("IndiGo 65 16", "indigo 6516"),
    ("IndiGo 6 5 1 6", "indigo 6516"),
    ("six-five-one-six", "6516"),
    # Separate numbers stay separate
    ("climb three six zero, speed two five zero", "climb 360, speed 250"),
    ("heading 270, 250 knots", "heading 270, 250 knots"),
    ("eight thousand and turn left", "8000 and turn left"),
    ("flight level two hundred and two five zero knots", "fl 200 and 250 knots"),
    ("eight thousand five", "8000 5"),
    # Callsigns are not numbers with a k
    ("Speedbird 12K climb", "speedbird 12k climb"),
    # Nothing to do
    ("IGO6516", "igo6516"),
    ("", ""),
    ("  Climb ,, now. ", "climb, now"),
    # The worked example of SRS 9.2
    ("indigo six five one six climb flight level tree six zero and turn left heading two seven zero",
     "indigo 6516 climb fl 360 and turn left heading 270"),
]


class NormaliseTest(unittest.TestCase):
    """FR-AI-04."""

    def test_phrases(self):
        for said, expected in PHRASES:
            with self.subTest(said):
                self.assertEqual(normalise(said), expected)

    def test_normalising_twice_changes_nothing(self):
        for said, expected in PHRASES:
            with self.subTest(said):
                self.assertEqual(normalise(expected), expected)


class CallsignTest(unittest.TestCase):
    """Appendix C."""

    def test_table_matches_the_srs(self):
        section = SRS.split("### C. Airline telephony")[1].split("###")[0]
        rows = re.findall(r"^\| ([A-Z]{3}) \| ([^|]+) \|([^|]*)\|$", section, re.MULTILINE)
        expected = {code: (name.strip(), tuple(o.strip() for o in others.split(",") if o.strip())) for code, name, others in rows}
        self.assertEqual(len(expected), 13)
        self.assertEqual(config.TELEPHONY, expected)

    def test_every_name_of_every_airline(self):
        for code, (telephony, others) in config.TELEPHONY.items():
            for name in (code, telephony, *others):
                with self.subTest(name):
                    self.assertEqual(to_callsign(f"{name} 123"), code + "123")
                    self.assertEqual(to_callsign(f"{name} one two three"), code + "123")

    def test_forms(self):
        for said, expected in [
            ("igo6516", "IGO6516"), ("IGO 6516", "IGO6516"), ("6E6516", "IGO6516"), ("six e six five one six", "IGO6516"),
            ("air india express 12", "AXB12"), ("air india 12", "AIC12"), ("airindia 12", "AIC12"), ("klm31a", "KLM31A"),
            ("delta 123", "DELTA123"), ("", ""),
        ]:
            with self.subTest(said):
                self.assertEqual(to_callsign(said), expected)

    def test_found_anywhere_in_the_text(self):
        found = find_callsigns("climb fl 360 indigo 6516, speedbird 22")
        self.assertEqual([code for code, _, _ in found], ["IGO6516", "BAW22"])
        self.assertEqual(find_callsigns("climb fl 360 heading 090 speed 250 knots"), [])


def altitude(ft, verb="climb"):
    return {"type": "altitude", "verb": verb, "altitude_ft": ft}


def heading(degrees, **turn):
    return {"type": "heading", "heading_deg": degrees, **turn}


def turn_by(degrees, **turn):
    return {"type": "turn_by", "degrees": degrees, **turn}


def speed(knots):
    return {"type": "speed", "speed_kt": knots}


class RulesTest(unittest.TestCase):
    """FR-AI-08."""

    def test_commands(self):
        left, right = {"turn": "left"}, {"turn": "right"}
        for said, *commands in [
            ("climb FL360", altitude(36000)),
            ("climb to flight level three six zero", altitude(36000)),
            ("climb and maintain FL360", altitude(36000)),
            ("descend and maintain FL240", altitude(24000, "descend")),
            ("climb and maintain three sixty", altitude(360)),
            ("descend and maintain 8,000 feet then reduce speed to 220 knots", altitude(8000, "descend"), speed(220)),
            ("descend 8,000 feet", altitude(8000, "descend")),
            ("descend to eight thousand", altitude(8000, "descend")),
            ("descend to altitude 8k", altitude(8000, "descend")),
            ("descend by 2000 feet", {**altitude(2000, "descend"), "reference": "change"}),
            ("climb by two thousand", {**altitude(2000), "reference": "change"}),
            ("maintain FL300", altitude(30000, "maintain")),
            ("climb to three sixty", altitude(360)),  # no unit: left to the guardrails
            ("turn left heading 270", heading(270, **left)),
            ("right heading zero niner zero", heading(90, **right)),
            ("fly heading 090", heading(90)),
            ("heading 90 degrees", heading(90)),
            ("turn left 20 degrees", turn_by(20, **left)),
            ("turn right by 45 degrees", turn_by(45, **right)),
            ("turn twenty degrees to the left", turn_by(20, **left)),
            ("turn 20 degrees", turn_by(20)),
            ("speed 250", speed(250)),
            ("reduce speed to 220 knots", speed(220)),
            ("reduce to two two zero knots", speed(220)),
            ("increase speed 300", speed(300)),
            ("maintain 250 knots", speed(250)),
            ("maintain speed 250", speed(250)),
            ("descend FL240 and turn right heading 090", altitude(24000, "descend"), heading(90, **right)),
            ("climb FL360, turn left heading 270, speed 300 knots", altitude(36000), heading(270, **left), speed(300)),
            ("speed 250 then descend 8000", speed(250), altitude(8000, "descend")),
            ("descend 360 feet", altitude(360, "descend")),
            # Missing values are passed on as missing
            ("climb", {"type": "altitude", "verb": "climb"}),
            ("turn left", {"type": "heading", **left}),
            ("turn right heading", {"type": "heading", **right}),
            ("reduce speed", {"type": "speed"}),
        ]:
            with self.subTest(said):
                parse = rules.parse_text("IndiGo 6516, " + said)
                self.assertEqual(parse, {"callsign": "IGO6516", "commands": commands, "clarification": None})

    def test_callsign(self):
        for said, callsign in [
            ("IGO6516 climb FL360", "IGO6516"), ("climb FL360 IndiGo 6516", "IGO6516"), ("Speedbird two two, climb FL360", "BAW22"), ("climb FL360", None),
        ]:
            with self.subTest(said):
                self.assertEqual(rules.parse_text(said), {"callsign": callsign, "commands": [altitude(36000)], "clarification": None})

    def test_worked_example(self):  # SRS 9.2
        parse = rules.parse_text("indigo six five one six climb flight level tree six zero and turn left heading two seven zero")
        self.assertEqual(parse, {"callsign": "IGO6516", "commands": [altitude(36000), heading(270, turn="left")], "clarification": None})

    def test_anything_not_understood_is_reported(self):
        for said, words in [
            ("do not climb FL360", "do not"), ("delta 123 climb FL360", "delta 123"), ("climb FL360 after passing Delhi", "after passing delhi"),
            ("turn left 270", "270"), ("climb 8.5", "8.5"), ("climb 250 knots", "250 knots"), ("hello", "hello"),
        ]:
            with self.subTest(said):
                self.assertEqual(rules.parse_text(said)["clarification"], f"I did not understand: {words}")

    def test_empty(self):
        self.assertEqual(rules.parse_text(""), {"callsign": None, "commands": [], "clarification": None})


class ReadbackTest(unittest.TestCase):
    """FR-AI-11."""

    def test_wording(self):
        for commands, words in [
            ([altitude(36000), heading(270, turn="left")], "climb flight level 360, turn left heading 270"),
            ([altitude(10000, "descend")], "descend flight level 100"),
            ([altitude(9900, "descend")], "descend 9900 feet"),
            ([altitude(30000, "maintain")], "maintain flight level 300"),
            ([heading(5)], "fly heading 005"),
            ([turn_by(20, turn="right")], "turn right 20 degrees"),
            ([speed(250)], "speed 250 knots"),
        ]:
            with self.subTest(words):
                self.assertEqual(readback("IGO6516", commands), "IFLY 6516, " + words)

    def test_official_telephony(self):
        for code, (telephony, _) in config.TELEPHONY.items():
            self.assertEqual(readback(code + "12", [speed(250)]), f"{telephony} 12, speed 250 knots")
        self.assertEqual(readback("KLM31A", [speed(250)]), "KLM31A, speed 250 knots")


if __name__ == "__main__":
    unittest.main()
