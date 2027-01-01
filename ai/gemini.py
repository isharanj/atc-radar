"""ai/gemini.py: asks Gemini to turn an instruction into JSON, over plain REST.

One call to Gemini.ask() is one command. It may take several HTTP requests, which
share one 8 s budget (FR-AI-07):

  output mode not accepted   the next of the three modes of FR-AI-06
  HTTP 5xx                   one more try after 1 s
  anything else              GeminiError at once; the caller then uses the rules

In public mode every request counts towards a daily budget (FR-PUB-06).

The API key travels only in a request header (NFR-SEC-01). Messages and errors made
here are fixed words, an HTTP status or Google's own error codes. They never contain
the text of an exception or a reply, because either could quote the key.
"""

import json
import logging
import math
import queue
import re
import threading
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ai import config
from ai.schema import PARSE_SCHEMA
from pipeline.config import USER_AGENT

log = logging.getLogger(__name__)

MODES = ("responseFormat", "legacy", "prompt")  # output_mode in SRS 11.2, in the order of FR-AI-06


class GeminiError(Exception):
    """No usable answer. reason is a fallback_reason of SRS 11.2."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


# --- Request and reply -----------------------------------------------------------------


def request_body(mode, text):
    """The generateContent request in one output mode (FR-AI-05, FR-AI-06). No tools are offered (NFR-SEC-03)."""
    system = config.PROMPT
    settings = {"temperature": config.TEMPERATURE}
    if mode == "responseFormat":
        settings["responseFormat"] = {"text": {"mimeType": "APPLICATION_JSON", "schema": PARSE_SCHEMA}}
    elif mode == "legacy":
        settings |= {"responseMimeType": "application/json", "responseJsonSchema": PARSE_SCHEMA}
    else:
        system += "\nAnswer with the JSON object only, without any other text. It must fit this JSON Schema:\n" + json.dumps(PARSE_SCHEMA)
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": settings,
    }


def read_reply(body):
    """The model's text in a generateContent reply. Raises ValueError if there is none."""
    try:
        parts = json.loads(body)["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (LookupError, TypeError, AttributeError, RecursionError) as err:  # blocked, or not a Gemini reply
        raise ValueError("no answer in the reply") from err
    if not text.strip():
        raise ValueError("empty answer")
    return text


def extract_json(text):
    """The one JSON object in the model's text, which may be in a code fence or a sentence.

    Raises ValueError if there is none, or more than one: choosing could pick the wrong one.
    """
    decoder = json.JSONDecoder()
    found = []
    at = text.find("{")
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except RecursionError as err:
            raise ValueError("nested too deeply") from err
        found.append(value)
        at = text.find("{", end)
    if len(found) != 1:
        raise ValueError("not exactly one JSON object")
    return found[0]


class ApiError:
    """What an error reply says: {"error": {"message", "status", "details": [...]}}."""

    def __init__(self, status, body, headers):
        self.status = status
        try:
            error = json.loads(body)["error"]
            details = [d for d in error.get("details", []) if isinstance(d, dict)]
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            error, details = {}, []
        self.text = json.dumps(error)
        reasons = [error.get("status"), *(d.get("reason") for d in details)]
        # Only Google's own codes, such as INVALID_ARGUMENT. An API key does not look like this.
        self.codes = [r for r in reasons if isinstance(r, str) and re.fullmatch(r"[A-Z_]{3,40}", r)]
        self.wait_s = read_wait([d.get("retryDelay") for d in details] + [headers.get("Retry-After")])

    def is_bad_key(self):
        """A wrong key is a 400, like a wrong field name, so the status alone does not tell."""
        named = any(c.startswith("API_KEY_") for c in self.codes) or "api key" in self.text.lower()
        return self.status == 401 or self.status in (400, 403) and named  # a 429 may mention the key too

    def rejects_mode(self, mode):
        """FR-AI-06: is this about how the output was asked for, so that the next mode may work?"""
        if self.status != 400 or self.is_bad_key() or mode == MODES[-1]:
            return False
        # The API may write a field as response_format. After the legacy fields, any 400 leads to prompt mode.
        return mode == "legacy" or "responseformat" in self.text.replace("_", "").lower()

    def __str__(self):
        return " ".join([f"HTTP {self.status}", *self.codes])


def read_wait(values):
    """Seconds to wait after a 429, from "17s" in the reply or a Retry-After header."""
    for value in values:
        if m := re.fullmatch(r"(\d{1,9}(?:\.\d+)?)s?", str(value)):
            return min(float(m[1]), config.RATE_LIMIT_WAIT_MAX_S)
    return config.RATE_LIMIT_WAIT_S


# --- HTTP --------------------------------------------------------------------------------


def exchange(model, key, body, timeout):
    """One POST. Returns (status, body, headers), or raises GeminiError."""
    request = Request(f"{config.GEMINI_URL}/{quote(model, safe='')}:generateContent", data=json.dumps(body).encode("utf-8"))
    request.add_header("Content-Type", "application/json")
    request.add_header("User-Agent", USER_AGENT)
    # Unredirected: a redirect to another host must not receive the key.
    request.add_unredirected_header("x-goog-api-key", key)
    try:
        try:
            response = urlopen(request, timeout=timeout)
        except HTTPError as err:
            response = err
        with response:
            return response.status, response.read(config.REPLY_MAX_BYTES), response.headers
    except (OSError, HTTPException) as err:
        if isinstance(err, TimeoutError) or isinstance(err, URLError) and isinstance(err.reason, TimeoutError):
            raise GeminiError("timeout", "no answer in time") from None
        raise GeminiError("error", "no connection") from None


def exchange_before(deadline, model, key, body):
    """exchange(), given up at the deadline.

    urlopen's own timeout restarts with every byte and does not cover the DNS lookup,
    so the request runs in a thread that is left behind when time is up.
    """
    left = deadline - time.monotonic()
    if left <= 0:
        raise GeminiError("timeout", "no time left")
    answers = queue.SimpleQueue()

    def work():
        try:
            answers.put(exchange(model, key, body, left))
        except GeminiError as err:
            answers.put(err)
        except Exception:  # its text could hold the key
            answers.put(GeminiError("error", "request failed"))

    threading.Thread(target=work, daemon=True).start()
    try:
        answer = answers.get(timeout=left)
    except queue.Empty:
        raise GeminiError("timeout", "no answer in time") from None
    if isinstance(answer, GeminiError):
        raise answer
    return answer


# --- Client --------------------------------------------------------------------------------


class Gemini:
    """Remembers between commands which output mode works, a refused key and a rate limit."""

    def __init__(self):
        self._modes = {}  # model -> output mode that worked
        self._refused_key = None
        self._wait_until = 0.0
        self._day, self._sent = None, 0  # HTTP requests sent on that day (FR-PUB-06)
        self._count_lock = threading.Lock()

    def status(self):
        """The Gemini part of GET /api/ai/status (FR-AI-17)."""
        return {
            "key_set": bool(config.api_key()),
            "model": config.model(),
            "output_mode": self._modes.get(config.model()),  # null until a request has worked
            "rate_limit_wait_s": self.wait_s(),
        }

    def wait_s(self):
        return max(0, math.ceil(self._wait_until - time.monotonic()))

    def budget_used_up(self):
        """FR-PUB-06: no more requests today? Never true outside public mode."""
        budget = config.daily_budget()
        with self._count_lock:
            return budget is not None and self._sent_today() >= budget

    def _sent_today(self):
        day = (time.time() + config.DAY_UTC_OFFSET_S) // 86_400
        if day != self._day:
            self._day, self._sent = day, 0
        return self._sent

    def _count_request(self):
        """Count one HTTP request, or raise if the day's budget has none left."""
        budget = config.daily_budget()
        with self._count_lock:
            if budget is not None and self._sent_today() >= budget:
                raise GeminiError("daily_limit", "daily budget used up")
            self._sent += 1

    def ask(self, text):
        """Send one prompt. Returns (the model's text, output mode), or raises GeminiError."""
        key, model = config.api_key(), config.model()
        if not key:
            raise GeminiError("no_key", "no API key")
        # Characters that cannot be in a header would end up in an exception's text.
        if key == self._refused_key or not re.fullmatch(r"[!-~]+", key):
            raise GeminiError("error", "API key is not valid")  # never sent twice (FR-AI-06)
        if self.wait_s():
            raise GeminiError("rate_limited", "waiting after a rate limit")

        deadline = time.monotonic() + config.BUDGET_S
        mode = self._modes.get(model, MODES[0])
        may_repeat = True
        while True:
            self._count_request()
            status, body, headers = exchange_before(deadline, model, key, request_body(mode, text))
            if status == 200:
                self._modes[model] = mode
                try:
                    return read_reply(body), mode
                except ValueError:
                    raise GeminiError("error", "no usable answer") from None
            error = ApiError(status, body, headers)
            if error.rejects_mode(mode):
                log.warning("Gemini: %s, output mode %s not accepted", error, mode)
                mode = MODES[MODES.index(mode) + 1]
            elif status >= 500 and may_repeat and deadline - time.monotonic() > config.RETRY_DELAY_S:
                may_repeat = False
                time.sleep(config.RETRY_DELAY_S)
            else:
                break
        if error.is_bad_key():
            self._refused_key = key
        if status == 429:
            self._wait_until = time.monotonic() + error.wait_s
        raise GeminiError("rate_limited" if status == 429 else "error", str(error))
