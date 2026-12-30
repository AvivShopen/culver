"""Claude, through Anthropic's official library. Needs the extra: pip install backbone[claude]"""
import json

from ._image import read_image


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
    """price: dollars per million tokens, as (input, output). The cost limit of a request relies on it.
    The access key is read from ANTHROPIC_API_KEY. The model is sent the given text and nothing else."""

    def __init__(self, model, price, client=None, max_tokens=16000, timeout=120):
        import anthropic

        self.model, self.price, self.max_tokens = model, price, max_tokens
        self.client = client or anthropic.Anthropic(timeout=timeout)
        self._strict = anthropic.transform_schema

    def _send(self, content, **options):
        r = self.client.messages.create(model=self.model, max_tokens=self.max_tokens,
                                        messages=[{"role": "user", "content": content}], **options)
        if r.stop_reason == "refusal":
            raise RuntimeError("the model declined this request for safety reasons")
        text = next((b.text for b in reversed(r.content) if b.type == "text"), "")
        cost = (r.usage.input_tokens * self.price[0] + r.usage.output_tokens * self.price[1]) / 1e6
        return text, cost, r.stop_reason

    def next(self, system, transcript, schema):
        if _enforceable(schema):
            options = {"system": system, "output_config": {"format": {"type": "json_schema", "schema": self._strict(schema)}}}
        else:
            options = {"system": f"{system}\nReply with one JSON object of this form and nothing else:\n{json.dumps(schema)}"}
        text, cost, stopped = self._send(transcript, **options)
        try:
            if stopped != "end_turn":
                raise ValueError(stopped)
            return json.loads(text), cost
        except ValueError:  # cut off or malformed: the core sends it back as a bad reply
            return {"unreadable": text[:300]}, cost

    def look(self, path, question):
        kind, data = read_image(path)
        text, cost, _ = self._send([{"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}},
                                    {"type": "text", "text": question}])
        return text, cost
