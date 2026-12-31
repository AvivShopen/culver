"""Knowledge from ordinary files in a folder: texts, PDFs, CSV tables and pictures."""
import csv
import io
import logging
import re

from .tables import Table

logger = logging.getLogger(__name__)

TEXTS, TABLES, PICTURES = (".md", ".txt", ".pdf"), (".csv", ".tsv"), (".png", ".jpg", ".jpeg", ".gif", ".webp")
LONGEST = 3000  # letters in one piece of a text, so that an answer can point to the right part of it


def files(folder, endings):
    """Every file below a folder with one of these endings, except hidden ones."""
    found = [p for p in sorted(folder.rglob("*")) if p.suffix.lower() in endings and p.is_file()]
    return [p for p in found if not any(part.startswith(".") for part in p.relative_to(folder).parts)]


def _decoded(path):
    """The text of a file, whichever program wrote it."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # older programs on Windows
        return raw.decode("cp1252", "replace")


# --- texts ---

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


def _pdf(path):
    """(where, text) for each page that holds any text."""
    import pypdf

    try:
        pages = [page.extract_text() for page in pypdf.PdfReader(path).pages]
    except Exception as e:  # a broken or locked file raises all kinds of errors, and must not keep the others from being read
        logger.warning("%s could not be read, so nobody can ask about it: %s", path, e)
        return []
    if empty := [str(n) for n, text in enumerate(pages, 1) if not text.strip()]:
        logger.warning("%s: no text on page %s, which may be a scan", path, ", ".join(empty))
    return [(f"page {n}" + (f", part {m}" if m > 1 else ""), part)
            for n, text in enumerate(pages, 1) for m, part in enumerate(pieces(text), 1)]


def _text(path):
    parts = pieces(_decoded(path).replace("\r\n", "\n"))
    return [(f"part {n}" if len(parts) > 1 else "", part) for n, part in enumerate(parts, 1)]


def read_documents(folder):
    """The texts of a folder, as Documents takes them."""
    docs = []
    for path in files(folder, TEXTS):
        parts = (_pdf if path.suffix.lower() == ".pdf" else _text)(path)
        heading = re.match(r"#\s+(.+)", parts[0][1]) if parts and path.suffix.lower() == ".md" else None
        title = heading[1].strip() if heading else re.sub(r"[-_]+", " ", path.stem)
        name = path.relative_to(folder).as_posix()
        docs += [{"id": f"{name}, {where}" if where else name, "title": title, "text": part} for where, part in parts]
    return docs


# --- tables ---

def read_table(path):
    """A Table from a CSV file, however its fields are separated. Every value is a text still, or None where there is none."""
    text = _decoded(path)
    first = text.split("\n", 1)[0]
    separator = max("\t;,|", key=first.count) if any(s in first for s in "\t;,|") else ","
    lines = csv.reader(io.StringIO(text, newline=""), delimiter=separator)
    columns = []
    for number, name in enumerate(next(lines, []), 1):
        name = " ".join(name.split())[:60] or f"column {number}"  # on one line and short, because a model reads it as well
        while name.lower() in {c.lower() for c in columns}:
            name += f" {number}"
        columns.append(name)
    rows = []
    for line in lines:
        fields = [f.strip() or None for f in line]
        if any(fields[len(columns):]):
            raise ValueError(f"{path}, line {lines.line_num}: there are more fields than the first line has names. "
                             "The first line of a table must hold the names of its columns")
        if any(fields):
            rows.append(tuple(fields[:len(columns)] + [None] * (len(columns) - len(fields))))
    return Table(columns, rows, separator)


def read_tables(folder, skip_broken=False):
    """The CSV files of a folder, as Tables takes them: the file sales-2026.csv becomes the table sales_2026."""
    tables = {}
    for path in files(folder, TABLES):
        name = re.sub(r"\W+", "_", path.stem).strip("_").lower() or "table"
        name = f"table_{name}" if name.startswith("sqlite_") else name  # SQLite keeps those names for itself
        try:
            if name in tables:
                raise ValueError(f"{path}: there is already a table called {name}, so give this file another name")
            table = read_table(path)
        except (ValueError, csv.Error) as e:
            if not skip_broken:
                raise ValueError(str(e) if str(path) in str(e) else f"{path}: {e}") from None
            logger.warning("left out: %s", e)
            continue
        if table.columns:
            tables[name] = table
    return tables


# --- pictures ---

def read_pictures(folder):
    """The pictures of a folder, as Images takes them."""
    return [{"id": p.relative_to(folder).as_posix(), "title": re.sub(r"[-_]+", " ", p.stem), "path": str(p)}
            for p in files(folder, PICTURES)]
