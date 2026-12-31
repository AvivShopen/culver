"""Pictures, read by a model that can see."""
import logging
import os

from ..core import Item, SourceError
from ..prompt import label
from .words import Search

logger = logging.getLogger(__name__)
EVERYTHING = ("Write down everything this picture shows, for somebody who cannot see it: every text and every number exactly as "
              "written, each with what it belongs to, and every value of a chart. Only what is there: no guess and no advice.")


class Images:
    """Pictures: {"id", "title", "path"}. A model that can see reads the picture for the agent.

    What it read is kept in memory until the file changes, so only the first question about a picture has to wait for it.
    read_ahead() spares that one the wait too."""

    def __init__(self, images, eyes, name="images", top=2):
        self.images, self.eyes, self.name, self.top = images, eyes, name, top
        self.known, self.search = {}, Search()  # (path, when it changed) -> everything that is in the picture

    def _open(self, allow):
        return [i for i in self.images if allow("read", {"type": "image", "id": i["id"]})]

    @staticmethod
    def _version(img):
        try:
            return img["path"], os.stat(img["path"]).st_mtime_ns
        except OSError:  # looking at it will tell what is wrong
            return img["path"], None

    def describe(self, caller, allow):
        return ("Pictures. Input: the id of one, for everything that is written or drawn in it. Only if that leaves something open: "
                "the id, then | and a question, for another look, which takes longer. Available:\n" + "\n".join(
                    f"- {i['id']}: {label(i['title'])}" for i in self._open(allow)))

    def read_ahead(self, most=100):
        """Read the first pictures before anybody asks. Returns how many are read, and the dollars it took."""
        read, spent, failed = 0, 0.0, 0
        for img in self.images[:most]:
            try:
                spent += self._everything(img)[1]
                read, failed = read + 1, 0
            except Exception as e:
                spent += getattr(e, "cost", None) or 0
                failed += 1
                logger.warning("the picture %s is only read when somebody asks for it, because that failed now: %s", img["id"], e)
                if failed == 3:  # such as a model that cannot see: the next one would fail as well
                    break
        return read, spent

    def _everything(self, img):
        version = self._version(img)
        if version in self.known:
            return self.known[version], 0.0
        self.known[version], cost = self.eyes.look(img["path"], EVERYTHING)
        return self.known[version], cost

    def first_look(self, caller, question, allow):
        """Pictures that fit the question, as far as they have been read: a look now would only make everybody wait."""
        read = {i["id"]: (i["title"], self.known[v]) for i in self._open(allow) if (v := self._version(i)) in self.known}
        texts = list(read.values())
        return [list(read)[n] for n in self.search.best(texts, question, self.top)] if self.search.fits(texts, question) else []

    def most(self, caller, text):
        """The most that one look can cost, or None if the model cannot say. The same whether or not the picture has been read,
        because that would tell somebody who may not see it that it is there."""
        question = text.partition("|")[2].strip()
        return self.eyes.most_to_look(question or EVERYTHING) if hasattr(self.eyes, "most_to_look") else None

    def fetch(self, caller, text, allow):
        iid, _, question = (p.strip() for p in text.partition("|"))
        img = next((i for i in self._open(allow) if i["id"] == iid), None)
        if not img:
            raise SourceError("no such picture")
        answer, cost = self.eyes.look(img["path"], question) if question else self._everything(img)
        return [Item(f"{self.name}: {iid}", answer, cost=cost)]
