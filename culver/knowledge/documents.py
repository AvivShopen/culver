"""Text documents, searched by words."""
from pathlib import Path

from ..core import Item
from ..prompt import label
from .folder import read_documents
from .words import Search


class Documents:
    """Text documents: {"id", "title", "text"}, or a folder of .md, .txt and .pdf files. Only documents the caller may read
    are searched."""

    def __init__(self, docs, name="documents", top=3):
        if isinstance(docs, str | Path):
            folder = Path(docs)
            if not (docs := read_documents(folder) if folder.is_dir() else []):
                raise ValueError(f"there are no texts in a folder {folder}")
        self.docs, self.name, self.top = docs, name, top
        self.search = Search()

    def describe(self, caller, allow):
        about = ("Company documents. Input: search words. The best matching documents come back in full. Those that stand under FOUND "
                 "FOR YOU were found with the words of the request. So if there are any, search again only for other words that could "
                 "stand there instead, all of them in one turn. If nothing fits then, it is not here.")
        if len(self.docs) <= 50:  # a short list tells a model what it can find here; a long one would only cost time
            titles = [label(d["title"]) for d in self.docs if allow("read", {"type": "document", "id": d["id"]})]
            about += ("\nIf a title below fits the subject of the request, read it before you answer, in the same turn as your other "
                      "fetches: the company's own terms can differ from what is usual.\nTitles: ")
            about += "; ".join(titles) or "(none that this caller may read)"
        return about

    def first_look(self, caller, question, allow):
        """Most requests hold the words of the document they need, so it can be there before the model asks for it."""
        return [question] if self.search.fits([(d["title"], d["text"]) for d in self._open(allow)], question) else []

    def _open(self, allow):
        return [d for d in self.docs if allow("read", {"type": "document", "id": d["id"]})]

    def fetch(self, caller, text, allow):
        docs = self._open(allow)
        found = [docs[i] for i in self.search.best([(d["title"], d["text"]) for d in docs], text, self.top)]
        return [Item(f"{self.name}: {d['id']} ({d['title']})", d["text"]) for d in found]
