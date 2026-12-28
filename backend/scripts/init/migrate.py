#!/usr/bin/env python3
"""Apply the migrations, unless a newer release has already migrated the database.

The previous image runs on a newer schema while a release rolls out and after a rollback. `alembic upgrade head`
exits there, because it does not know the newer revision, and the API would not start.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import ResolutionError
from sqlalchemy import Engine

from app.database import engine
from app.utils.structured_logging import get_logger

logger = get_logger("app.scripts.migrate")

_ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"


def unknown_revisions(script: ScriptDirectory, applied: tuple[str, ...]) -> list[str]:
    """The revisions the database is at that this code has no migration for."""
    unknown = []
    for revision in applied:
        try:
            script.revision_map.get_revision(revision)
        except ResolutionError:
            unknown.append(revision)
    return unknown


def migrate(db_engine: Engine = engine) -> bool:
    """Upgrade to head; returns False when a newer release owns the schema and nothing was run."""
    config = Config(str(_ALEMBIC_INI))
    with db_engine.connect() as connection:
        applied = MigrationContext.configure(connection).get_current_heads()
    if unknown := unknown_revisions(ScriptDirectory.from_config(config), applied):
        logger.warning(
            "Database was migrated by a newer release, migrations skipped",
            action="migrations_skipped",
            unknown_revisions=unknown,
        )
        return False
    command.upgrade(config, "head")
    return True


if __name__ == "__main__":
    migrate()
