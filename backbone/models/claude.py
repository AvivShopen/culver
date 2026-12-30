"""Claude, through Anthropic's official library. Needs the extra: pip install backbone[claude]"""
import json
import time

from ..budget import Stop
from ..core import ModelError
from ._image import read_image

HIDDEN = 2000  # tokens the service adds to a request on its own, such as instructions about the form of the reply; a generous guess
PICTURE = 5000  # tokens; the service shrinks a larger picture until it takes at most 4784
ABOUT_A_PICTURE = 8000  # tokens for a reply about a picture, thinking included
SHORTEST = 1000  # tokens; thinking counts too, so a reply that may be no longer than this is most likely cut off


def _enforceable(form):
    """Whether the service can hold a reply to this form. An object with open fields would come back empty,
    and a field that allows anything would become text, both without an error. Such a form is described
    to the model instead, and the core checks the answer as always."""
    if isinstance(form, list):
        return all(map(_enforceable, form))
    if not isinstance(form, dict):
        return True
    open_object = form.get("type") == "object" and (not form.get("properties") or form.get("additionalProperties"))
    return bool(form) and not open_object and all(_enforceable(v) for v in form.values() if isinstance(v, dict | list))


class Claude:
    """price: dollars per million tokens, as (input, output). The cost limit of a request relies on it, so if long requests
    cost more per token, give that higher price.
    The access key is read from ANTHROPIC_API_KEY. The model is sent the given text and nothing else."""

    def __init__(self, model, price, client=None, max_tokens=16000, timeout=120):
        import anthropic

        self.model, self.price, self.max_tokens = model, price, max_tokens
        # The library would also repeat a call that took too long, and pay for it again. So _send does the repeating.
        self.client = (client or anthropic.Anthropic(timeout=timeout)).with_options(max_retries=0)
        self._strict, self._errors = anthropic.transform_schema, anthropic

    def _send(self, content, max_tokens, **options):
        for wait in (1, 3, None):
            try:
                r = self.client.messages.create(model=self.model, max_tokens=max_tokens,
                                                messages=[{"role": "user", "content": content}], **options)
                break
            except self._errors.APIStatusError as e:  # refused by the service, which costs nothing
                if wait is None or not (e.status_code == 429 or e.status_code >= 500):
                    raise ModelError("the model service answered with an error", cost=0.0) from e
            except self._errors.APIConnectionError as e:
                if type(e.__cause__).__name__ not in ("ConnectError", "ConnectTimeout"):  # it may have done the work
                    raise
                if wait is None:
                    raise ModelError("the model service could not be reached", cost=0.0) from e
            time.sleep(wait)
        cost = (r.usage.input_tokens * self.price[0] + r.usage.output_tokens * self.price[1]) / 1e6
        if r.stop_reason == "refusal":
            raise ModelError("the model declined this request for safety reasons", cost)
        text = next((b.text for b in reversed(r.content) if b.type == "text"), "")
        return text, cost, r.stop_reason

    def _reading(self, system, transcript, schema):
        """The most that sending this can cost. Counted as one token per byte: far too many, but never too few.
        The form counts twice, because the service may describe it to the model in its own words."""
        text = system + transcript + json.dumps(schema) * 2
        return (len(text.encode("utf-8", "replace")) + HIDDEN) * self.price[0] / 1e6

    def most(self, system, transcript, schema):
        return self._reading(system, transcript, schema) + self.max_tokens * self.price[1] / 1e6

    def next(self, system, transcript, schema, most=None):
        """most: the dollars this call must stay under. A reply that would cost more is cut off by the service."""
        max_tokens = self.max_tokens
        if most is not None and self.price[1]:
            max_tokens = min(max_tokens, int((most - self._reading(system, transcript, schema)) * 1e6 / self.price[1]))
            if max_tokens < min(SHORTEST, self.max_tokens):
                raise Stop("limit", f"stopped at the cost limit: the ${most:.4f} that is left may not pay for another reply of the model")
        if _enforceable(schema):
            options = {"system": system, "output_config": {"format": {"type": "json_schema", "schema": self._strict(schema)}}}
        else:
            options = {"system": f"{system}\nReply with one JSON object of this form and nothing else:\n{json.dumps(schema)}"}
        text, cost, stopped = self._send(transcript, max_tokens, **options)
        try:
            if stopped != "end_turn":
                raise ValueError(stopped)
            return json.loads(text), cost
        except ValueError:  # cut off or malformed: the core sends it back as a bad reply
            return {"unreadable": text[:300]}, cost

    def look(self, path, question):
        kind, data = read_image(path)
        text, cost, stopped = self._send([{"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}},
                                          {"type": "text", "text": question}], min(self.max_tokens, ABOUT_A_PICTURE))
        if stopped != "end_turn":  # half a description would look like a whole one
            raise ModelError("the description of the picture was cut off", cost)
        return text, cost

    def most_to_look(self, question):
        reading = len(question.encode("utf-8", "replace")) + PICTURE + HIDDEN
        return (reading * self.price[0] + min(self.max_tokens, ABOUT_A_PICTURE) * self.price[1]) / 1e6
