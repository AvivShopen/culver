"""Try Culver with one command and no database.

    uv run --extra claude examples/try_it.py              an invented café, seen by its owner and by a barista
    uv run --extra claude examples/try_it.py ~/my-notes   your own folder of .md and .txt files
    uv run examples/try_it.py --ollama qwen3:4b           with a model on your own machine, so nothing leaves it

With Claude, the question and the texts that match it are sent to Anthropic, and a question costs well under a cent.
"""
import argparse
import re
from pathlib import Path

import uvicorn

from culver.channels.server import make_app
from culver.core import Caller, Core
from culver.knowledge import Documents
from culver.models import Claude, OpenAICompatible
from culver.permissions import Everyone, RuleFile

LONGEST = 3000  # letters in one piece of a file, so that an answer can point to the right part of it
YES = {"type": "object", "properties": {"ready": {"type": "boolean"}}, "required": ["ready"], "additionalProperties": False}

CAFE = [
    {"id": "hours", "title": "Opening hours",
     "text": "Open Tuesday to Sunday, 8:00 to 17:00. Closed on Mondays. The kitchen stops at 15:30."},
    {"id": "allergens", "title": "Allergens",
     "text": "The carrot cake contains walnuts. The brownie contains almonds. The lemon tart has no nuts. "
             "Everything is baked in the same kitchen, so traces are possible."},
    {"id": "refunds", "title": "Refunds",
     "text": "A drink that is not right is made again for free. Unopened beans can be returned within 14 days."},
    {"id": "wages", "title": "Wages",
     "text": "A new barista earns 14.20 euros an hour, and 15.80 after six months. The shift lead earns 18.50."},
]
GRANTS = [
    {"groups": ["everyone"], "action": "use", "type": "source", "ids": ["*"]},
    {"groups": ["everyone"], "action": "read", "type": "document", "ids": ["hours", "allergens", "refunds"]},
    {"groups": ["owners"], "action": "read", "type": "document", "ids": ["wages"]},
]


def cafe(model):
    """The core, who can sign in with which key, and what to try."""
    keys = {"owner": Caller("olga", {"groups": ["owners"]}), "barista": Caller("ben", {"groups": ["staff"]})}
    tips = ['Ask "What does a new barista earn?" with the key  owner , then with the key  barista .',
            'Ask "Which cakes can I eat with a nut allergy?" with either key.']
    return Core(model, [Documents(CAFE)], RuleFile(GRANTS), ["Always give times in the 24 hour clock."]), keys, tips


def pieces(text):
    """A text in pieces of whole paragraphs. Only a paragraph that is too long by itself is cut."""
    done, piece = [], ""
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        for part in (paragraph[i:i + LONGEST] for i in range(0, len(paragraph), LONGEST)):
            if piece and len(piece) + len(part) > LONGEST:
                done.append(piece)
                piece = ""
            piece += ("\n\n" if piece else "") + part
    return [*done, piece] if piece else done


def read_folder(folder):
    """Every .md and .txt file below a folder, except hidden ones."""
    docs = []
    for path in sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".md", ".txt") and p.is_file()):
        name = path.relative_to(folder)
        if not any(part.startswith(".") for part in name.parts):
            parts = pieces(path.read_text(encoding="utf-8", errors="replace"))
            docs += [{"id": f"{name}#{n}" if len(parts) > 1 else str(name), "title": name.stem, "text": part}
                     for n, part in enumerate(parts, 1)]
    return docs


def own_folder(model, folder):
    docs = read_folder(folder)
    if not docs:
        raise SystemExit(f"no .md or .txt files in {folder}")
    tips = [f"{len(docs)} texts from {folder} are ready. The key is  me ."]
    return Core(model, [Documents(docs)], Everyone()), {"me": Caller("me")}, tips


def main():
    p = argparse.ArgumentParser(description="Try Culver on an invented café, or on a folder of your own.")
    p.add_argument("folder", nargs="?", type=Path, help="a folder with .md or .txt files")
    p.add_argument("--ollama", metavar="MODEL", help="use this model of an Ollama server on this machine instead of Claude")
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args()

    try:  # one tiny question now is better than a puzzling failure on the first real one
        if args.ollama:
            model = OpenAICompatible("http://127.0.0.1:11434", args.ollama)
        else:
            model = Claude("claude-haiku-5-5", price=(0.10, 0.50))
        model.next("Reply in JSON.", "Are you ready?", YES)
    except Exception as e:
        hint = ("Is Ollama running, and is the model there? Try: ollama pull " + args.ollama if args.ollama else
                "Sign in with `ant auth login` or set ANTHROPIC_API_KEY, and use --extra claude. See the README.")
        raise SystemExit(f"The model did not answer: {e}\n{hint}") from None

    core, keys, tips = own_folder(model, args.folder.expanduser()) if args.folder else cafe(model)
    print(f"\nOpen http://127.0.0.1:{args.port}\n", *(f"  {tip}" for tip in tips), "\nStop with Ctrl+C.\n", sep="\n")
    uvicorn.run(make_app(core, keys), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
