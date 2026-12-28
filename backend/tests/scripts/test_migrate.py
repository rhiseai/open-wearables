from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import Engine

from scripts.init import migrate as script


@pytest.fixture
def upgrade(mocker: MockerFixture) -> MagicMock:
    return mocker.patch.object(script.command, "upgrade", autospec=True)


def _applied(mocker: MockerFixture, *revisions: str) -> None:
    context = mocker.patch.object(script.MigrationContext, "configure", autospec=True).return_value
    context.get_current_heads.return_value = revisions


@pytest.mark.parametrize("revisions", [(), ("a7d4c2e19b60",)], ids=["empty_database", "older_schema"])
def test_upgrades_a_schema_this_release_knows(
    engine: Engine, mocker: MockerFixture, upgrade: MagicMock, revisions: tuple[str, ...]
) -> None:
    _applied(mocker, *revisions)

    assert script.migrate(engine) is True

    assert upgrade.call_args.args[1] == "head"


@pytest.mark.parametrize(
    "revisions", [("ffffffffffff",), ("a7d4c2e19b60", "ffffffffffff")], ids=["finished", "stopped_midway"]
)
def test_starts_on_a_schema_a_newer_release_migrated(
    engine: Engine, mocker: MockerFixture, upgrade: MagicMock, revisions: tuple[str, ...]
) -> None:
    _applied(mocker, *revisions)

    assert script.migrate(engine) is False

    upgrade.assert_not_called()
