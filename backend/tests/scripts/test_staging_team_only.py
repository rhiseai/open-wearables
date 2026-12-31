"""Staging's proxy refuses everyone but the team, Lucie and the vendors' own calls (RHISE-11120)."""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
SERVICES = yaml.safe_load((REPO / "deploy/docker-compose.yml").read_text())["services"]
LABELS = dict(label.split("=", 1) for label in SERVICES["traefik"]["labels"])
RULE = LABELS["traefik.http.routers.outsiders.rule"].replace("$$", "$")


def _open(path: str) -> bool:
    pattern = re.search(r"!PathRegexp\(`(.+)`\)$", RULE)
    assert pattern
    return re.search(pattern[1], path) is not None


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/providers/garmin/webhooks",
        "/api/v1/providers/whoop/webhooks",
        "/api/v1/oura/webhooks",
        "/api/v1/garmin/webhooks/push",
        "/api/v1/oauth/google/callback",
        "/api/v1/oauth/google_health/callback",
        "/api/v1/oauth/success",
        "/api/v1/oauth/error",
    ],
)
def test_vendor_calls_and_sign_in_returns_stay_open(path: str) -> None:
    assert _open(path)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/login",
        "/api/v1/users",
        "/api/v1/auth/login",
        "/api/v1/sdk/users/1/sync",
        "/api/v1/webhooks/endpoints",
        "/api/v1/oauth/providers",
        "/api/v1/oauth/google/authorize",
        "/api/v1/providers/whoop/webhooksx",
    ],
)
def test_everything_else_is_for_the_team(path: str) -> None:
    assert not _open(path)


def test_the_refusal_outranks_the_app_routes_and_lives_on_the_proxy() -> None:
    # A rollout runs the old and new app side by side: two versions of one router drop it.
    assert int(LABELS["traefik.http.routers.outsiders.priority"]) > 1000
    assert LABELS["traefik.http.routers.outsiders.middlewares"] == "refuse"
    assert LABELS["traefik.http.middlewares.refuse.ipallowlist.sourcerange"] == "255.255.255.255/32"
    for service in ("app", "frontend"):
        assert not any("outsiders" in label or "refuse" in label for label in SERVICES[service]["labels"])


def test_the_page_takes_the_same_callers_and_the_bare_refusal_stays_behind_it() -> None:
    page = dict(label.split("=", 1) for label in SERVICES["restricted-page"]["labels"])
    assert page["traefik.http.routers.restricted-page.rule"].replace("$$", "$") == RULE
    priority = int(page["traefik.http.routers.restricted-page.priority"])
    assert priority > int(LABELS["traefik.http.routers.outsiders.priority"])
    assert "restricted-page" in SERVICES["traefik"]["depends_on"]


def test_the_page_says_nothing_about_who_may_enter() -> None:
    html = (REPO / "deploy/staging/restricted-page/access-restricted.html").read_text()
    text = re.sub(r"<style>.*?</style>|<[^>]+>", " ", html, flags=re.S)
    assert set(text.split()) == {"Access", "restricted"}
