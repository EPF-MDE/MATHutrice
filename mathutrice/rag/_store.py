import sys

from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from ._embedding import DIMENSIONS

TABLE = "course_passage"


def rebuild(engine, passages, vectors, model):
    rows = [
        {
            "notion_key": passage.notion_key,
            "source": passage.source,
            "position": passage.position,
            "text": passage.text,
            "model": model,
            "embedding": str(list(vector)),
        }
        for passage, vector in zip(passages, vectors, strict=True)
    ]

    with engine.begin() as connection:
        _create_extension(connection)
        connection.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
        connection.execute(
            text(
                f"CREATE TABLE {TABLE} ("
                "id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                "notion_key text NOT NULL, source text NOT NULL, "
                "position integer NOT NULL, text text NOT NULL, "
                f"model text NOT NULL, embedding vector({DIMENSIONS}) NOT NULL)"
            )
        )
        connection.execute(
            text(
                f"INSERT INTO {TABLE} "
                "(notion_key, source, position, text, model, embedding) VALUES "
                "(:notion_key, :source, :position, :text, :model, "
                "CAST(:embedding AS vector))"
            ),
            rows,
        )


def _create_extension(connection):
    try:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except DBAPIError as error:
        cause = str(error.orig).splitlines()[0]
        sys.exit(
            f"The pgvector extension could not be created ({cause}): with pgvector "
            "installed on the server, an administrator runs "
            "`CREATE EXTENSION vector` once in this database"
        )


def exists(connection):
    return inspect(connection).has_table(TABLE)


def models(connection):
    return list(
        connection.execute(text(f"SELECT DISTINCT model FROM {TABLE}")).scalars()
    )


def count(connection):
    return connection.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one()


def nearest(connection, notion_key, vector, limit):
    return list(
        connection.execute(
            text(
                f"SELECT text FROM {TABLE} WHERE notion_key = :notion_key "
                "ORDER BY embedding <=> CAST(:vector AS vector), id LIMIT :limit"
            ),
            {"notion_key": notion_key, "vector": str(list(vector)), "limit": limit},
        ).scalars()
    )
