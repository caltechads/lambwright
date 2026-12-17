"""The ``show`` screen, driven with Textual 8.2.8's pilot."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from textual.widgets import ListItem, ListView, Static

from lambwright.cli.show import ShowApp
from lambwright.models.inspection import (
    FunctionSnapshot,
    SecretRead,
    VersionFact,
    VersionView,
)
from lambwright.services.live_move import LiveMove

if TYPE_CHECKING:
    from textual.pilot import Pilot

_WHEN = datetime(2026, 12, 15, 23, 1, 0, tzinfo=timezone.utc)
_MOVED = datetime(2026, 6, 1, 8, 30, 0, tzinfo=timezone.utc)
_IMAGE = "111.dkr.ecr.us-west-2.amazonaws.com/app@sha256:abc"
_PLAIN = "pinned-plaintext-value"


class Inspection:
    """Serves Version views and revealed Secrets from dictionaries."""

    def __init__(self, views, revealed=None):
        self.views = views
        self.revealed = revealed or {}
        self.version_calls: list[tuple[str, str]] = []
        self.reveal_calls: list[tuple[str, str]] = []

    def version(self, function_name, number):
        self.version_calls.append((function_name, number))
        return self.views[(function_name, number)]

    def reveal(self, snapshot, function_name, version):
        self.reveal_calls.append((function_name, version))
        return dict(self.revealed[(function_name, version)])


def _fact(number: str, published: datetime = _WHEN) -> VersionFact:
    return VersionFact(number=number, published=published)


def _view(**overrides) -> VersionView:
    fields = {
        "resolved_image_uri": _IMAGE,
        "image_uri": _IMAGE,
        "description": "desc",
        "command": ("app.handler",),
        "memory": 128,
        "timeout": 3,
        "ephemeral_storage": 512,
        "subnets": ("subnet-1",),
        "security_groups": ("sg-1",),
        "environment": {},
    }
    fields.update(overrides)
    return VersionView(**fields)


def _text(widget) -> str:
    content = widget.content if isinstance(widget, Static) else widget
    return str(content)


def _rows(pilot: Pilot, list_id: str) -> list[str]:
    view = pilot.app.query_one(list_id, ListView)
    return [_text(item.query_one(Static)) for item in view.query(ListItem)]


def _detail(pilot: Pilot) -> str:
    return _text(pilot.app.query_one("#detail", Static))


def _zone(pilot: Pilot) -> str:
    return _text(pilot.app.query_one("#zone", Static))


async def _settle(pilot: Pilot) -> None:
    """Wait until a Version read or a Secret read has painted."""
    await pilot.pause()
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def _run(app: ShowApp, steps) -> None:
    async def body() -> None:
        async with app.run_test(size=(120, 40)) as pilot:
            await _settle(pilot)
            await steps(pilot)

    asyncio.run(body())


def test_first_function_selects_its_live_version():
    """The first Function opens on the Version its alias points at."""
    older = datetime(2026, 12, 14, 1, 0, 0, tzinfo=timezone.utc)
    snapshots = (
        FunctionSnapshot(
            name="a",
            function_name="app-a-test",
            versions=(_fact("4"), _fact("2", older)),
            live_version="2",
        ),
        FunctionSnapshot(
            name="b",
            function_name="app-b-test",
            versions=(_fact("9"),),
            live_version="9",
        ),
    )
    inspection = Inspection(
        {
            ("app-a-test", "4"): _view(description="newer-four"),
            ("app-a-test", "2"): _view(description="live-two"),
            ("app-b-test", "9"): _view(description="other-function"),
        }
    )

    def check(pilot: Pilot) -> None:
        detail = _detail(pilot)
        assert "live-two" in detail
        assert "newer-four" not in detail
        assert "other-function" not in detail
        rows = _rows(pilot, "#versions")
        assert rows[1].split()[0] == "2"
        assert "live" in rows[1].split()
        assert "live" not in rows[0].split()
        highlighted = pilot.app.query_one("#versions", ListView).highlighted_child
        assert highlighted is not None
        assert _text(highlighted.query_one(Static)).split()[0] == "2"
        assert inspection.version_calls == [("app-a-test", "2")]

    async def steps(pilot: Pilot) -> None:
        check(pilot)

    _run(ShowApp(snapshots, inspection, str), steps)


def test_missing_alias_selects_the_newest_version():
    """A missing Alias keeps the Versions and opens the newest one."""
    error = "alias live does not exist on app-a-test"
    snapshot = FunctionSnapshot(
        name="a",
        function_name="app-a-test",
        versions=(
            _fact("5", datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)),
            _fact("4", datetime(2026, 12, 14, 2, 0, 0, tzinfo=timezone.utc)),
        ),
        live_version=None,
        error=error,
    )
    inspection = Inspection(
        {
            ("app-a-test", "5"): _view(description="newest-five"),
            ("app-a-test", "4"): _view(description="older-four"),
        }
    )

    async def steps(pilot: Pilot) -> None:
        rows = _rows(pilot, "#versions")
        assert [row.split()[0] for row in rows] == ["5", "4"]
        assert error in _rows(pilot, "#functions")[0]
        detail = _detail(pilot)
        assert error in detail
        assert "newest-five" in detail
        assert "older-four" not in detail
        highlighted = pilot.app.query_one("#versions", ListView).highlighted_child
        assert highlighted is not None
        assert _text(highlighted.query_one(Static)).startswith("5 ")

    _run(ShowApp((snapshot,), inspection, str), steps)


def test_secret_toggle_resets_when_the_version_changes():
    """Secret plaintext is shown on toggle and dropped when the Version changes."""

    def mask(text: str) -> str:
        return (
            text.replace(_PLAIN, "HIDDEN")
            .replace("desc-sentinel", "***")
            .replace("secret-sentinel", "***")
        )

    environment = {
        "TOKEN": "ssm:/app/token:3",
        "OTHER": "ssm:/app/other:3",
        "ODD": "ssm:/app/odd:1",
        "MODE": "on",
    }
    snapshot = FunctionSnapshot(
        name="a",
        function_name="app-a-test",
        versions=(
            _fact("3", datetime(2026, 12, 15, 4, 0, 0, tzinfo=timezone.utc)),
            _fact("2", datetime(2026, 12, 14, 4, 0, 0, tzinfo=timezone.utc)),
        ),
        live_version="3",
    )
    inspection = Inspection(
        {
            ("app-a-test", "3"): _view(
                description="desc-sentinel", environment=environment
            ),
            ("app-a-test", "2"): _view(
                description="other-desc",
                environment={"TOKEN": "ssm:/app/token:9", "MODE": "off"},
            ),
        },
        revealed={
            ("app-a-test", "3"): {
                "TOKEN": SecretRead(_PLAIN, False),
                "OTHER": SecretRead(
                    "Parameter version 3 does not exist. secret-sentinel", True
                ),
                "ODD": SecretRead("boom secret-sentinel", True),
            },
            ("app-a-test", "2"): {"TOKEN": SecretRead("other-plaintext", False)},
        },
    )
    app = ShowApp((snapshot,), inspection, mask)

    async def steps(pilot: Pilot) -> None:
        detail = _detail(pilot)
        assert "desc-sentinel" not in detail
        assert "ssm:/app/token:3" in detail
        assert _PLAIN not in detail
        assert "***" in detail
        await pilot.press("s")
        await _settle(pilot)
        detail = _detail(pilot)
        assert _PLAIN in detail
        assert "HIDDEN" not in detail
        assert "ssm:/app/token:3" in detail
        assert "Parameter version 3 does not exist." in detail
        assert "boom" in detail
        assert "secret-sentinel" not in detail
        assert app.revealed is True
        await pilot.press("tab")
        await pilot.press("down")
        await _settle(pilot)
        detail = _detail(pilot)
        assert _PLAIN not in detail
        assert "other-plaintext" not in detail
        assert "ssm:/app/token:9" in detail
        assert "ssm:/app/token:3" not in detail
        assert app.revealed is False
        assert inspection.reveal_calls == [("app-a-test", "3")]

    _run(app, steps)


def test_timezone_toggle_survives_a_version_change(monkeypatch):
    """``z`` switches the label to the zone key and keeps it across Versions."""
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        published = datetime(2026, 12, 15, 23, 1, 0, tzinfo=timezone.utc)
        snapshot = FunctionSnapshot(
            name="a",
            function_name="app-a-test",
            versions=(
                _fact("3", published),
                _fact("2", datetime(2026, 12, 14, 23, 1, 0, tzinfo=timezone.utc)),
            ),
            live_version="3",
        )
        inspection = Inspection(
            {
                ("app-a-test", "3"): _view(description="third"),
                ("app-a-test", "2"): _view(description="second"),
            }
        )
        app = ShowApp((snapshot,), inspection, str)

        async def steps(pilot: Pilot) -> None:
            assert _zone(pilot) == "UTC"
            assert "2026-12-15T23:01:00Z" in _rows(pilot, "#versions")[0]
            await pilot.press("z")
            await _settle(pilot)
            assert _zone(pilot) == "America/Los_Angeles"
            assert app.utc is False
            assert "2026-12-15T15:01:00" in _rows(pilot, "#versions")[0]
            assert "2026-12-15T23:01:00Z" not in _rows(pilot, "#versions")[0]
            await pilot.press("tab")
            await pilot.press("down")
            await _settle(pilot)
            assert _zone(pilot) == "America/Los_Angeles"
            assert app.utc is False
            assert "2026-12-14T15:01:00" in _rows(pilot, "#versions")[1]
            assert "second" in _detail(pilot)

        _run(app, steps)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_split_shows_the_weight_on_the_extra_version_only():
    """The extra Version shows its weight; the Live move stays on the primary."""
    moved = "2026-06-01T08:30:00Z"
    snapshot = FunctionSnapshot(
        name="a",
        function_name="app-a-test",
        versions=(
            _fact("3", datetime(2026, 12, 16, 1, 0, 0, tzinfo=timezone.utc)),
            _fact("2", datetime(2026, 12, 15, 1, 0, 0, tzinfo=timezone.utc)),
        ),
        live_version="2",
        routing={"3": 0.4},
        live_move=LiveMove(
            version_arn="arn:aws:lambda:us-west-2:1:function:app-a-test:2",
            at=_MOVED,
            actor="arn:aws:iam::1:user/deploy",
        ),
    )
    inspection = Inspection(
        {
            ("app-a-test", "3"): _view(description="extra"),
            ("app-a-test", "2"): _view(description="primary"),
        }
    )

    async def steps(pilot: Pilot) -> None:
        rows = {row.split()[0]: row.split() for row in _rows(pilot, "#versions")}
        assert "live" in rows["2"]
        assert "40%" not in rows["2"]
        assert "40%" in rows["3"]
        assert "live" not in rows["3"]
        assert moved in _detail(pilot)
        assert "arn:aws:iam::1:user/deploy" in _detail(pilot)
        await pilot.press("tab")
        await pilot.press("up")
        await _settle(pilot)
        detail = _detail(pilot)
        assert "extra" in detail
        assert moved not in detail
        assert "arn:aws:iam::1:user/deploy" not in detail
        assert moved not in " ".join(_rows(pilot, "#versions"))

    _run(ShowApp((snapshot,), inspection, str), steps)


def test_image_uri_is_hidden_when_it_matches_the_resolved_uri():
    """``Code.ImageUri`` is omitted when it equals ``Code.ResolvedImageUri``."""
    snapshot = FunctionSnapshot(
        name="a",
        function_name="app-a-test",
        versions=(_fact("2"),),
        live_version="2",
    )
    inspection = Inspection(
        {("app-a-test", "2"): _view(resolved_image_uri=_IMAGE, image_uri=_IMAGE)}
    )

    async def steps(pilot: Pilot) -> None:
        detail = _detail(pilot)
        assert detail.count(_IMAGE) == 1
        assert "Code.ResolvedImageUri" in detail
        assert "Code.ImageUri" not in detail

    _run(ShowApp((snapshot,), inspection, str), steps)


def test_quit_exits_the_app():
    """``q`` exits the screen with code 0."""
    snapshot = FunctionSnapshot(
        name="a",
        function_name="app-a-test",
        versions=(_fact("1"),),
        live_version="1",
    )
    app = ShowApp((snapshot,), Inspection({("app-a-test", "1"): _view()}), str)

    async def steps(pilot: Pilot) -> None:
        await pilot.press("q")
        assert pilot.app.return_code == 0

    _run(app, steps)
