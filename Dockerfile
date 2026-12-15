# The image the application runs from, built once per commit and run unchanged
# in every environment. It holds the code and its locked dependencies, and no
# setting: each environment passes its own at run time, e.g.
#
#     docker build -t mathutrice .
#     docker run --env-file .env -p 127.0.0.1:8000:8000 mathutrice
#
# .env.example lists every setting the application reads. WARNING: it sets
# AUTH_MODE=dev, where anyone can sign in as anyone, and a public
# SESSION_SECRET. Never deploy a copy of it: the README's "Deploy" section says
# what staging and production each set.
#
# The `rag` target adds what RAG=on needs, except the model:
#
#     docker build --target rag -t mathutrice-rag .
FROM python:3.14.7-slim AS application

# uv installs the versions in uv.lock, as it does on a contributor's machine.
COPY --from=ghcr.io/astral-sh/uv:0.12.21 /uv /bin/uv

# The base image already is the Python in .python-version, so uv must not
# download another one.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies get a layer of their own, so a commit that changes only the code
# rebuilds only the last layers. The dev group, which is where tach lives, is
# left out.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY mathutrice ./mathutrice
RUN uv sync --locked --no-dev

# The application writes uploaded PDFs in UPLOAD_DIR, or mathutrice/rag_documents
# without it, and the SQLite file where DATABASE_URL points. /data is where a
# deployment mounts its volume: a new named volume takes its owner from here.
# The process owns these directories and nothing else.
RUN useradd --system --no-create-home app \
    && mkdir mathutrice/rag_documents /data \
    && chown app /app mathutrice/rag_documents /data
USER app

ENV PATH="/app/.venv/bin:$PATH"

# The host gives the port in PORT; without one, the port the smoke test uses.
# `exec` makes uvicorn the container's main process, so it receives the stop
# signal and shuts down cleanly.
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn mathutrice.app:app --host 0.0.0.0 --port \"${PORT:-8000}\""]

# The course PDFs and the optional libraries. The README's "Course passages in
# the questions (RAG)" says how to build the index. /rag-model is where a volume
# keeps the model the index command downloads.
FROM application AS rag
USER root
RUN uv sync --locked --no-dev --extra rag
COPY docs/ft-math-courses ./docs/ft-math-courses
RUN mkdir /rag-model && chown app /rag-model
ENV RAG_MODEL_DIR=/rag-model \
    HF_HOME=/tmp/huggingface
USER app

# Last, so a build without --target gives the image without RAG.
FROM application
