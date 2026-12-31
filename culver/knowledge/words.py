"""Finding texts by the words they share with a question."""
import math
import re
import unicodedata
from collections import Counter

# Thai, Lao, Burmese, Khmer, Japanese and Chinese put no space between words, and Korean glues endings to them.
UNSPACED = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3\uf900-\ufaff\U00020000-\U0003ffff"
WORD = re.compile(rf"[{UNSPACED}]+|[^\W_{UNSPACED}]+")


def words(text):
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


class Search:
    """Remembers the words of each text, so that they are counted only once."""

    def __init__(self):
        self.counted = {}

    def _count(self, title, text):
        if (title, text) not in self.counted:
            self.counted[title, text] = Counter(words(f"{title} {title} {text}"))
        return self.counted[title, text]

    def fits(self, texts, question):
        """Whether any word of a question that stands in the texts can say what it is about. Little ones, such as "of" and "the",
        cannot if many of the texts hold them. "Tax" and "PTO" can, because few texts do."""
        bags = [self._count(*t) for t in texts]
        for word in set(WORD.findall(question)):
            parts = words(word)
            many = sum(any(part in bag for part in parts) for bag in bags)
            little = word.isascii() and word.isalpha() and len(word) <= 3
            if many and not (little and many > max(1, len(bags) // 10)):
                return True
        return False

    def best(self, texts, question, top):
        """The places of the texts, given as (title, text), that fit the question best. A word that many of them hold says little."""
        bags = [self._count(*t) for t in texts]
        avg = sum(b.total() for b in bags) / len(bags) if bags else 1
        weight = {w: math.log(1 + (len(bags) - n + .5) / (n + .5)) for w in set(words(question)) if (n := sum(w in b for b in bags))}
        scores = [sum(much * bag[w] * 2.5 / (bag[w] + 1.5 * (.25 + .75 * bag.total() / avg)) for w, much in weight.items() if w in bag)
                  for bag in bags]
        return [i for i in sorted(range(len(bags)), key=lambda i: -scores[i])[:top] if scores[i] > 0]
