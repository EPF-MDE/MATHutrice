import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, inspect, text

SCHEMAS = Path(__file__).parent / "database_of_pr_111"

USER = "a" * 32
NOTION = "b" * 32
COMPETENCE = "c" * 32
CONVERSATION = "d" * 32
ROWS = [
    "INSERT INTO user_ (sso_id, created_at, role, email, name) VALUES "
    f"('{USER}', '2026-12-01 08:00:00', 'Student', 'alice@epfedu.fr', 'Alice')",
    "INSERT INTO notion VALUES "
    f"('{NOTION}', 'trigonometrie', 'Titre corrigé à la main', 'Description')",
    "INSERT INTO competence VALUES "
    f"('{COMPETENCE}', 'ANCIEN-1', 'Compétence retirée du code', 'L1', '{NOTION}')",
    "INSERT INTO progression VALUES "
    f"('{'e' * 32}', 0.75, NULL, 'L1', 3, '{COMPETENCE}', '{USER}')",
    "INSERT INTO conversation VALUES "
    f"('{CONVERSATION}', 'chat_libre', 'active', '2026-12-01 08:00:00', "
    f"'2026-12-01 08:00:00', 'Trigonométrie', NULL, '{USER}')",
    "INSERT INTO message VALUES "
    f"('{'f' * 32}', 'user', 'Bonjour', '2026-12-01 08:00:00', '{CONVERSATION}')",
]

TRIAL_MIGRATION = """
import sqlalchemy as sa
from alembic import op

revision = "trial"
down_revision = {head!r}
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_", sa.Column("trial", sa.String(), server_default="vide"))
"""


def execute(engine, statements):
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


@pytest.fixture
def start(app, engine, monkeypatch):
    monkeypatch.setattr(app, "engine", engine)

    def start():
        with TestClient(app.app, follow_redirects=False) as browser:
            assert browser.get("/dev/login").status_code == 200

    return start


@pytest.fixture
def database_of_pr_111(engine):
    schema = (SCHEMAS / f"{engine.dialect.name}.sql").read_text()
    execute(engine, [s for s in schema.split(";") if s.strip()])
    execute(engine, ROWS)


def rows(engine):
    with engine.connect() as connection:
        return {
            table: {
                tuple(row)
                for row in connection.execute(text(f'SELECT * FROM "{table}"'))
            }
            for table in inspect(engine).get_table_names()
        }


def schema(engine):
    inspector = inspect(engine)
    return {
        table: {
            "columns": {
                column["name"]: (
                    str(column["type"]),
                    column["nullable"],
                    column["default"],
                )
                for column in inspector.get_columns(table)
            },
            "primary key": inspector.get_pk_constraint(table)["constrained_columns"],
            "foreign keys": sorted(
                (key["constrained_columns"], key["referred_table"], key["referred_columns"])
                for key in inspector.get_foreign_keys(table)
            ),
            "unique": sorted(
                (key["column_names"], key["name"] or "")
                for key in inspector.get_unique_constraints(table)
            ),
            "indexes": sorted(
                (index["name"], index["column_names"], bool(index["unique"]))
                for index in inspector.get_indexes(table)
            ),
        }
        for table in inspector.get_table_names()
        if table != "alembic_version"
    }


def test_the_app_starts_on_an_empty_database_and_records_its_version(start, engine):
    start()

    stored = rows(engine)
    assert len(stored["alembic_version"]) == 1
    assert len(stored["notion"]) == 7


def test_the_app_adopts_a_database_of_pr_111_without_changing_a_row(
    start, engine, database_of_pr_111
):
    before, schema_before = rows(engine), schema(engine)

    start()

    after = rows(engine)
    assert len(after["alembic_version"]) == 1
    assert schema(engine) == schema_before
    assert {table: kept - after[table] for table, kept in before.items()} == {
        table: set() for table in before
    }
    for table in ("progression", "conversation", "message"):
        assert after[table] == before[table]


def test_a_competence_new_in_the_code_reaches_an_adopted_database(
    start, engine, database_of_pr_111
):
    from mathutrice.referentiel import REFERENTIEL

    start()

    in_code = {c["code"] for n in REFERENTIEL.values() for c in n["competences"]}
    in_database = {row[1] for row in rows(engine)["competence"]}
    assert in_database == in_code | {"ANCIEN-1"}


def test_a_second_start_changes_no_row(start, engine, database_of_pr_111):
    start()
    before = rows(engine)
    assert before["alembic_version"]

    start()

    assert rows(engine) == before


def test_a_migration_that_adds_a_column_keeps_every_row(
    start, engine, database_of_pr_111, monkeypatch, tmp_path
):
    from mathutrice import migrations

    start()
    before = rows(engine)
    ((head,),) = before["alembic_version"]
    directory = tmp_path / "migrations"
    shutil.copytree(migrations.DIRECTORY, directory)
    (directory / "versions" / "trial.py").write_text(TRIAL_MIGRATION.format(head=head))
    monkeypatch.setattr(migrations, "DIRECTORY", directory)

    start()

    after = rows(engine)
    assert after.pop("alembic_version") == {("trial",)}
    assert after.pop("user_") == {row + ("vide",) for row in before["user_"]}
    assert after == {t: before[t] for t in before if t not in ("alembic_version", "user_")}


def test_the_migrations_build_the_tables_the_models_describe(app, engine):
    from mathutrice import migrations

    migrations.upgrade(engine)
    migrated = schema(engine)
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)

    assert migrated == schema(engine)
