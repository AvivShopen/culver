"""Any server that speaks the common chat format."""
import json

import httpx

from ._image import read_image


class OpenAICompatible:
    """Any server that speaks the common chat format: llama.cpp, vLLM, Ollama and many hosted ones."""

    def __init__(self, url, model="local", key=None, max_tokens=700, timeout=300):
        self.url, self.model, self.max_tokens = url.rstrip("/"), model, max_tokens
        self.http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {key}"} if key else {},
                                 trust_env=not url.startswith("http://127."))

    def _chat(self, messages, schema=None):
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": self.max_tokens}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        r = self.http.post(f"{self.url}/v1/chat/completions", json=body)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def next(self, system, transcript, schema):
        text = self._chat([{"role": "system", "content": system}, {"role": "user", "content": transcript}], schema)
        try:
            return json.loads(text), 0.0
        except json.JSONDecodeError:  # cut off or malformed: the core sends it back as a bad reply
            return {"unreadable": text[:300]}, 0.0

    def look(self, path, question):
        kind, data = read_image(path)
        return self._chat([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{data}"}},
            {"type": "text", "text": question}]}]), 0.0
