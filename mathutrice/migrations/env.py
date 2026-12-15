from alembic import context
from sqlmodel import SQLModel

import mathutrice.models  # noqa: F401


def run(connection):
    context.configure(
        connection=connection,
        target_metadata=SQLModel.metadata,
        render_as_batch=True,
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
