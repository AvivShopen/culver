"""Does an answer have the form that the caller asked for? A form is a JSON schema.

The form comes from outside, so checking it is work that a stranger chose. A text pattern such as ^(a+)+$ can take
longer than anyone will wait, and while it runs Python can neither interrupt it nor run any other thread. So checks run
in a process of their own. It ends itself when one check takes too long, and a new one takes its place.
The timer for this exists on Linux and macOS, not on Windows.
"""
import datetime
import functools
import ipaddress
import itertools
import json
import os
import re
import signal
import subprocess
import sys
import threading
import uuid

import jsonschema
import referencing

SECONDS = 1.0  # of computing time for one check; an ordinary one takes a thousandth of this
MAX_CHARS = 50_000  # the size of a form


class BadForm(Exception):
    """The form itself is the problem, so no answer can be right. The message is for the caller."""


def check_form(form):
    """Raise BadForm if this is not a form that answers can be held to."""
    _ask(_text_of(form))


def misfit(output, form):
    """Why the output does not have this form, or None. A form of None asks for plain text."""
    if form is None:
        fine = isinstance(output, str) and output.strip()
        return None if fine else "the output must be a text that is not empty; if you found no answer, refuse"
    try:
        json.dumps(output, allow_nan=False)
    except ValueError:
        return "the output contains a number that is not a real number"
    except (TypeError, RecursionError):
        return "the output is not plain JSON"
    return _ask(_text_of(form), output)


def _text_of(form):
    try:
        text = json.dumps(form, allow_nan=False) if isinstance(form, dict) else None
    except (TypeError, ValueError, RecursionError):
        text = None
    if text is None:
        raise BadForm("the requested form is not a JSON schema")
    if len(text) > MAX_CHARS:
        raise BadForm(f"the requested form is longer than {MAX_CHARS} characters")
    return text


# --- on the side of the server ----------------------------------------------------------------------------------

_idle = []  # checking processes with nothing to do
_slots = threading.BoundedSemaphore(os.cpu_count() or 2)
os.register_at_fork(after_in_child=_idle.clear)  # two servers must never read each other's verdicts


def _take(new=False):
    try:
        return _start() if new else _idle.pop()
    except IndexError:
        return _start()


def _start():
    # -P: Python must not look for libraries in this folder
    return subprocess.Popen([sys.executable, "-P", __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="ascii")


def warm_up():
    """Start a checking process now, so that the first request does not wait for it."""
    _idle.append(_take())


def _ask(*job):
    with _slots:
        for again in (False, True):  # the first process may have been gone already, which says nothing about the form
            process = _take(new=again)
            try:
                process.stdin.write(json.dumps(job) + "\n")
                process.stdin.flush()
                reply = process.stdout.readline()
            except OSError:
                reply = ""
            if reply:
                _idle.append(process)
                bad_form, problem = json.loads(reply)
                if bad_form:
                    raise BadForm(bad_form)
                return problem
            process.kill()
            process.communicate()
            if process.returncode == -signal.SIGPROF:
                raise BadForm("checking an answer against the requested form takes too long; use a simpler pattern or structure")
    raise BadForm("the requested form cannot be checked")


# --- in the checking process ------------------------------------------------------------------------------------

def _is_time(v):
    return re.fullmatch(r"\d\d:\d\d:\d\d(\.\d+)?([Zz]|[+-]\d\d:\d\d)", v, re.ASCII) and datetime.time.fromisoformat(v.upper())


FORMATS = {
    "date": lambda v: datetime.date.fromisoformat(v).isoformat() == v,
    "time": lambda v: _is_time(v) is not None,
    "date-time": lambda v: v[10:11] in ("T", "t") and _is_time(v[11:]) is not None and datetime.datetime.fromisoformat(v.upper()),
    "email": lambda v: re.fullmatch(r"(?!\.)(?!.*\.\.)[^\s@]+(?<!\.)@[^\s@.]+(\.[^\s@.]+)+", v),
    "uri": lambda v: re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[!-~]+", v),
    "uuid": lambda v: str(uuid.UUID(v)) == v.lower(),
    "ipv4": ipaddress.IPv4Address,
    "ipv6": lambda v: "%" not in v and ipaddress.IPv6Address(v),
}


class _Formats(jsonschema.FormatChecker):
    """JSON Schema lets a checker ignore "format". Here a format is enforced or the form is refused."""

    def __init__(self):
        super().__init__(formats=())

    def check(self, instance, format):
        if format not in FORMATS:
            raise BadForm(f"the format {format!r} cannot be checked here; leave it out or use a pattern. "
                          f"Formats that can be checked: {', '.join(FORMATS)}")
        try:
            good = not isinstance(instance, str) or FORMATS[format](instance)
        except ValueError:
            good = False
        if not good:
            raise jsonschema.exceptions.FormatError(f"{str(instance)[:200]!r} is not a valid {format!r}")


def _formats_in(form):
    """Every format the form asks for. What stands under const, enum, default and examples is data, not form."""
    if isinstance(form, dict) and isinstance(form.get("format"), str):
        yield form["format"]
    parts = [v for k, v in form.items() if k not in ("const", "enum", "default", "examples")] if isinstance(form, dict) else form
    for part in parts if isinstance(form, dict | list) else ():
        yield from _formats_in(part)


def _pattern(validator, pattern, value, form):
    """In JSON Schema a "$" at the end means the very end. Python's also matches before a last line break."""
    if isinstance(value, str) and not re.search(re.sub(r"(?<!\\)\$$", r"\\Z", pattern), value):
        yield jsonschema.ValidationError(f"{value[:200]!r} does not match the pattern {pattern!r}")


def _errors(checker, value):
    """The first hundred are enough to say what is wrong. A nested form can have millions."""
    return itertools.islice(checker.iter_errors(value), 100)


@functools.lru_cache(maxsize=200)
def _checker(text):
    form = json.loads(text)
    kind = jsonschema.validators.validator_for(form, default=jsonschema.Draft202012Validator)
    kind.check_schema(form)
    formats = _Formats()
    for name in _formats_in(form):
        formats.check(None, name)
    # An empty registry: nothing a form refers to is ever downloaded, because that would let a caller reach
    # addresses that only the server can see.
    checker = jsonschema.validators.extend(kind, {"pattern": _pattern})(form, registry=referencing.Registry(), format_checker=formats)
    # A form that goes in circles or explodes does so on any value, so it is found out before money is spent on it.
    for sample in (None, True, 0, "", [], {}):
        for _ in _errors(checker, sample):
            pass
    return checker


def _verdict(text, *outputs):
    """(what is wrong with the form, what is wrong with the output)"""
    try:
        checker = _checker(text)
        for output in outputs:
            if error := jsonschema.exceptions.best_match(_errors(checker, output)):
                return None, f"the output does not match the requested form: {error.message[:500]}"
        return None, None
    except BadForm as e:
        return str(e), None
    except jsonschema.SchemaError as e:
        return f"the requested form is not a JSON schema: {e.message[:300]}", None
    except referencing.exceptions.Unresolvable:
        return "the requested form refers to something outside itself", None
    except RecursionError:
        return "the requested form refers to itself without end or is nested too deeply", None
    except Exception:  # whatever else a form can break is still the form's fault, never a crash
        return "the requested form cannot be checked", None


def _serve():
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # this process ends when the server closes the pipe
    for line in sys.stdin:
        signal.setitimer(signal.ITIMER_PROF, SECONDS)  # nothing handles this signal, so it ends the process at once
        reply = _verdict(*json.loads(line))
        signal.setitimer(signal.ITIMER_PROF, 0)
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    _serve()
