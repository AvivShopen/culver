"""A form comes from outside. Whatever it is, the server must neither crash nor stand still."""
import threading
import time

import pytest

from culver import forms
from culver.core import Caller, Core, Item, Limits, Request
from culver.forms import BadForm, check_form, misfit
from culver.models import Scripted
from culver.permissions import Everyone

SLOW = {"type": "string", "pattern": "^(a+)+$"}
EXPLODES = {"$ref": "#/$defs/a0", "$defs": {"a40": {"type": "string"},
            **{f"a{i}": {"allOf": [{"$ref": f"#/$defs/a{i + 1}"}] * 2} for i in range(40)}}}
DEEP = {}
for _ in range(3000):
    DEEP = {"properties": {"a": DEEP}}
HOSTILE = {
    "refers to itself": {"$ref": "#"},
    "part refers to itself": {"$defs": {"a": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"},
    "explodes": EXPLODES,
    "endlessly deep": DEEP,
    "huge": {"description": "x" * 1_000_000},
    "odd kind": {"$schema": 5},
    "no such type": {"type": "nonsense"},
    "broken pattern": {"type": "string", "pattern": "("},
    "not a number": {"minimum": float("nan")},
    "not an object": ["type"],
    "unknown format": {"type": "string", "format": "phone"},
}


class Facts:
    name = "facts"

    def describe(self, caller, allow):
        return "facts"

    def fetch(self, caller, text, allow):
        return [Item("facts: x", "four")]


def ask(form, output, **limits):
    script = [{"action": "fetch", "source": "facts", "input": "x"}, {"action": "answer", "output": output, "evidence": ["e1"]}]
    return Core(Scripted(script), [Facts()], Everyone()).handle(Request(Caller("a"), "q", form, Limits(**limits)))


@pytest.mark.parametrize("name", HOSTILE)
def test_a_hostile_form_is_refused_before_a_model_is_asked(name):
    start = time.monotonic()
    r = ask(HOSTILE[name], "x")
    assert (r.status, r.model_calls) == ("invalid", 0) and r.reason
    assert time.monotonic() - start < 5  # one second of computing, but maybe on a busy machine


def test_a_slow_pattern_ends_in_time_and_stops_nobody_else():
    ticks, done = [], threading.Event()

    def tick():
        while not done.wait(.01):
            ticks.append(time.monotonic())

    other = threading.Thread(target=tick)
    other.start()
    start = time.monotonic()
    r = ask(SLOW, "a" * 40 + "!", seconds=.5)
    took = time.monotonic() - start
    done.set()
    other.join()
    assert r.status == "limit" and took < .9
    assert max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < .4


def test_a_check_that_takes_too_long_makes_the_form_invalid():
    r = ask(SLOW, "a" * 40 + "!")
    assert r.status == "invalid" and "too long" in r.reason and r.output is None
    assert ask(SLOW, "aaa").status == "answered"  # and the next check works again


def test_a_number_that_the_checker_cannot_handle_is_invalid_not_a_crash():
    assert ask({"type": "number", "multipleOf": .1}, 10**400).status == "invalid"


def test_a_checking_process_that_died_is_replaced():
    check_form({"type": "string"})
    forms._idle.extend(forms._start() for _ in range(2))  # several can have died, such as when the memory ran out
    for process in forms._idle:
        process.kill()
        process.wait()
    assert misfit("x", {"type": "string"}) is None


@pytest.mark.parametrize(("name", "good", "bad"), [
    ("date", "2026-02-28", ["not a date at all", "2026-02-30", "20260228", "2026-02-28\n", "28.02.2026"]),
    ("time", "10:11:12Z", ["10:11", "25:00:00Z", "10:11:12"]),
    ("date-time", "2026-01-02T03:04:05+01:00", ["soon", "2026-01-02", "2026-01-02 03:04:05Z", "2026-01-02T03:04:05"]),
    ("email", "ana.b@example.com", ["nobody", "a@b", "a b@example.com", "a..b@example.com"]),
    ("uri", "https://example.com/a?b=c", ["example", "//example.com", "https://a b"]),
    ("uuid", "12345678-1234-1234-1234-1234567890ab", ["12345678123412341234123456789012", "x"]),
    ("ipv4", "192.0.2.1", ["192.0.2", "192.0.2.256"]),
    ("ipv6", "2001:db8::1", ["192.0.2.1", "2001:db8::1%eth0"]),
])
def test_a_format_is_enforced(name, good, bad):
    form = {"type": "object", "properties": {"x": {"type": "string", "format": name}}}
    assert misfit({"x": good}, form) is None
    assert all("not a valid" in misfit({"x": b}, form) for b in bad)


def test_a_format_that_cannot_be_checked_is_named():
    with pytest.raises(BadForm, match="'phone'.*date"):
        check_form({"type": "array", "items": {"type": "string", "format": "phone"}})
    check_form({"type": "object", "properties": {"format": {"type": "string"}}, "examples": [{"format": "pdf"}]})  # a field, and data


def test_the_end_of_a_pattern_is_the_end_of_the_text():
    assert misfit("2026\n", {"type": "string", "pattern": r"^\d{4}$"})


def test_the_model_can_use_parts_named_in_the_older_way():
    seen = []

    class Model:
        def next(self, system, transcript, schema):
            seen.append(schema)
            return {"action": "refuse", "reason": "r"}, 0

    form = {"definitions": {"n": {"type": "number"}}, "properties": {"total": {"$ref": "#/definitions/n"}}}
    Core(Model(), [], Everyone()).handle(Request(Caller("a"), "q", form))
    assert seen[0]["definitions"] == form["definitions"]
