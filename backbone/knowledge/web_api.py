"""Read-only web services."""
import re

import httpx

from ..core import Item, SourceError


class WebAPI:
    """Read-only calls to one web service. The caller's identity is passed on with each call."""

    def __init__(self, base_url, endpoints, name="api", headers=None):
        self.base, self.endpoints, self.name = base_url.rstrip("/"), endpoints, name
        self.http = httpx.Client(timeout=10, follow_redirects=False, headers=headers or {},
                                 trust_env=not base_url.startswith("http://127."))

    def _open(self, allow):
        return [e for e in self.endpoints if allow("read", {"type": "api", "id": e["id"]})]

    def describe(self, caller, allow):
        return "A web service. Input: a path such as /things/42 . Available paths:\n" + "\n".join(
            f"- {e['path']}: {e['about']}" for e in self._open(allow))

    def fetch(self, caller, text, allow):
        path = text.strip().removeprefix("GET ").strip()
        ok = any(re.fullmatch(re.sub(r"\\\{\w+\\\}", r"[A-Za-z0-9_-]+", re.escape(e["path"])), path) for e in self._open(allow))
        if not ok:
            raise SourceError("that path is not available")
        try:
            r = self.http.get(self.base + path, headers={"X-On-Behalf-Of": caller.id})
        except httpx.HTTPError as e:
            raise SourceError(f"the service did not respond: {type(e).__name__}") from None
        if r.status_code != 200:
            raise SourceError(f"the service answered {r.status_code}: {r.text[:200]}")
        return [Item(f"{self.name}: {path}", r.text[:20000])]
