"""A whole setup from one settings file, culver.toml. The demo's own file explains every part: culver/demo/culver.toml."""
import os
import re
import secrets
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .core import Caller, Core
from .knowledge import Documents, Images, Postgres, SQLite, Tables, WebAPI
from .knowledge.folder import read_documents, read_pictures, read_tables
from .models import Claude, OpenAICompatible
from .permissions import Everyone, RuleFile

FILE = "culver.toml"
CLAUDE = {"kind": "claude", "name": "claude-haiku-5-5", "price": [0.10, 0.50], "effort": "low"}
OLLAMA = "http://127.0.0.1:11434"

# What each part may hold: the fields it needs, and the ones it can have.
TOP = ({"knowledge", "people"}, {"title", "about", "examples", "rules", "model", "switch_people"})
MODELS = {"claude": ({"name", "price"}, {"effort"}), "ollama": ({"name"}, {"url"}), "server": ({"name", "url"}, {"key", "price"})}
KNOWLEDGE = {
    "documents": ({"folder"}, set()),
    "tables": ({"folder"}, {"own_rows"}),
    "pictures": ({"folder"}, set()),
    "sqlite": ({"file", "tables"}, {"own_rows"}),
    "postgres": ({"url"}, {"secret", "notes", "open_tables"}),
    "web": ({"url", "paths"}, {"headers"}),
}
OWN_ROWS = ({"column", "same_as"}, {"all_for"})
NAME = re.compile(r"\w[\w -]{0,39}")  # of a piece of knowledge


class SettingsError(ValueError):
    """Something in the settings has to be changed. The message says what."""


@dataclass
class Setup:
    core: Core
    keys: dict  # access key -> Caller
    about: dict  # what the page shows


def _check(part, where, needed, possible=frozenset()):
    """A misspelled field must not be passed over in silence: it could be the one that keeps somebody out."""
    if not isinstance(part, dict):
        raise SettingsError(f"{where} must be a group of fields")
    if missing := sorted(needed - set(part)):
        raise SettingsError(f"{where} needs: {', '.join(missing)}")
    if unknown := sorted(set(part) - needed - possible):
        raise SettingsError(f"{where} has a field that does not exist: {', '.join(unknown)}. "
                            f"Possible are: {', '.join(sorted(needed | possible))}")


def _kind(part, where, kinds, always=frozenset()):
    if not isinstance(part, dict) or part.get("kind") not in kinds:
        raise SettingsError(f"{where} needs a kind, one of: {', '.join(kinds)}")
    needed, possible = kinds[part["kind"]]
    _check(part, where, needed | always | {"kind"}, possible)


def _parts(value, where):
    if not isinstance(value, list):
        raise SettingsError(f"{where} must be a list, written as [[{where}]]")
    return value


def _texts(value, where):
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise SettingsError(f'{where} must be a list of texts, such as ["owners"]')
    return value


def _filled(value):
    """The settings with every "env:NAME" replaced by that environment variable, so no password has to stand in the file."""
    if isinstance(value, dict):
        return {k: _filled(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v) for v in value]
    if isinstance(value, str) and value.startswith("env:"):
        if not (found := os.environ.get(value[4:])):
            raise SettingsError(f"the environment variable {value[4:]} is not set, but the settings ask for it")
        return found
    return value


def make_model(part):
    _kind(part, "[model]", MODELS)
    if part["kind"] == "claude":
        try:
            return Claude(part["name"], price=tuple(part["price"]), effort=part.get("effort"))
        except ModuleNotFoundError:
            raise SettingsError("for Claude, install the extra: uv run --extra claude ... or pip install 'culver[claude]'") from None
    price = tuple(part["price"]) if "price" in part else None
    return OpenAICompatible(part.get("url", OLLAMA), part["name"], key=part.get("key"), price=price)


def _source(part, where, base, model):
    kind, name = part["kind"], part["name"]
    own = part.get("own_rows")
    own = None if own is None else (own["column"], own["same_as"])
    if "folder" in part:
        folder = base / Path(part["folder"]).expanduser()
        if not folder.is_dir():
            raise SettingsError(f"{where}: there is no folder {folder}")
        read = {"documents": read_documents, "tables": read_tables, "pictures": read_pictures}[kind]
        if not (found := read(folder)):
            raise SettingsError(f"{where}: nothing to read in {folder}")
        if kind == "documents":
            return Documents(found, name)
        if kind == "pictures":
            return Images(found, model, name)
        return Tables(found, name, own_rows=own)
    if kind == "sqlite":
        return SQLite(base / Path(part["file"]).expanduser(), _texts(part["tables"], f'"tables" of {where}'), name, own_rows=own)
    if kind == "postgres":
        return Postgres(part["url"], part.get("secret"), name, notes=part.get("notes", ""), open_tables=part.get("open_tables", ()))
    for number, path in enumerate(_parts(part["paths"], "paths"), 1):
        _check(path, f"path {number} of {where}", {"path", "about"})
    endpoints = [{"id": p["path"], **p} for p in part["paths"]]
    return WebAPI(part["url"], endpoints, name, headers=part.get("headers"))


def _people(parts):
    """access key -> Caller. Every field but the key says something about the person, and rows can be chosen by it."""
    keys = {}
    for number, part in enumerate(parts, 1):
        where = f"person {number}"
        _check(part, where, {"name", "key"}, set(part))
        if not all(isinstance(part[f], str) and part[f] for f in ("name", "key")):
            raise SettingsError(f"{where}: name and key must be texts")
        if part["key"] in keys:
            raise SettingsError(f"{where} has the same key as somebody else")
        if part["name"] in {c.id for c in keys.values()}:  # a database or a web service would take one for the other
            raise SettingsError(f"{where} has the same name as somebody else")
        _texts(part.get("groups", []), f"the groups of {part['name']}")
        keys[part["key"]] = Caller(part["name"], {k: v for k, v in part.items() if k not in ("name", "key")})
    if not keys:
        raise SettingsError("nobody can ask anything: add a person")
    return keys


def _audience(part, field, where, groups):
    """The groups that somebody in this setup belongs to. A group nobody is in is most likely a misspelled one."""
    wanted = _texts(part[field], f'"{field}" of {where}')
    if unknown := [g for g in wanted if g not in groups]:
        raise SettingsError(f'{where} is for the group {unknown[0]!r}, but nobody is in it. "everyone" means all people')
    return wanted


def _keep_apart(parts, base):
    """A folder is read with everything below it. So a folder for a few inside a folder for everybody would be for everybody."""
    seen = []
    for part in parts:
        if "folder" in part:
            folder, access = (base / Path(part["folder"]).expanduser()).resolve(), (sorted(part["for"]), part.get("own_rows"))
            for other, kind, other_access, name in seen:
                if kind == part["kind"] and access != other_access and (folder.is_relative_to(other) or other.is_relative_to(folder)):
                    raise SettingsError(f"the folders of {name!r} and {part['name']!r} lie inside one another, but are not for the same "
                                        "people. Put them side by side")
            seen.append((folder, part["kind"], access, part["name"]))


def build(settings, base, model=None):
    """A Setup from settings that were read already. base: the folder that other folders are relative to."""
    _check(settings, FILE, *TOP)
    settings = _filled(settings)
    keys = _people(_parts(settings["people"], "people"))
    groups = {"everyone"} | {g for c in keys.values() for g in c.claims.get("groups", [])}
    model = model or make_model(settings.get("model", CLAUDE))
    # The core asks first who may use a source. Whoever may use one may read all of it, apart from rows that belong to others.
    grants = [{"groups": ["everyone"], "action": "read", "type": t, "ids": ["*"]} for t in ("document", "table", "image", "api")]
    sources = {}
    for number, part in enumerate(_parts(settings["knowledge"], "knowledge"), 1):
        where = f"knowledge {number}"
        _kind(part, where, KNOWLEDGE, {"name", "for"})
        if not isinstance(part["name"], str) or not NAME.fullmatch(part["name"]):
            raise SettingsError(f"{where} needs a short name of letters, digits, spaces and hyphens")
        where = f"the knowledge {part['name']!r}"
        if part["name"] in sources:
            raise SettingsError(f"{where} is there twice")
        grants.append({"groups": _audience(part, "for", where, groups), "action": "use", "type": "source", "ids": [part["name"]]})
        if "own_rows" in part:  # also an empty one, which would otherwise let everybody see all rows
            own = part["own_rows"]
            _check(own, f"own_rows of {where}", *OWN_ROWS)
            grants.append({"groups": _audience({"all_for": [], **own}, "all_for", where, groups), "action": "read_all", "type": "source",
                           "ids": [part["name"]]})
        if "folder" in part and not isinstance(part["folder"], str):
            raise SettingsError(f"the folder of {where} must be a text")
        _keep_apart(settings["knowledge"][:number], base)
        try:
            sources[part["name"]] = _source(part, where, base, model)
        except SettingsError:
            raise
        except Exception as e:  # a database that cannot be reached, a table that cannot be read
            raise SettingsError(f"{where} cannot be used: {e}") from e
    switch = settings.get("switch_people", False)
    people = [{"name": c.id, "role": str(c.claims.get("role", "")), "key": k} for k, c in keys.items()] if switch is True else []
    about = {"title": settings.get("title", "Culver"), "about": settings.get("about", ""),
             "examples": _texts(settings.get("examples", []), "examples"), "people": people}
    return Setup(Core(model, sources.values(), RuleFile(grants), _texts(settings.get("rules", []), "rules")), keys, about)


def load(path, model=None):
    """A Setup from a settings file."""
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise SettingsError(f"this is not a settings file that can be read: {e}") from None
    return build(settings, path.parent, model)


def from_folder(folder, model=None):
    """A Setup for one person and their own files, without any settings. The key is new each time."""
    documents, tables = read_documents(folder), read_tables(folder, skip_broken=True)
    if not documents and not tables:
        raise SettingsError(f"there is nothing to read in {folder}: put .md, .txt, .pdf or .csv files there")
    try:
        sources = [Documents(documents)] * bool(documents) + ([Tables(tables)] if tables else [])
    except ValueError as e:
        raise SettingsError(str(e)) from None
    parts = [f"{len({d['id'].split(', ')[0] for d in documents})} documents"] * bool(documents) + [f"{len(tables)} tables"] * bool(tables)
    about = {"title": folder.resolve().name or "Culver", "about": f"Ready to answer from {' and '.join(parts)}."}
    return Setup(Core(model or make_model(CLAUDE), sources, Everyone()), {secrets.token_urlsafe(16): Caller("you")}, about)
