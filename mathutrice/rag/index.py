import logging
import sys
from collections import Counter

from mathutrice import settings
from mathutrice.database import engine as application_engine

from . import _embedding, _pdf, _store


def passages_of(folder):
    return _pdf.read(folder)


def rebuild(folder, engine, embed):
    passages, skipped = passages_of(folder)
    vectors = embed([passage.text for passage in passages])
    _store.rebuild(engine, passages, vectors, _embedding.MODEL)
    return passages, skipped


def main(arguments):
    if len(arguments) != 1:
        sys.exit("Usage: python -m mathutrice.rag.index <folder of the courses>")

    if application_engine.dialect.name != "postgresql":
        sys.exit("The index of the courses needs PostgreSQL: see DATABASE_URL")

    if not settings.RAG_MODEL_DIR:
        sys.exit("RAG_MODEL_DIR missing")

    _embedding.require_library()
    logging.getLogger("pypdf").setLevel(logging.ERROR)

    try:
        _embedding.download(settings.RAG_MODEL_DIR)
        embed = _embedding.load(settings.RAG_MODEL_DIR)
        passages, skipped = rebuild(arguments[0], application_engine, embed)
    except ModuleNotFoundError as error:
        sys.exit(f"{error.name} missing: install with `uv sync --extra rag`")

    for notion_key, number in Counter(p.notion_key for p in passages).items():
        print(f"{notion_key}: {number} passages")

    for source, reason in skipped.items():
        print(f"Skipped: {source} ({reason})")

    print(f"{len(passages)} passages indexed. Restart the application.")


if __name__ == "__main__":
    main(sys.argv[1:])
