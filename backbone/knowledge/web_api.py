"""Read-only web services."""
import re
import string
from urllib.parse import quote

import httpx

from ..core import Item, SourceError

PLAIN = string.punctuation.replace("%", "")  # besides letters and digits, what a user id may hold without being rewritten


class WebAPI:
    """Read-only calls to one web service. The caller's identity is passed on with each call.

    It is sent in the header X-On-Behalf-Of. Headers only carry plain letters, so anything else in the id, such
    as an accent or a space, is sent the way web addresses write it: "josé" arrives as "jos%C3%A9". The service
    has to decode it. Two different ids never look the same.
    """

    def __init__(self, base_url, endpoints, name="api", headers=None, max_bytes=20_000):
        self.base, self.endpoints, self.name, self.max_bytes = base_url.rstrip("/"), endpoints, name, max_bytes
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
        body = b""
        try:
            with self.http.stream("GET", self.base + path, headers={"X-On-Behalf-Of": quote(caller.id, safe=PLAIN)}) as r:
                for part in r.iter_bytes():
                    body += part
                    if len(body) > self.max_bytes:  # stop here instead of loading a huge reply
                        break
        except httpx.HTTPError as e:
            raise SourceError(f"the service did not respond: {type(e).__name__}") from None
        reply = body[:self.max_bytes].decode(r.encoding or "utf-8", "replace")
        if r.status_code != 200:
            raise SourceError(f"the service answered {r.status_code}: {reply[:200]}")
        cut = len(body) > self.max_bytes
        return [Item(f"{self.name}: {path}", reply + ("\n(the rest of this reply was left out)" if cut else ""), cut=cut)]
