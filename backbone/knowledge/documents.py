"""Text documents, searched by words."""
import math
import re

from ..core import Item


def _words(t):
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", t.lower())]


class Documents:
    """Text documents: {"id", "title", "text"}. Only documents the caller may read are searched."""

    def __init__(self, docs, name="documents", top=3):
        self.docs, self.name, self.top = docs, name, top

    def describe(self, caller, allow):
        return "Company documents. Input: search words. The best matching documents come back in full."

    def fetch(self, caller, text, allow):
        docs = [d for d in self.docs if allow("read", {"type": "document", "id": d["id"]})]
        bags = [_words(d["title"] + " " + d["title"] + " " + d["text"]) for d in docs]
        avg = sum(map(len, bags)) / len(bags) if bags else 1
        scored = []
        for d, bag in zip(docs, bags, strict=True):
            s = 0.0
            for w in set(_words(text)):
                n, f = sum(w in b for b in bags), bag.count(w)
                if f:
                    s += math.log(1 + (len(bags) - n + .5) / (n + .5)) * f * 2.5 / (f + 1.5 * (.25 + .75 * len(bag) / avg))
            if s > 0:
                scored.append((s, d))
        best = sorted(scored, key=lambda x: -x[0])[:self.top]
        return [Item(f"{self.name}: {d['id']} ({d['title']})", d["text"]) for _, d in best]
