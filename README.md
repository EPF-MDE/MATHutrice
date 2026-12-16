# MATHutrice

An LLM-based tutor that helps EPF first-year students practise mathematical
tools. A student signs in, picks a **notion** (trigonometry, logarithms,
polynomials…), and works through **competences** with generated exercises —
multiple choice, open answer, and step by step. Answers are corrected by the
**LLM endpoint**, scores are stored per competence, and the tutor recommends
the notions a student is weakest on. A free chat is available alongside the
exercises. Teachers and admins get their own pages, including PDF upload.

The vocabulary this project uses — *notion*, *competence*, **connexion de
développement**, **LLM endpoint** — is defined in [`GLOSSARY.md`](GLOSSARY.md).
Decisions that shaped the code are in [`docs/adr/`](docs/adr/).

## Run it locally

Requires **Python 3.14** (the exact version is in `.python-version`) and
[uv](https://docs.astral.sh/uv/), which installs that Python and the locked
dependency versions from `uv.lock`.

```sh
uv sync
. .venv/bin/activate
cp .env.example .env
```

Then set `LLM_API_KEY` in `.env` to the key for your LLM endpoint. Everything
else in `.env.example` has a working default for a local run. Start the
application from the repository root:

```sh
uvicorn mathutrice.app:app --port 8000
```

It listens on <http://localhost:8000/>.

When it starts, the application applies the pending
[migrations](#change-the-database), which create the tables of an empty
database, then inserts the reference data: the notions and competences of
`referentiel.py`. With `AUTH_MODE=dev`, as in `.env.example`, one demonstration
account per role is created too:

| Email | Role |
| --- | --- |
| `eleve@epfedu.fr` | Student |
| `enseignant@epf.fr` | Teacher |
| `admin@epf.fr` | Admin |

Only rows that are missing get inserted, so nothing is written when the data is
already there and restarting is safe. Only `@epf.fr` and `@epfedu.fr` addresses
may sign in, whatever the case of the domain (`Alice@EPF.FR` may).

To check that a fresh clone actually works, follow
[`docs/smoke-test.md`](docs/smoke-test.md).

## Configuration

Every variable the application reads is listed, with comments, in
`.env.example`. In short:

| Variable | Meaning |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy URL. `.env.example` sets SQLite; PostgreSQL is expected where it is deployed. **Required.** |
| `UPLOAD_DIR` | Folder of the uploaded PDFs, created when missing. Unset, it is `mathutrice/rag_documents`. |
| `LLM_BASE_URL` | The OpenAI-compatible **LLM endpoint** every LLM call goes through. **Required.** |
| `LLM_MODEL` | The model served by that endpoint. **Required.** |
| `LLM_API_KEY` | The key for that endpoint. **Required.** |
| `LLM_MAX_PARALLEL_CALLS` | LLM calls the whole application makes at the same moment, 16 when unset. The others wait, first come, first served. |
| `LLM_CALL_TIMEOUT` | Seconds one LLM call may last, 60 when unset. |
| `LLM_REQUEST_DEADLINE` | Seconds after which a request makes no more LLM call and answers with what it has, 270 when unset. |
| `SESSION_SECRET` | Signing key for the session cookie. **Required.** |
| `AUTH_MODE` | `entra` (the default, Microsoft Entra ID) or `dev`. |
| `DEV_LOGIN_KEY` | Optional shared key protecting the `/dev/login` page. Ignored when `AUTH_MODE=entra`. |
| `CLIENT_ID`, `CLIENT_SECRET`, `TENANT_ID` | The Entra application. Needed when `AUTH_MODE=entra`. |
| `REDIRECT_URL` | Where Entra sends the user back after sign-in — this host's `/auth`. |
| `POST_LOGOUT_REDIRECT_URL` | Where Entra sends the user after sign-out — this host's `/test_login`. |
| `RAG` | `on` or `off` (the default): see [Course passages in the questions (RAG)](#course-passages-in-the-questions-rag). |
| `RAG_MODEL_DIR` | Folder of the embedding model. Needed when `RAG=on`, and by the command that builds the index. |
| `POSTHOG_PROJECT_TOKEN`, `POSTHOG_HOST`, `POSTHOG_ENVIRONMENT` | Optional: send errors and logs to PostHog. Off without the token; with it, the other two are required. |

The LLM defaults in `.env.example` use the Mistral API: get a key at
<https://console.mistral.ai>. Mistral's Free plan alone is not enough, every chat
call answers 402: enable API pay-as-you-go, and set a spending limit on the key
to cap the cost. Any other OpenAI-compatible endpoint works by changing the
three `LLM_*` variables.

Every route that calls the LLM endpoint needs a signed-in user, and answers 401
otherwise.

A chat conversation is read and continued only by the user who started it: any
other id answers 404, whether it is someone else's, unknown or malformed.

A session ends after 6 hours without a request, a limit set by EPF's IT manager
so that a browser left open cannot be used by someone else. It is
`SESSION_IDLE_SECONDS` in `mathutrice/app.py`, not a variable.

No key belongs in the repository. `.env` is not committed; `.env.example` holds
names and placeholders only.

## Run it in a container

The `Dockerfile` builds one image, which holds no setting: each environment
passes its own when the container starts.

```sh
docker build -t mathutrice .
docker run --env-file .env -p 127.0.0.1:8000:8000 mathutrice
```

- Write the values in that file without quotes: Docker keeps them as part of
  the value.
- `127.0.0.1:` keeps the application on your machine, which a `.env` copied
  from `.env.example` needs: it sets `AUTH_MODE=dev`.
- It listens on `PORT`, or 8000 when `PORT` is unset.
- Uploaded PDFs and a SQLite file are lost when the container is replaced,
  unless they are in a volume: see [Data, backup and restore](#data-backup-and-restore).

## Deploy

MATHutrice has two environments, both on EPF's server in Montpellier:
**staging**, to try a commit, and **production**, for users. Each runs, in its
own container, the image the `Dockerfile` builds from one commit.

Promotion is by hand, in this order:

1. CI is green on the commit: the `architecture`, `tests`, `tests-postgresql`,
   `lint` and `comments` jobs. None of them builds the image.
2. The image is built from that commit, deployed to staging, and checked there.
3. The same image is deployed to production. A commit that did not run on
   staging does not go to production.

Automatic deployment does not exist yet: it is
[#110](https://github.com/EPF-MDE/MATHutrice/issues/110).

Each environment has its own settings, set on the server and never committed.
Do not deploy a copy of `.env.example`: it turns the dev sign-in on and holds a
public `SESSION_SECRET`.

| Variable | Staging | Production |
| --- | --- | --- |
| `AUTH_MODE` | `dev`, to try every role | Unset, which means `entra`: `/dev/login` answers 404 |
| `DEV_LOGIN_KEY` | Its own, never empty | Unset |
| `SESSION_SECRET` | Its own random value | Its own random value |
| `DATABASE_URL` | Its own database, with no real data | Its own database |
| `UPLOAD_DIR` | `/data/uploads`, in its own volume | `/data/uploads`, in its own volume |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Its own, with its own key | Its own, with its own key |
| `CLIENT_ID`, `CLIENT_SECRET`, `TENANT_ID` | Not used by the dev sign-in | The Entra application |
| `REDIRECT_URL`, `POST_LOGOUT_REDIRECT_URL` | Not used by the dev sign-in | `https://<host>/auth` and `https://<host>/test_login`, declared in Entra |
| `POSTHOG_PROJECT_TOKEN`, `POSTHOG_HOST`, `POSTHOG_ENVIRONMENT` | All unset, or all set with `staging` as the environment | All unset, or all set with `production` as the environment |

When a required variable is missing, the application prints its name and exits
with code 1.

- **Sign-in on staging**: the dev sign-in does not exercise Entra. To try a
  change to the Entra sign-in, switch staging to `AUTH_MODE=entra` for that
  time, with the five Entra variables and staging's own redirect URLs.
- **One host name**: a sign-in through Entra must end in the browser session
  that started it, or `/auth` answers 400. The session cookie belongs to one
  host, so users must open the application on the host of `REDIRECT_URL`:
  redirect any other name to it.
- **Data**: staging and production share no database. Never copy production's
  to staging: whoever holds staging's `DEV_LOGIN_KEY` can sign in as anyone.
- **Reverse proxy**: a test is prepared while its request waits, up to
  `LLM_REQUEST_DEADLINE`. nginx gives up after 60 seconds by default: set
  `proxy_read_timeout 330s` on `/session/`, and on `/chat/`, which sends
  nothing until the LLM's first words.
- **What must persist**: the database and the uploaded PDFs live outside the
  container, as [Data, backup and restore](#data-backup-and-restore) says. The
  rest of the container is lost when it is replaced.
- **Back up before each deployment**: the new version applies its migrations
  when it starts, and an older version refuses to start on a database they have
  changed. Going back means restoring that backup with the previous image:
  keep it under another name before building the new one, with
  `docker tag mathutrice mathutrice:previous`.
- **One worker, one instance**: the hourly cleanup of old conversations runs
  inside the web process, so each environment runs a single container with a
  single worker. The image's `CMD` starts one: do not add `--workers`.

## Course passages in the questions (RAG)

Off by default. With `RAG=on`, each generated question is asked with at most two
passages of the courses in `docs/ft-math-courses/`, taken from its own notion.
Those passages are sent to the LLM endpoint inside the prompt. The index itself
is built on the machine: no PDF is sent anywhere for it. PDFs uploaded by
teachers are never used, and the command refuses `UPLOAD_DIR`.

It needs PostgreSQL with [pgvector](https://github.com/pgvector/pgvector):

1. Install the libraries with `uv sync --extra rag`, or build the image with
   `docker build --target rag -t mathutrice-rag .`.
2. Create the extension once in the database, as an administrator, if the
   application's account may not: `CREATE EXTENSION vector;`.
3. Set `RAG_MODEL_DIR` to a folder outside the repository. The `rag` image sets
   it to `/rag-model`, where the commands below mount a volume.
4. Build the index, with the application's own settings and `RAG` still off:

   ```sh
   python -m mathutrice.rag.index docs/ft-math-courses
   ```

   With the container:

   ```sh
   docker run --rm --env-file .env -v mathutrice-rag-model:/rag-model \
     mathutrice-rag python -m mathutrice.rag.index docs/ft-math-courses
   ```

   If the database is in another container, add `--network` with its network
   here and in step 5.

   The first run downloads the embedding model, about 240 MB, from
   `huggingface.co`, at a fixed revision. Without that access, copy the folder
   from another machine. The command lists the passages of each notion and the
   files it skipped. A failure keeps the previous index.
5. Set `RAG=on` and start the application again. With the container, replace it
   by one of the `rag` image, with both volumes: `docker restart` would keep
   `RAG=off`.

   ```sh
   docker stop mathutrice
   docker rm mathutrice
   docker run -d --name mathutrice --env-file .env -v mathutrice-data:/data \
     -v mathutrice-rag-model:/rag-model -p 127.0.0.1:8000:8000 mathutrice-rag
   ```

   The application reads the passages once, when it starts: restart it after
   each new index, and here `docker restart mathutrice` is enough. Starting
   takes more memory, for the model: 640 MB were measured on a Mac, against
   200 MB without RAG.

`GET /health` answers without a sign-in: `{"rag": "off"}`, or
`{"rag": "on", "passages": 166}`.

With `RAG=on`, the application exits with code 1 and one sentence when the
database is not PostgreSQL, a library is missing, the index is missing, empty or
built with another model, or the model is not in `RAG_MODEL_DIR`.

To add a course, put a PDF in the folder of its notion and build the index
again. It must hold text: a scan is skipped. Exponents and fractions are often
lost when the text is extracted, and the prompt tells the LLM so.

A backup of this database holds the extension, so the server it is restored on
needs pgvector.

## Data, backup and restore

A deployment keeps two things, the database and the uploaded PDFs. Mount one
volume on `/data`, and set:

| Variable | PostgreSQL | SQLite |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg2://user:password@host:5432/mathutrice` | `sqlite:////data/mathutrice.db` (four slashes) |
| `UPLOAD_DIR` | `/data/uploads` | `/data/uploads` |

```sh
docker run -d --name mathutrice --env-file .env \
  -v mathutrice-data:/data -p 127.0.0.1:8000:8000 mathutrice
```

The container's `app` user must be able to write to `/data`. A new named volume,
as above, allows it; a folder of the host must be given to that user's number,
which `docker run --rm mathutrice id -u` prints.

With PostgreSQL, `/data` holds only the PDFs, and the database's own data needs
a volume on its server.

### Replace the container

A new version, or a changed setting, needs a new container: `docker restart`
keeps the old image and the old settings. [Back up](#back-up) first, then:

```sh
docker stop mathutrice
docker rm mathutrice
```

Then run the `docker run` command above again: it fails while a container of
that name exists. The volume is kept.

### Move the data of a container without `/data`

A container started before `UPLOAD_DIR` was set holds its PDFs in
`/app/mathutrice/rag_documents`. Its SQLite file is `/app/mathutrice.db` when
`DATABASE_URL` is the one of `.env.example`. Copy both before that container is
removed: they are lost with it.

1. Build the image of the new version. Only an image that has `/data` gives a
   new volume to the `app` user.
2. Stop the old container, whose name `docker ps` shows, here `mathutrice`.
   `docker cp` reads a stopped container, `docker exec` does not. In an empty
   folder, where `docker cp` creates `uploads`:

   ```sh
   docker stop mathutrice
   docker cp mathutrice:/app/mathutrice/rag_documents uploads
   tar -C uploads -cf uploads.tar .
   ```

   On SQLite, also:

   ```sh
   docker cp mathutrice:/app/mathutrice.db mathutrice.db
   ```

   On PostgreSQL, run the `pg_dump` command of [Back up](#back-up).
3. Copy these files to another machine: they are the backup.
4. Put the PDFs and the SQLite file in the new volume, with the commands of
   [Restore](#restore). A PostgreSQL database stays where it is.
5. Set the two variables above, then [replace the container](#replace-the-container).

### Back up

Run these commands while the application runs: `docker exec` fails on a stopped
container. What users write after them is not in the backup. Keep the files of
one backup together, on another machine. How often to back up, and how long to keep the files, is EPF's
decision. The backup holds personal data: protect it like the database.

The PDFs:

```sh
docker exec mathutrice tar -C /data/uploads -cf - . > uploads.tar
```

The database, on SQLite:

```sh
docker exec mathutrice rm -f /data/backup.db
docker exec mathutrice python -m sqlite3 /data/mathutrice.db "VACUUM INTO '/data/backup.db'"
docker cp mathutrice:/data/backup.db mathutrice.db
docker exec mathutrice rm /data/backup.db
```

Do not copy `/data/mathutrice.db` itself while the application runs: the copy
can be unusable.

The database, on PostgreSQL, where `PG_URL` is `DATABASE_URL` without
`+psycopg2`, and `pg_dump` is at least as recent as the server:

```sh
pg_dump --format=custom --no-owner --file=mathutrice.dump "$PG_URL"
```

### Restore

Restore into an empty volume and, on PostgreSQL, an empty database, before the
application starts on them. Then start the version that made the backup, or a
later one, which applies its migrations.

The PDFs:

```sh
docker run --rm -i -v mathutrice-data:/data mathutrice \
  sh -c 'mkdir -p /data/uploads && tar -C /data/uploads -xf -' < uploads.tar
```

The database, on SQLite:

```sh
docker run --rm -i -v mathutrice-data:/data mathutrice \
  sh -c 'cat > /data/mathutrice.db' < mathutrice.db
```

The database, on PostgreSQL:

```sh
pg_restore --no-owner --no-comments --exit-on-error --dbname="$PG_URL" mathutrice.dump
```

If the database held the [RAG](#course-passages-in-the-questions-rag) index and
the application's account may not create an extension, an administrator first
runs `CREATE EXTENSION vector;` in the empty database. `--no-comments` is needed
there: only the extension's owner may restore its comment.

## Change the database

A change to `models.py` needs a migration, a file in
`mathutrice/migrations/versions/`: the application never alters a table without
one, and a test fails when the two differ. With a local database that is up to
date:

```sh
alembic revision --autogenerate -m "what changes"
```

Read the file it writes and delete its comments, which `check_comments.py`
refuses. A new column that cannot be null needs a `server_default` in the model
and the migration, or the migration fails on a table that holds rows. Never edit
a migration that has been deployed.

The first migration creates the tables that are missing and leaves the others as
they are, so a database made before migrations existed is adopted on the first
start. It does not check their columns: run `alembic check` after it, which must
print `No new upgrade operations detected.`

## Connexion de développement (`AUTH_MODE=dev`)

With `AUTH_MODE=dev`, the application serves `/dev/login`, where you pick an
email address and a role and are signed in as that user **with no proof of
identity**. It is what lets you run MATHutrice without Entra credentials. A red
banner shows on every application page while it is on.

**It must never reach production.** What each environment sets instead is in
[Deploy](#deploy).

`DEV_LOGIN_KEY` narrows who can reach the `/dev/login` page: when it is set, the
page asks for it and refuses the sign-in without it.

The page shows each role's total and at most 50 of its users, those who signed
in most recently first. Search by email to find any other; a search matches any
part of the address, whatever the case.

**`SESSION_SECRET` is the real gate, not `DEV_LOGIN_KEY`.** The session cookie
is signed with `SESSION_SECRET`; anyone who knows its value can forge a cookie
for any user and any role, and never sees the sign-in page at all. Leaving the
placeholder from `.env.example` in place on a reachable host makes
`DEV_LOGIN_KEY` decorative.

Signing in from a script means keeping the session cookie between requests:

```sh
curl -s -c cookies.txt -X POST \
  -d 'email=eleve@epfedu.fr&role=student' \
  http://localhost:8000/dev/login

curl -s -b cookies.txt http://localhost:8000/
```

The first call answers `303` with a `Set-Cookie: session=…`. `role` is
`student`, `teacher` or `admin`; `name` is optional and defaults to the existing
user's name, or one derived from the address. Add `-d 'key=…'` when
`DEV_LOGIN_KEY` is set.

## Layout

```
mathutrice/            the application package
  app.py               the FastAPI app, its middleware and its production signals
  auth/                the sign-in routes, and who is signed in
  sessions/            the Student session routes: exercises, scores, history
  conversations/       the chat, its conversations, and their cleanup after 24 hours
  uploads/             the PDFs teachers upload
  pages/               the home, teacher, module and QCM pages
  rag/                 the course passages put in the prompts, and their index
  settings/            reads and checks every environment variable, once
  migrations/          the database's successive versions, applied at startup
  models.py            the SQLModel tables
  database.py          the engine and session
  referentiel.py       the notions and competences reference data
  templating.py        the page templates and their global values
  production_signals.py  the PostHog client, and how a caught error is reported
  seed.py              inserts the missing reference data at startup
  llm_client.py        the OpenAI-compatible client every LLM call goes through
  fonctions_python/    exercise generation and correction
  lacune_evaluation/   gap detection from a student's answers
  templates/, static/  the pages
  rag_documents/       PDFs uploaded by teachers, unless UPLOAD_DIR says otherwise
docs/                  the smoke test, the ADRs and the course's maths exercises
scripts/               the architecture checks and the comment check
lint-rules/            how many comments each file may still hold
tests/                 the test suite
```

Package boundaries are machine-checked: a name starting with `_` cannot be
imported from outside its package, and packages and loose modules may not form
an import cycle.
Read [`mathutrice/README.md`](mathutrice/README.md) before adding a package or
importing across one, and run the checks with:

```sh
tach check
python scripts/check_cycles.py
```

## Tests, lint and comments

```sh
python -m pytest
ruff check
python scripts/check_comments.py
```

The tests need no `.env`, no key and no network. Each test that uses the
`db` fixture gets an empty SQLite database; with `TEST_POSTGRES_URL` set to a
PostgreSQL server's SQLAlchemy URL, it gets a schema of its own there instead,
dropped at the end. New tests are written with pytest, which runs the older
`unittest` ones too. The RAG tests also need `uv sync --extra rag` and pgvector,
and the one that runs the real model needs `RAG_MODEL_DIR`; without them they are
skipped. ruff's rules are in
`pyproject.toml`. These commands run with the two checks above on every push and
every pull request, in `.github/workflows/architecture.yml`.

To measure many users at once, or an LLM that fails, start the application on a
temporary database with a local stand-in for the LLM:

```sh
python scripts/load_test.py
python scripts/load_test.py --users 3 --mode hang
```

By default 30 users ask for a 20-question test at the same moment, with 2.3
seconds per LLM call. `--mode` is `normal`, `hang`, `429` or `402`, and
`--database-url` names another empty database, such as a PostgreSQL one. The
command exits with code 1 when a test takes 300 seconds or more, answers 500, or
brings neither a question nor an error, or when `GET /` takes a second or more.

`check_comments.py` fails when a Python or shell file of `mathutrice/`, `tests/`
or `scripts/` holds more comments and docstrings than
`lint-rules/comments-baseline.json` allows: none, for a file it does not list.
Tool directives such as `# noqa` and shebangs do not count. A decision goes into
[`docs/adr/`](docs/adr/), the meaning of a term into [`GLOSSARY.md`](GLOSSARY.md),
and a known shortcut into an issue. The baseline only goes down.

## Licence

MIT — see [`LICENSE`](LICENSE).
