from alembic import context
from sqlmodel import SQLModel

import mathutrice.models  # noqa: F401
from mathutrice import rag


def belongs_to_the_models(name, kind, parents):
    return kind != "table" or name != rag.TABLE


def run(connection):
    context.configure(
        connection=connection,
        target_metadata=SQLModel.metadata,
        render_as_batch=True,
        include_name=belongs_to_the_models,
    )

    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")

if connection is not None:
    run(connection)
else:
    from mathutrice.database import engine

    with engine.connect() as connection:
        run(connection)
