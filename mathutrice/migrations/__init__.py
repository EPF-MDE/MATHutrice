from pathlib import Path

from alembic import command
from alembic.config import Config

__all__ = ["DIRECTORY", "upgrade"]

DIRECTORY = Path(__file__).parent


def upgrade(engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(DIRECTORY).replace("%", "%%"))

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
