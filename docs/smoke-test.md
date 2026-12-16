# Smoke test

Manual check that a fresh clone of `main` runs, with no Entra credentials and no committed LLM key. Run it locally and on the Linux host you deploy to.

**Warning:** this check runs with `AUTH_MODE=dev`, as `.env.example` sets it: anyone who reaches the application can sign in as anyone. On a deployment host, keep it on `127.0.0.1`, as the command below does, use a throwaway database, and stop it when you are done. Never deploy that `.env`.

## 1. Set up

Requires [uv](https://docs.astral.sh/uv/). It installs the Python version in `.python-version` and the dependency versions in `uv.lock`.

```sh
git clone -b main https://github.com/EPF-MDE/MATHutrice.git mathutrice
cd mathutrice
uv sync
. .venv/bin/activate
cp .env.example .env
```

If `uv sync` reports `No interpreter found for Python 3.14.7`, your uv predates that Python release: run `uv self update`, then `uv sync` again.

Without uv, `pip install -e .` in a virtual environment running that Python version installs the project as well, from `pyproject.toml` rather than the lockfile.

In `.env`, set `LLM_API_KEY` to the key for your LLM endpoint. The default endpoint is Mistral: get a key at <https://console.mistral.ai>, with API pay-as-you-go enabled on the account and a spending limit on the key. Leave everything else as it is.

## 2. Start

From the repository root:

```sh
uvicorn mathutrice.app:app --port 8000
```

Expected, on a fresh database: a `WARNING: AUTH_MODE=dev` line, a
`Base initialisée : ... lignes insérées.` line, then `Application startup
complete`. The seeding line only appears when there was something to insert.

The application must refuse to start when a required setting is missing: with `LLM_API_KEY` emptied, startup prints `LLM_API_KEY missing` and exits with code 1.

## 3. Check in the browser

1. Open <http://localhost:8000/>. You are redirected to `/dev/login`, and a red dev-mode banner shows on every page.
2. Sign in as the seeded Student, `eleve@epfedu.fr`, or with any other address ending in `@epf.fr` or `@epfedu.fr`. You land on the home page.
3. The home page lists the seven seeded modules. Open one: its page shows the notion's description and your progression on its competences.
4. Open the chat and ask a question. The answer appears word by word (streaming).

Step 4 calls the **LLM endpoint**. An `Erreur: ...` message in the chat means the endpoint, key or model in `.env` is wrong. With Mistral, an error 402 means that the account has no API budget: enable pay-as-you-go.

## 4. Check from the command line

With the application running, sign in as the seeded Student and ask the chat a question:

```sh
curl -s -o /dev/null -c cookies.txt -d 'email=eleve@epfedu.fr' \
  http://localhost:8000/dev/login
curl -sN -b cookies.txt \
  -H 'Content-Type: application/json' -d '{"message":"bonjour"}' \
  http://localhost:8000/chat/stream
rm cookies.txt
```

Expected: `data: ...` lines holding an answer from the model, then `data: [CONV_ID:...]` and `data: [DONE]`. A `data: Erreur: ...` line means the same as in the browser.

Without the cookie, the chat refuses:

```sh
curl -s -H 'Content-Type: application/json' -d '{"message":"bonjour"}' \
  http://localhost:8000/chat/stream
```

Expected: `{"detail":"Non connecté"}`.
