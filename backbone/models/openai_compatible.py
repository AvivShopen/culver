"""Any server that speaks the common chat format."""
import json

import httpx

from ..core import ModelError
from ..prompt import one_form_per_action
from ._image import read_image
from ._price import Price


class OpenAICompatible:
    """Any server that speaks the common chat format: llama.cpp, vLLM, Ollama and many hosted ones.

    price: dollars per million tokens, as (input, output). The cost limit of a request relies on it, so it must be given
    for a server that needs a key. A server of your own that costs nothing per token needs none.
    alternatives: give the server one form for each action, which keeps small models from sending half an action. On for
    a server of your own, off for one with a key, because some hosted services refuse such forms."""

    def __init__(self, url, model="local", key=None, max_tokens=700, timeout=300, price=None, alternatives=None):
        if key and price is None:
            raise ValueError("give the price of this model, as dollars per million tokens (input, output), or (0, 0) if it is free; "
                             "without it no cost limit can work")
        self.url, self.model, self.max_tokens = url.rstrip("/"), model, max_tokens
        self.alternatives = not key if alternatives is None else alternatives
        self.price = Price(price or (0.0, 0.0), max_tokens)
        self.http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {key}"} if key else {},
                                 trust_env=not url.startswith("http://127."))

    def _chat(self, messages, max_tokens, schema=None):
        """The reply, its cost, and whether it was cut off."""
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        try:
            r = self.http.post(f"{self.url}/v1/chat/completions", json=body)
            r.raise_for_status()
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ModelError("the model service could not be reached", cost=0.0) from e
        except httpx.HTTPStatusError as e:  # refused by the service, which costs nothing
            raise ModelError("the model service answered with an error", cost=0.0) from e
        except httpx.HTTPError as e:  # it may have done the work, so this counts at the most it can cost
            raise ModelError("the model service did not finish its reply") from e
        reply = r.json()
        usage = reply.get("usage") or {}
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            cost = self.price.of(usage["prompt_tokens"], usage["completion_tokens"])
        else:  # it does not say, so count too much rather than too little
            cost = self.price.reading(json.dumps(body)) + self.price.of(0, max_tokens)
        choice = reply["choices"][0]
        return choice["message"]["content"] or "", cost, choice.get("finish_reason") == "length"

    def most(self, system, transcript, schema):
        return self.price.most(system, transcript, self._form(schema))

    def _form(self, schema):
        return one_form_per_action(schema) if self.alternatives and "fetches" in schema.get("properties", ()) else schema

    def next(self, system, transcript, schema, most=None):
        """most: the dollars this call must stay under. A reply that would cost more is cut off by the server."""
        schema = self._form(schema)
        max_tokens = self.price.room(most, system, transcript, schema)
        text, cost, _ = self._chat([{"role": "system", "content": system}, {"role": "user", "content": transcript}], max_tokens, schema)
        try:
            return json.loads(text), cost
        except json.JSONDecodeError:  # cut off or malformed: the core sends it back as a bad reply
            return {"unreadable": text[:300]}, cost

    def look(self, path, question):
        kind, data = read_image(path)
        text, cost, cut_off = self._chat([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{data}"}},
            {"type": "text", "text": question}]}], self.max_tokens)
        if cut_off:  # half a description would look like a whole one
            raise ModelError("the description of the picture was cut off", cost)
        return text, cost
