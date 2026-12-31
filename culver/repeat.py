"""Whether an answer can be repeated without a model: only if it is exactly what one fetch returned, and if that fetch is
right for everybody and on every day."""
import re


def _bare(query):
    """The query without its texts and comments."""
    return re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/", " ", query, flags=re.DOTALL)


def _ordered(query):
    """Whether the query itself fixes the order of its rows. An ORDER BY inside brackets does not."""
    bare, inner = _bare(query), 1
    while inner:
        bare, inner = re.subn(r"\([^()]*\)", " ", bare)
    return bool(re.search(r"\border\s+by\b", bare, re.IGNORECASE))


def _values(claims):
    """Every single value in someone's claims, however deep, in a form that can be compared: 4, 4.0 and "4" are the same."""
    if isinstance(claims, dict | list | tuple):
        return {v for part in (claims.values() if isinstance(claims, dict) else claims) for v in _values(part)}
    if isinstance(claims, bool) or not claims:
        return set()
    try:
        return {float(claims)}
    except ValueError:
        return {str(claims).lower()}


COMPARED = r"([\d.]+)\s*[=<>]|(?:[=<>]|\b(?:in|any|array|values|between|and)\b)[\s(\[+]*([\d.,\s]+)"


def _names_asker(query, caller):
    """The part of the asker's own identity that is written into the query, if any."""
    texts = [t.replace("''", "'") for t in re.findall(r"'((?:[^']|'')*)'", query)]
    parts = [p.strip("%_\" ") for t in texts for p in (t, *t.strip("{}").split(","))]
    # A number counts where it is compared with something. One in "limit 4" or "round(x, 4)" says nothing about a person.
    for before, after in re.findall(COMPARED, _bare(query), re.IGNORECASE):
        parts += re.findall(r"\d+(?:\.\d+)?", before or after)
    own = _values([caller.id, caller.claims])
    return next((p for p in parts if _values(p) & own), None)


def shaped(rows, shape):
    """Rows in the shape of an answer: all of them, the only one, or an object with one list in it. In the last case the
    shape is a dot and the name of the field, which tells a field "rows" from the shape."""
    if shape == "rows":
        return rows
    if shape == "row":
        return rows[0] if len(rows) == 1 else None
    return {shape.removeprefix("."): rows}


def _find(steps, output):
    """The fetch whose rows are the answer, and how the rows were turned into it."""
    shapes = ["rows", "row"]
    if isinstance(output, dict) and len(output) == 1:
        shapes.append("." + next(iter(output)))
    for step in reversed(steps):
        for item in step.get("items", []) if len(step.get("items", [])) == 1 else ():
            for shape in shapes:
                if item["rows"] and shaped(item["rows"], shape) == output:
                    if item["cut"]:
                        raise ValueError("the row limit left rows out of this answer, so it cannot be saved")
                    return step["source"], step["input"], shape
    raise ValueError("this answer is not the direct result of one fetch, so it cannot be repeated without a model")


def origin(steps, output, caller, today):
    """(source, input, shape) of an answer that can be repeated. Raises ValueError with the reason if it cannot."""
    source, text, shape = _find(steps, output)
    if shape != "row" and not _ordered(text):
        raise ValueError("the query does not fix the order of its rows (ORDER BY), so it may not repeat the same")
    if today in text:
        raise ValueError("the query has today's date typed into it, so it would be wrong tomorrow")
    if mine := _names_asker(text, caller):
        raise ValueError(f"the query is limited to {mine!r}, which describes the person who asked, so it would be wrong for others")
    return source, text, shape
