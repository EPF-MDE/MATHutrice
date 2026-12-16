import sys
from pathlib import Path

NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REPOSITORY = "Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"
REVISION = "faf4aa4225822f3bc6376869cb1164e8e3feedd0"
MODEL = f"{NAME}@{REVISION}"
DIMENSIONS = 384
FILES = (
    "config.json",
    "model_optimized.onnx",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
)


def require_library():
    try:
        import fastembed  # noqa: F401
    except ModuleNotFoundError as error:
        sys.exit(f"{error.name} missing: install with `uv sync --extra rag`")


def download(folder):
    import httpx
    from huggingface_hub import snapshot_download

    if not _missing(folder):
        return

    try:
        snapshot_download(
            REPOSITORY,
            revision=REVISION,
            local_dir=_files(folder),
            allow_patterns=list(FILES),
        )
    except (OSError, httpx.HTTPError) as error:
        sys.exit(f"The embedding model could not be downloaded: {error}")


def load(folder):
    missing = _missing(folder)

    if missing:
        sys.exit(
            f"The embedding model is missing from RAG_MODEL_DIR: {', '.join(missing)} "
            f"not in {_files(folder)}, run `python -m mathutrice.rag.index`"
        )

    from fastembed import TextEmbedding

    model = TextEmbedding(NAME, specific_model_path=str(_files(folder)))

    def embed(texts):
        return [vector.tolist() for vector in model.embed(texts)]

    return embed


def _files(folder):
    return Path(folder) / REVISION


def _missing(folder):
    return [name for name in FILES if not (_files(folder) / name).is_file()]
