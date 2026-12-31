"""Text documents, searched by words."""
import math
import re
import unicodedata
from collections import Counter

from ..core import Item
from ..prompt import label

# Thai, Lao, Burmese, Khmer, Japanese and Chinese put no space between words, and Korean glues endings to them.
UNSPACED = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3\uf900-\ufaff\U00020000-\U0003ffff"
WORD = re.compile(rf"[{UNSPACED}]+|[^\W_{UNSPACED}]+")


def _words(text):
    """The parts of a text that can be searched for, in the same form for a document and for a question."""
    if not text.isascii():  # leave out accents and other marks, so "cafe" finds "café"; NFKC joins Korean letters again
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.category(c).startswith("M"))
        text = unicodedata.normalize("NFKC", text)
    found = []
    for w in WORD.findall(text.casefold()):
        if re.match(f"[{UNSPACED}]", w):  # without spaces, single characters and pairs of them stand in for words
            found += [*w, *(w[i:i + 2] for i in range(len(w) - 1))]
        elif "\u0400" <= w[0] <= "\u04ff":  # Russian and its relatives change the end of a word all the time
            found.append(w[:5])
        else:
            found.append(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return found


class Documents:
    """Text documents: {"id", "title", "text"}. Only documents the caller may read are searched."""

    def __init__(self, docs, name="documents", top=3):
        self.docs, self.name, self.top = docs, name, top
        self.counted = {}  # the words of each document, so that they are counted only once

    def describe(self, caller, allow):
        about = "Company documents. Input: search words. The best matching documents come back in full."
        if len(self.docs) <= 50:  # a short list tells a model what it can find here; a long one would only cost time
            titles = [label(d["title"]) for d in self.docs if allow("read", {"type": "document", "id": d["id"]})]
            about += ("\nIf a title below fits the subject of the request, read it before you answer, in the same turn as your other "
                      "fetches: the company's own terms can differ from what is usual.\nTitles: ")
            about += "; ".join(titles) or "(none that this caller may read)"
        return about

    def _count(self, title, text):
        if (title, text) not in self.counted:
            self.counted[title, text] = Counter(_words(f"{title} {title} {text}"))
        return self.counted[title, text]

    def fetch(self, caller, text, allow):
        docs = [d for d in self.docs if allow("read", {"type": "document", "id": d["id"]})]
        bags = [self._count(d["title"], d["text"]) for d in docs]
        avg = sum(b.total() for b in bags) / len(bags) if bags else 1
        scored = []
        for d, bag in zip(docs, bags, strict=True):
            s = 0.0
            for w in set(_words(text)):
                n, f = sum(w in b for b in bags), bag[w]
                if f:
                    s += math.log(1 + (len(bags) - n + .5) / (n + .5)) * f * 2.5 / (f + 1.5 * (.25 + .75 * bag.total() / avg))
            if s > 0:
                scored.append((s, d))
        best = sorted(scored, key=lambda x: -x[0])[:self.top]
        return [Item(f"{self.name}: {d['id']} ({d['title']})", d["text"]) for _, d in best]
