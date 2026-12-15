import re
import sys
import textwrap
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from mathutrice import settings

TAG = "extrait_de_cours"
LONGEST = 700
SHORTEST = 80

NOTION_OF_FOLDER = {
    "Analyse dimensionnelle": "analyse_dimensionnelle",
    "Fraction - Puissance - Radicaux": "fractions_puissances_radicaux",
    "Logarithme et exponentielle": "logarithme_exponentielle",
    "Manipulation d'expression litterale": "manipulation_expressions_litterales",
    "Résolution d'équations et d'inéquations": "equations_inequations",
    "Polynômes + Factorisation": "polynomes_factorisation",
    "Trigonométrie": "trigonometrie",
}


@dataclass(frozen=True)
class Passage:
    notion_key: str
    source: str
    position: int
    text: str


AUTHOR_LINE = re.compile(
    r"OMI(\b|_).*|1i?ère année .*|[A-ZÀ-Ý][a-zà-ÿ]+ [A-ZÀ-Ý][a-zà-ÿ]+"
)
LINK = re.compile(r"https?://|www\.")


def read(folder):
    folder = Path(folder)

    if not folder.is_dir():
        sys.exit(f"{folder}: not a folder")

    _refuse_uploads(folder)
    _refuse_unknown_folders(folder)
    passages, skipped = [], {}

    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() != ".pdf":
            continue

        _refuse_uploads(path)
        parts = [_nfc(part) for part in path.relative_to(folder).parts]
        source = "/".join(parts)

        if len(parts) == 1:
            skipped[source] = "not in the folder of a notion"
            continue

        texts = _chunks(_pages(path, source))

        if not texts:
            skipped[source] = "no text, probably a scan"

        passages += [
            Passage(NOTION_OF_FOLDER[parts[0]], source, position, text)
            for position, text in enumerate(texts)
        ]

    found = {passage.notion_key for passage in passages}
    empty = [key for key in NOTION_OF_FOLDER.values() if key not in found]

    if empty:
        sys.exit(f"No passage for: {', '.join(empty)}")

    return passages, skipped


def _nfc(name):
    return unicodedata.normalize("NFC", name)


def _refuse_uploads(path):
    uploads = Path(settings.UPLOAD_DIR).resolve()
    path = path.resolve()

    if _holds(uploads, path) or _holds(path, uploads):
        sys.exit(f"{path}: refused, UPLOAD_DIR holds the files users upload")


def _holds(folder, path):
    if not folder.exists():
        return folder in (path, *path.parents)

    return any(
        parent.exists() and parent.samefile(folder) for parent in (path, *path.parents)
    )


def _refuse_unknown_folders(folder):
    unknown = [
        entry.name
        for entry in folder.iterdir()
        if entry.is_dir() and _nfc(entry.name) not in NOTION_OF_FOLDER
    ]

    if unknown:
        sys.exit(f"No notion for the folder: {', '.join(sorted(unknown))}")


def _pages(path, source):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        return [page.extract_text() for page in PdfReader(path).pages]
    except PyPdfError as error:
        sys.exit(f"{source}: unreadable, {error}")


def _plain(character):
    if 0x1D400 <= ord(character) <= 0x1D7FF:
        return unicodedata.normalize("NFKC", character)

    if character != "\n" and unicodedata.category(character) in ("Cc", "Cf", "Co", "Cs"):
        return " " if character == "\t" else ""

    return character


def _without_tag(text):
    while TAG in text.lower():
        text = re.sub(TAG, "", text, flags=re.IGNORECASE)

    return text


def _lines(page, number):
    text = _without_tag("".join(map(_plain, page)))
    lines = [" ".join(line.split()) for line in text.strip().split("\n")]

    if AUTHOR_LINE.fullmatch(lines[0]):
        lines = lines[1:]

    for end in (0, -1):
        if lines and lines[end] == str(number):
            lines.pop(end)

    return [line for line in lines if not LINK.search(line)]


def _chunks(pages):
    text = "\n\n".join(
        "\n".join(_lines(page, number)) for number, page in enumerate(pages, 1)
    )
    pieces = []

    for paragraph in re.split(r"\n{2,}", text.strip()):
        if len(paragraph) <= LONGEST:
            pieces.append(("\n\n", paragraph))
            continue

        lines = [cut for line in paragraph.split("\n") for cut in textwrap.wrap(line, LONGEST)]
        pieces += [("\n" if i else "\n\n", line) for i, line in enumerate(lines)]

    chunks = [""]

    for separator, piece in pieces:
        if len(chunks[-1]) + len(separator) + len(piece) <= LONGEST:
            chunks[-1] = f"{chunks[-1]}{separator}{piece}".strip()
        else:
            chunks.append(piece)

    chunks = [chunk for chunk in chunks if chunk]
    return [chunk for chunk in chunks if len(chunk) >= SHORTEST] or chunks
