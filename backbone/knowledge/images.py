"""Pictures, read by a model that can see."""
from ..core import Item, SourceError
from ..prompt import label


class Images:
    """Pictures: {"id", "title", "path"}. A model that can see reads the picture for the agent."""

    def __init__(self, images, eyes, name="images"):
        self.images, self.eyes, self.name = images, eyes, name

    def _open(self, allow):
        return [i for i in self.images if allow("read", {"type": "image", "id": i["id"]})]

    def describe(self, caller, allow):
        return "Pictures. Input: the id, then | and everything you want to know. Available:\n" + "\n".join(
            f"- {i['id']}: {label(i['title'])}" for i in self._open(allow))

    def most(self, caller, text):
        """The most that one look can cost, or None if the model cannot say."""
        return self.eyes.most_to_look(text) if hasattr(self.eyes, "most_to_look") else None

    def fetch(self, caller, text, allow):
        iid, _, question = (p.strip() for p in text.partition("|"))
        img = next((i for i in self._open(allow) if i["id"] == iid), None)
        if not img:
            raise SourceError("no such picture")
        answer, cost = self.eyes.look(img["path"], question or "What does this show? List all text and numbers.")
        return [Item(f"{self.name}: {iid}", answer, cost=cost)]
