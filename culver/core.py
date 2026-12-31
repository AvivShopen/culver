"""The one path every request takes, whoever sends it and whatever it needs.

who is asking -> what they may see -> which knowledge -> repeated steps -> the form asked for

Everything outside this file plugs in through a small contract:
  model.next(system, transcript, schema) -> (dict, cost_usd)
  source.name, source.describe(caller, allow), source.fetch(caller, text, allow) -> [Item]
  source.first_look(caller, question, allow) -> [text]    if it has one: what to fetch before the model is asked
  permissions.allowed(caller, action, resource) -> bool
  store.open(run_id, request) -> an attempt at a run, see runs.py

Whatever costs money can also say beforehand what a call can cost at most:
  model.most(system, transcript, schema) -> dollars     next() then gets a fourth value, the dollars it must stay under
  source.most(caller, text) -> dollars, or None if it cannot say
A call that might pass the cost limit is not started. For a model or source that cannot say, the dearest call so far is
the best guess, so its first call, or one that is dearer than all before, can still pass the limit: once, not again.
Fetches that run side by side count as one call in this.
"""
import hashlib
import json
import logging
import queue
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from .budget import Budget, Stop
from .forms import BadForm, check_form, misfit, warm_up
from .prompt import EMPTY, NAMED, action_schema, opening, shown, system_text
from .repeat import origin, shaped

logger = logging.getLogger(__name__)
AT_ONCE = 10  # fetches in one turn
LOOK_SECONDS = .5  # for what the sources find by themselves before the model is asked
LONGEST_LOOK = 2000  # letters of the question that are searched for by then
PATIENCE = 3  # failures in a row before a source takes a break


@dataclass(frozen=True)
class Caller:
    id: str
    claims: dict = field(default_factory=dict)


@dataclass
class Item:
    """One piece of knowledge, with where it came from."""
    ref: str
    content: str
    rows: list | None = None
    cut: bool = False  # the source left something out, such as rows over its limit
    cost: float = 0.0  # dollars spent on getting it, such as on a model that reads pictures

    @property
    def digest(self):
        return _digest(self.content)


@dataclass
class Limits:
    """They hold for a whole run, however often it is resumed."""
    steps: int = 12
    seconds: float = 120
    cost_usd: float = 0.25
    corrections: int = 2  # how often a bad answer may be sent back

    def __post_init__(self):
        self.steps = int(self.steps)  # JSON has no whole numbers, and half a step left would never be used up


@dataclass
class Request:
    caller: Caller
    question: str
    schema: dict | None = None  # the form of the answer; None means plain text
    limits: Limits = field(default_factory=Limits)
    checks: tuple = ()  # functions that take the output and return a problem as text, or None
    repeatable: bool = False  # ask for an answer that can be saved and rerun without a model
    earlier: tuple | None = None  # in a conversation: the (question, answer) pairs so far, so that "and in May?" can be understood
    notice: Any = None  # called with {"source": ..., "input": ...} when a source is asked, so a channel can show what is going on


@dataclass
class Result:
    """Cost and seconds are those of the whole run, also of its earlier attempts. A call that was still going when the time
    was up counts at the most it can cost, which for a model that does not know its prices is a guess."""
    status: str  # answered | refused | unsupported | invalid | limit | model_error
    output: Any = None
    reason: str = ""
    evidence: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    model_calls: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    run_id: str | None = None  # None if nothing was stored
    caller: Caller | None = None

    def public(self):
        return {k: v for k, v in asdict(self).items() if k not in ("steps", "caller")}


class SourceError(Exception):
    """A source could not serve this input. The message is shown to the model.
    cost: dollars spent all the same. Not knowing (None) counts as the most the call could cost."""

    def __init__(self, message, cost=None):
        super().__init__(message)
        self.cost = cost


class ModelError(RuntimeError):
    """A model could not reply. The message is shown to the asker, so it never names addresses. cost: as above."""

    def __init__(self, message, cost=None):
        super().__init__(message)
        self.cost = cost


class OutOfTime(Exception):
    pass


def today():
    return datetime.now(UTC).date().isoformat()


def _bare(text):
    """A text without its signs and spaces, so that "36 months" and "36months" are the same."""
    return re.sub(r"[\W_]+", "", text).lower()


def _texts(value):
    """Every single text in a value, however deep."""
    if isinstance(value, dict | list):
        return [t for part in (value.values() if isinstance(value, dict) else value) for t in _texts(part)]
    return [value] if isinstance(value, str) else []


def _digest(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def tells(value):
    """Whether a value says something. Nothing, a zero or an empty text can also mean that rows are hidden from this person."""
    if isinstance(value, dict | list):
        return bool(value) and all(map(tells, value.values() if isinstance(value, dict) else value))
    if isinstance(value, str):  # "EUR 0.00" and "0 of 12" say no more than a zero does
        number = re.search(r"\d[\d.,:]*", value)
        return bool(value.strip()) and (not number or bool(re.search("[1-9]", number[0])))
    return bool(value)


def as_form(rows, form):
    """Rows as an answer of this form, or None if there is any question about how they fill it. Other columns are left out,
    and where the form has one field and the rows one column, the name of the column does not matter."""
    of = lambda part, key, kind: value if isinstance(part, dict) and isinstance(value := part.get(key), kind) else None
    fields, shape, plain = of(form, "properties", dict), "row", False
    if of(form, "type", str) == "array":
        fields, shape = of(of(form, "items", dict), "properties", dict), "rows"
    elif fields and len(fields) == 1:
        [(name, inner)] = fields.items()
        items = of(inner, "items", dict) if of(inner, "type", str) == "array" else None
        if of(items, "properties", dict):
            fields, shape = items["properties"], f".{name}"
        elif of(items, "type", str) in ("string", "integer", "number", "boolean"):
            plain = not (len(rows) == 1 and any(isinstance(value, list) for value in rows[0].values()))  # else the list is there already
            shape = f".{name}" if plain else "row"
    if not fields:
        return None
    if all(len(row) == len(fields) == 1 for row in rows):
        rows = [dict(zip(fields, row.values(), strict=True)) for row in rows]
    if not all(set(fields) <= set(row) for row in rows):
        return None
    rows = [{name: row[name] for name in fields} for row in rows]
    if len({json.dumps(row, default=str) for row in rows}) < len(rows):  # whether something may stand there twice is not for us to say
        return None
    return shaped([next(iter(row.values())) for row in rows] if plain else rows, shape)


class Job:
    """A call in a thread of its own, so nobody has to go on waiting for it if it never returns."""

    def __init__(self, fn, *args, then=None):
        """then: called with this job when it has ended."""
        self.value, self.error, self.then = None, None, then
        self.thread = threading.Thread(target=self._work, args=(fn, args), daemon=True)
        self.thread.start()

    def _work(self, fn, args):
        try:
            self.value = fn(*args)
        except BaseException as e:
            self.error = e
        if self.then:
            self.then(self)

    def wait(self, seconds=None):
        self.thread.join(seconds)
        if self.thread.is_alive():
            raise OutOfTime()
        return self.outcome()

    def outcome(self):
        if self.error is not None:
            raise self.error
        return self.value


def within(seconds, fn, *args):
    """Call fn, but stop waiting when the time is up, even if fn never returns."""
    return Job(fn, *args).wait(max(seconds, 0))


class Core:
    def __init__(self, model, sources, permissions, rules=(), store=None, max_chars=6000):
        self.model, self.permissions, self.store = model, permissions, store
        self.sources = {s.name: s for s in sources}
        self.rules, self.max_chars = list(rules), max_chars
        warm_up()

    def handle(self, req: Request, run_id=None) -> Result:
        """Answer a request. With the id of a run that was cut off, go on where it stopped."""
        run = Run(self, req)
        try:  # everything is on the clock: also permission questions, descriptions, checks and the store
            within(req.limits.seconds, run.work, run_id)
        except OutOfTime:
            run.time_is_up()
        return run.result


class Run:
    """One request on its way through the core. It works in a thread of its own, because a call cannot be interrupted:
    when the time is up, handle() stops waiting, and the work ends itself at the next thing it wants to do."""

    def __init__(self, core, req):
        self.core, self.req, self.limits = core, req, req.limits
        self.budget = Budget(req.limits, lambda dollars, settle: self.tell("spend", dollars, self.budget.seconds(), settle))
        self.attempt = None  # at a stored run
        self.result, self.ending = None, threading.Lock()
        self.steps, self.items, self.known, self.log = [], 0, {}, []
        self.model_calls, self.bad = 0, 0
        self.granted = []  # what the descriptions of the sources showed because this person may see it
        self.standing, self.questioned = None, False  # an answer that was sent back because of a doubt, and whether a code was
        self.held = None  # rows that were to be handed out, but are shown to the model first, because a rule names something in them
        self.had, self.repeats = {}, 0  # what was fetched before, and how many turns in a row asked only for that
        self.failures, self.failed_in = Counter(), {}  # turns in a row that failed, and the last one of them, by source

    # --- beginning and end ---

    def open(self, run_id):
        if not self.core.store:
            return
        try:
            self.attempt = self.core.store.open(run_id, self.req)
        except Exception:
            if run_id:  # without the store nobody knows what was done, and whose run it is
                raise
            logger.exception("the store failed; this run goes on without it")
            return
        self.budget.go_on_from(self.attempt.spent, self.attempt.seconds)

    def work(self, run_id):
        self.open(run_id)
        try:
            self.prepare()
            while not self.result:
                self.step()
        except Stop as e:
            self.finish(*e.args)
        except BadForm as e:
            self.finish("invalid", str(e))
        self.tell("close", self.result)

    def time_is_up(self):
        if self.finish("limit", f"stopped after {self.limits.seconds} seconds"):
            try:
                within(.05, self.tell, "close", self.result)  # a slow store finishes this on its own
            except OutOfTime:
                pass

    def finish(self, status, reason="", output=None, evidence=()):
        """The first ending counts: work that comes back after the time was up cannot change what was handed out."""
        with self.ending:
            if self.result:
                return False
            if self.standing and status not in ("answered", "refused"):  # the doubt alone is no reason to lose the answer
                status, reason, (output, evidence) = "answered", "", self.standing
            self.result = Result(status, output, reason, list(evidence), list(self.steps), self.model_calls, round(self.budget.spent, 9),
                                 round(self.budget.seconds(), 3), self.attempt and self.attempt.run_id, self.req.caller)
            return True

    def tell(self, what, *args):
        """Tell the store. A store that fails costs nobody an answer: the run goes on, but cannot be resumed."""
        if self.attempt:
            try:
                return getattr(self.attempt, what)(*args)
            except Stop:
                raise
            except Exception:
                logger.exception("the store failed; this run goes on without it")
                self.attempt = None
                if self.result:
                    self.result.run_id = None

    # --- steps ---

    def allow(self, action, resource):
        return self.core.permissions.allowed(self.req.caller, action, resource)

    def prepare(self):
        core, req = self.core, self.req
        if req.schema is not None:
            check_form(req.schema)

        def show(action, resource):
            if may := self.allow(action, resource):
                self.granted.append([action, resource])
            return may

        self.usable = {n: s for n, s in core.sources.items() if show("use", {"type": "source", "id": n})}
        rules = {f"r{i}": rule for i, rule in enumerate(core.rules, 1)}
        self.known = {i: {"id": i, "ref": "rule", "digest": _digest(rule), "text": rule} for i, rule in rules.items()}
        self.system = system_text({n: s.describe(req.caller, show) for n, s in self.usable.items()}, rules)
        self.log = opening(req, today())
        for step in self.attempt.steps if self.attempt else ():
            if not self.still_holds(step):
                self.tell("forget_after", len(self.steps))  # what came later was decided with this in view, so it goes too
                break
            self.remember(step)
        if all(step.get("ahead") for step in self.steps):
            self.look_first()

    def look_first(self):
        """Fetch what the sources can find for the request by themselves, such as the documents that share its words. That
        takes thousandths of a second, and a turn of the model that would only ask for it takes seconds. The sources share
        half of the steps, the rest is for the model. What is not there in time is left out."""
        question = "\n".join([*(asked for asked, _ in (self.req.earlier or ())[-1:]), self.req.question])[-LONGEST_LOOK:]
        until = time.monotonic() + LOOK_SECONDS
        looks = {name: [] for name, source in self.usable.items() if hasattr(source, "first_look")}
        jobs, left = [], self.limits.steps // 2
        for n, (name, found) in enumerate(looks.items()):
            most = -(-left // (len(looks) - n))  # an equal share of what is left, rounded up
            jobs, left = [*jobs, (name, Job(self.look_into, name, question, most, found))], left - most
        for name, job in jobs:
            try:
                job.wait(max(until - time.monotonic(), 0))
            except Exception as e:  # it is only a help: the model can still ask
                logger.warning("source %s could not look ahead: %s: %s", name, type(e).__name__, e)
        for step in [step for found in looks.values() for step in list(found)]:
            if step["kind"] == "problem":
                logger.warning("source %s could not look ahead: %s", step["basis"]["source"], step["problem"])
            elif any(item["rows"] != [] for item in step["items"]):
                self.record(step | {"ahead": True})

    def look_into(self, name, question, most, found):
        """One after another, so that a request does not need more connections to a source than it would without this."""
        for text in list(self.usable[name].first_look(self.req.caller, question, self.allow))[:most]:
            if (name, text) not in self.had:
                found.append(self.fetch(name, text))

    def step(self):
        last = len(self.steps) >= self.limits.steps  # one more turn, but only to make something of what was found
        stopped = f"stopped after {self.limits.steps} steps"
        if last and not self.steps:  # nothing to make something of
            raise Stop("limit", stopped)
        act = self.next_action(may_fetch=not last and self.repeats < 2)
        kind = act.get("action") if isinstance(act, dict) else None
        if last and kind not in ("answer", "refuse"):
            raise Stop("limit", stopped)
        if kind == "fetch" and (act.get("fetches") or "source" in act):
            self.standing = self.standing if self.req.repeatable else None
            return self.fetch_all(act.get("fetches"), act)
        # Small models sometimes "answer" with an empty text and say in the reason that they found nothing.
        if kind == "refuse" or kind == "answer" and not self.req.schema and not act.get("output") and act.get("reason"):
            raise Stop("refused", str(act.get("reason") or "")[:1000])
        status, problem = self.judge(act) if kind == "answer" else ("invalid", "that was not a complete fetch, answer or refuse action")
        may_ask_again = not last and self.bad < self.limits.corrections
        if not problem:
            answer = act["output"], [self.known[c] for c in dict.fromkeys(act["evidence"])]
            problem = self.doubt(act["output"]) if may_ask_again else None
            if not problem:
                return self.finish("answered", output=answer[0], evidence=answer[1])
            self.standing = answer
        if not may_ask_again:
            raise Stop(status, problem)
        tried = json.dumps(act, default=str, ensure_ascii=False)
        self.record({"kind": "problem", "tried": tried[:1500], "problem": problem[:800], "basis": None})

    def next_action(self, may_fetch):
        model = self.core.model
        form = action_schema(self.req.schema, self.offered(), may_fetch)
        transcript = "\n\n".join(self.log) + "\n\nYour next action:"
        sent = [self.system, transcript.encode("utf-8", "replace").decode(), form]  # half an emoji cannot be sent
        left = self.budget.money_left()
        if not left:
            raise Stop("limit", f"stopped at the cost limit of ${self.limits.cost_usd}")
        most = self.budget.guess("model")
        if hasattr(model, "most"):
            most = min(model.most(*sent), left)
            sent.append(most)
        self.model_calls += 1
        try:
            return self.budget.pay("model", most, model.next, *sent)
        except Stop:
            raise
        except Exception as e:  # never guessed around; the details may name things the asker must not see, so they go to the log
            logger.exception("the model failed")
            raise Stop("model_error", str(e) if isinstance(e, ModelError) else "the model did not reply") from e

    def judge(self, act):
        """(status, problem). An answer without a problem is delivered. The evidence check makes an answer traceable, not
        true: a rule counts as evidence, because "what is our discount rule?" needs nothing else. Its text is handed out."""
        if problem := misfit(act.get("output"), self.req.schema):
            return "invalid", problem
        cited = act.get("evidence")
        if not isinstance(cited, list) or not cited or any(not isinstance(c, str) or c not in self.known for c in cited):
            return "unsupported", f"every answer must cite evidence ids you actually fetched. Known ids: {sorted(self.known)}"
        return "invalid", next((p for check in self.req.checks if (p := check(act.get("output")))), None)

    def doubt(self, output):
        """A reason to send back an answer that meets every condition. If the model cannot do better, the answer still stands."""
        if problem := self.not_repeatable(output):
            return problem
        if not self.questioned and (code := self.unknown_code(output)):
            self.questioned = True
            return (f"{code!r} occurs nowhere in what you have read. If you copied it, copy it again. "
                    "If you put it together on purpose, repeat your answer.")
        return None

    def not_repeatable(self, output):
        """Why an answer that is to be saved cannot be repeated without a model, or None."""
        if self.req.repeatable:
            try:
                origin(self.steps, output, self.req.caller, today())
            except ValueError as e:
                return f"{e}. Fetch again in a way that can be repeated, then answer with those rows."
        return None

    def unknown_code(self, output):
        """An article number or the like in the answer that the model has read nowhere: it may have slipped while copying."""
        codes = [t for t in _texts(output) if re.fullmatch(r"(?=.*\d)(?=.*[^\W\d])\S{4,}", t) and not re.match(r"\d{4}-\d\d-\d\d", t)]
        read = _bare("\n".join([self.system, str(self.req.schema), *self.log])) if codes else ""
        return next((c for c in codes[:200] if _bare(c) not in read), None)

    def fetch_all(self, wanted, act):
        """Everything new that the model asked for in one turn, side by side. Each result is kept as soon as it is there, so
        neither a crash nor a slower neighbour can lose one that is finished and paid."""
        if not isinstance(wanted, list) or not wanted:  # a model that is not held to the form may name a single one directly
            wanted = [act]
        wanted = [w if isinstance(w, dict) else {} for w in wanted]
        asked = list(dict.fromkeys((str(w.get("source", "")), str(w.get("input", ""))) for w in wanted))
        new = [a for a in asked if a not in self.had]
        if act.get("final") is True and self.held and asked == [self.held[0]]:  # it has seen these rows now and confirms them
            self.hand_out(*self.held[1:], act.get("evidence"))
            if self.result:
                return None
        if not new:
            return self.record(self.already_there(asked))
        turn, stop, done = len(self.steps), None, queue.SimpleQueue()
        now = new[:min(AT_ONCE, int(self.limits.steps) - turn)]
        for name, text in now:
            self.show_progress(name, text)
            Job(self.fetch, name, text, then=done.put)
        for waiting in reversed(range(len(now))):
            try:
                step = done.get().outcome() | {"turn": turn}
            except Stop as e:  # what the others find is still worth keeping
                stop = stop or e
            else:
                self.record(step if waiting else step | {"left_out": len(new) - len(now)})
        if stop:
            raise stop
        if act.get("final") is True and len(asked) == 1:  # one of several can be half of a list
            self.hand_out(self.steps[-1], f"e{self.items}", act.get("evidence"))
        return None

    def show_progress(self, name, text):
        """Only for show, so a channel that has gone away or fails must not stop the run."""
        if self.req.notice and name in self.usable:
            try:
                self.req.notice({"source": name, "input": text})
            except Exception:
                logger.exception("the progress of a request could not be shown")

    def offered(self):
        """The sources to choose from. One that keeps failing takes a break until another has brought something, because
        small models can send the same faulty query until their steps run out."""
        return [n for n in self.usable if self.failures[n] < PATIENCE] or list(self.usable)

    def already_there(self, asked):
        """Small models in particular can ask for the same thing until their steps run out. If a turn brings nothing new, the
        model is told where it has that already. After the second time in a row, the next turn does not offer to fetch."""
        name, text = asked[0]
        return {"kind": "problem", "tried": f"fetch {name}: {text}"[:1500], "repeats": True,
                "problem": f"You already have this: {', '.join(self.had[a] for a in asked)}. Answer from what you have, or refuse.",
                "basis": {"source": name, "input": text, "asked": [], "looked": False, "outcome": ""}}

    def hand_out(self, step, cited, used):
        """The model said beforehand that these rows will be the answer. That saves a call, and no number can be copied
        wrongly. With any doubt the model looks at the result as usual: nothing found, or a zero, can also mean that a
        name was spelled differently or that rows are hidden from this person.
        cited: the id of the result. used: the evidence that the model says its fetch rests on."""
        items = step.get("items", ())
        if len(items) != 1 or items[0]["cut"] or items[0]["rows"] is None:
            return
        rows = items[0]["rows"]
        output = as_form(rows, self.req.schema)
        if output is None and rows:
            return
        if not tells(output):
            self.log.append(EMPTY)
            return
        # A zero in a column that is left out counts as well: the first of all customers who bought nothing did not buy the most.
        if not tells(rows) or self.not_repeatable(output) or self.judge({"output": output, "evidence": [cited]})[1]:
            return
        if not self.held and (named := self.in_a_rule(output)):  # once is enough, because the right value can be named there as well
            self.held = (step["source"], step["input"]), step, cited
            self.log.append(NAMED.format(json.dumps(named, ensure_ascii=False)))
        else:
            also = [e for e in used if isinstance(e, str) and e in self.known] if isinstance(used, list) else []
            self.finish("answered", output=output, evidence=[self.known[c] for c in dict.fromkeys([cited, *also])])

    def in_a_rule(self, output):
        """A text of the answer that a rule names, as in "write N for north", or in which something occurs that a rule has in
        quotes, as in "leave out names with 'TEST'". The model has not seen yet that it is there."""
        plain = lambda text: f" {' '.join(re.findall(r'\w+', text.casefold()))} "
        rules = " ".join(self.core.rules)
        quoted = [plain(q).rstrip() for q in re.findall(r"""['"‘“](\w[^'"‘’“”]{2,60})['"’”]""", rules)]
        rules = plain(rules)
        for text in _texts(output):
            words = plain(text)
            if words.strip() and (words in rules or any(q in words for q in quoted)):
                return text[:60]
        return None

    def fetch(self, name, text):
        """Look into a source. Returns a step to remember, together with what its outcome rests on."""
        source, asked, looked = self.usable.get(name), [], []

        def allow(action, resource):
            if yes := self.allow(action, resource):
                asked.append([action, resource])
            return yes

        def read():
            items = source.fetch(caller, text, allow)
            return items, sum(i.cost for i in items)

        caller = _Watched(self.req.caller, looked)
        try:
            if source is None:
                raise SourceError(f"no source called {name!r}; use one of {list(self.usable)}")
            most = source.most(caller, text) if hasattr(source, "most") else None
            most = self.budget.guess(name) if most is None else most
            items = [asdict(i) for i in self.budget.pay(name, most, read)]
            step, outcome = {"kind": "fetched", "source": name, "input": text, "items": items}, [[i["ref"], i["content"]] for i in items]
        except Stop:
            raise
        except Exception as e:
            if isinstance(e, SourceError):
                problem = str(e)[:800]
            else:  # details go to the log, because they may name things the caller must not see
                logger.exception("source %s failed", name)
                problem = "this source failed; try another way or refuse"
            step, outcome = {"kind": "problem", "tried": f"fetch {name}: {text}"[:1500], "problem": problem}, problem
        return {**step, "basis": {"source": name, "input": text, "asked": asked, "looked": bool(looked) or source is None,
                                  "outcome": _digest(json.dumps(outcome))}}

    def still_holds(self, step):
        """Whether a step from before a crash would come out the same for this person today, because access may have been
        lost since. If the source looked at who is asking, only the source can tell, so it is read again: this is how
        databases and web services guard their own data. If not, the permissions it asked about decide."""
        basis = step["basis"]
        if not all(self.allow(*question) for question in step.get("described", ())):
            return False
        if basis is None:  # a reply of the model that could not be used: it rests on the steps before it
            return True
        if basis["looked"]:
            return self.fetch(basis["source"], basis["input"])["basis"]["outcome"] == basis["outcome"]
        return basis["source"] in self.usable and all(self.allow(*question) for question in basis["asked"])

    def remember(self, step):
        """Add a finished step to the run. Used both live and when resuming."""
        self.steps.append(step)
        self.bad += step["basis"] is None
        self.repeats = self.repeats + 1 if step.get("repeats") else 0
        if step["kind"] == "problem":
            self.log.append(f"YOU tried: {step['tried']}\nPROBLEM: {step['problem']}")
            if "turn" in step and self.failed_in.get(name := step["basis"]["source"]) != step["turn"]:
                self.failures[name] += 1
                self.failed_in[name] = step["turn"]
            self.say_what_is_missing(step)
            return
        self.failures.clear()
        results = []
        for fields in step["items"]:
            item, self.items = Item(**fields), self.items + 1
            if step.get("ahead") and len(item.ref) > 100:  # the model did not write this query, so it needs no more than its beginning
                item.ref = item.ref[:100] + "…"
            self.known[f"e{self.items}"] = {"id": f"e{self.items}", "ref": item.ref, "digest": item.digest}
            results.append(f"[e{self.items}] {item.ref}\n{shown(item, self.core.max_chars)}")
        ids = [f"e{self.items - n}" for n in reversed(range(len(step["items"])))]
        self.had[step["source"], step["input"]] = ", ".join(ids) or f"nothing was found for {step['input'][:200]!r}"
        did = f"FOUND FOR YOU in {step['source']}" if step.get("ahead") else f"YOU fetched {step['source']}: {step['input']}\nRESULT"
        self.log.append(f"{did}\n" + ("\n\n".join(results) or "(nothing found)"))
        self.say_what_is_missing(step)

    def say_what_is_missing(self, step):
        if step.get("left_out"):
            self.log.append(f"({step['left_out']} more fetches of that turn were not done. Ask again for what you still need.)")

    def record(self, step):
        """The first step of every attempt also notes what the descriptions had shown. The model can have used any of it since,
        such as the title of a document in a search, so nothing from then on may be shown again once that is out of bounds."""
        if self.granted:
            step, self.granted = step | {"described": self.granted}, []
        self.remember(step)
        self.tell("add", len(self.steps), step, self.budget.seconds())


class _Watched(Caller):
    """The caller as a source gets it. Notes when the source looks at who is asking."""

    def __init__(self, caller, looked):
        super().__init__(caller.id, caller.claims)
        object.__setattr__(self, "_looked", looked)

    def __eq__(self, other):
        return isinstance(other, Caller) and (self.id, self.claims) == (other.id, other.claims)

    def __getattribute__(self, name):
        if name != "__class__":  # any other look may tell who it is
            object.__getattribute__(self, "_looked").append(name)
        return object.__getattribute__(self, name)
