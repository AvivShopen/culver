"""Claude, through Anthropic's official library. Needs the extra: pip install culver[claude]"""
import json
import logging
import time

from ..core import ModelError
from ._image import read_image
from ._price import Price

logger = logging.getLogger(__name__)
PICTURE = 5000  # tokens; the service shrinks a larger picture until it takes at most 4784
ABOUT_A_PICTURE = 8000  # tokens for a reply about a picture, thinking included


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
    effort: how much the model may think, from "low" to "max". Less is faster and cheaper. None leaves it to the model.
        "none" switches thinking off, which not every model accepts.
    The access key is read from ANTHROPIC_API_KEY. The model is sent the given text and nothing else."""

    def __init__(self, model, price, client=None, max_tokens=16000, timeout=120, effort=None):
        import anthropic

        self.model, self.price, self.max_tokens = model, Price(price, max_tokens), max_tokens
        self.effort = effort
        # The library would also repeat a call that took too long, and pay for it again. So _send does the repeating.
        self.client = (client or anthropic.Anthropic(timeout=timeout)).with_options(max_retries=0)
        self._strict, self._errors = anthropic.transform_schema, anthropic

    def _send(self, content, max_tokens, **options):
        if self.effort == "none":
            options["thinking"] = {"type": "disabled"}
        elif self.effort:
            options["output_config"] = {**options.get("output_config", {}), "effort": self.effort}
        for wait in (1, 3, None):
            try:
                r = self.client.messages.create(model=self.model, max_tokens=max_tokens,
                                                messages=[{"role": "user", "content": content}], **options)
                break
            except self._errors.APIStatusError as e:  # refused by the service, which costs nothing
                busy = e.status_code == 429 or e.status_code >= 500
                if busy:
                    logger.warning("the model service is busy or your account is at its limit (%s)", e.status_code)
                if wait is None or not busy:
                    raise ModelError("the model service answered with an error", cost=0.0) from e
            except self._errors.APIConnectionError as e:
                if type(e.__cause__).__name__ not in ("ConnectError", "ConnectTimeout"):  # it may have done the work
                    raise
                if wait is None:
                    raise ModelError("the model service could not be reached", cost=0.0) from e
            time.sleep(wait)
        cost = self.price.of(r.usage.input_tokens, r.usage.output_tokens)
        if r.stop_reason == "refusal":
            raise ModelError("the model declined this request for safety reasons", cost)
        text = next((b.text for b in reversed(r.content) if b.type == "text"), "")
        return text, cost, r.stop_reason

    def most(self, system, transcript, schema):
        return self.price.most(system, transcript, schema)

    def next(self, system, transcript, schema, most=None):
        """most: the dollars this call must stay under. A reply that would cost more is cut off by the service."""
        max_tokens = self.price.room(most, system, transcript, schema)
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
        return self.price.reading(question, more=PICTURE) + self.price.of(0, min(self.max_tokens, ABOUT_A_PICTURE))
