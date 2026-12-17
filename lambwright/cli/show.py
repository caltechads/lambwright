"""``show``: a read-only screen of one Environment's Functions and Versions."""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import click
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.widgets import ListItem, ListView, Static

from lambwright.services.gateway import (
    BotocraftGateway,
    BotocraftParameterGateway,
    BotocraftStateGateway,
)
from lambwright.services.inspection import InspectionService, initial_version
from lambwright.services.secret_pinner import SSM_REFERENCE

from .cli import cli
from .options import EXIT_CONFIG, _apply, _build_specs, _common, _Redactor, _run
from .utils import stderr_console

#: How close a percent must be to a whole number to print without a decimal.
_WHOLE_PERCENT = 1e-4

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import ClassVar

    from lambwright.models.config import FunctionSpec
    from lambwright.models.inspection import (
        FunctionSnapshot,
        SecretRead,
        VersionFact,
        VersionView,
    )


def _clock(moment: datetime, utc: bool) -> str:
    """
    Render one timestamp in UTC or in the machine zone.

    Args:
        moment: An aware time.
        utc: True to render UTC with a ``Z`` suffix.

    Returns:
        ``YYYY-MM-DDTHH:MM:SSZ`` in UTC, or the same clock in the local zone.

    """
    if utc:
        shown = moment.astimezone(timezone.utc)
        return shown.strftime("%Y-%m-%dT%H:%M:%SZ")
    return moment.astimezone().strftime("%Y-%m-%dT%H:%M:%S")


def _zone_name() -> str:
    """
    Return the machine zone key, or its ``tzname`` when the key is unknown.

    Returns:
        ``America/Los_Angeles`` when that key is known, otherwise ``tzname``.

    """
    current = datetime.now().astimezone()
    tz = current.tzinfo
    key = getattr(tz, "key", None)
    if isinstance(key, str) and key:
        return key
    configured = os.environ.get("TZ")
    if configured:
        name = configured.removeprefix(":")
        if name:
            return name
    parts = Path("/etc/localtime").resolve().parts
    if "zoneinfo" in parts:
        index = len(parts) - 1 - parts[::-1].index("zoneinfo")
        zone = "/".join(parts[index + 1 :])
        if zone:
            return zone
    if tz is not None:
        zone_name = tz.tzname(current)
        if zone_name:
            return zone_name
    return "local"


def _weight(value: float) -> str:
    """
    Render an Alias weight as a percent.

    Args:
        value: The extra Version's weight, such as ``0.4``.

    Returns:
        ``40%`` for ``0.4``.

    """
    percent = value * 100
    nearest = round(percent)
    if abs(percent - nearest) < _WHOLE_PERCENT:
        return f"{nearest:.0f}%"
    return f"{percent:.1f}%"


class FocusText(Static):
    """A text pane Tab can focus, used for the detail and a missing list."""

    #: Tab moves through the three panes, including this text.
    can_focus = True


class VersionItem(ListItem):
    """
    One Version row: number, published time, live badge and weight.

    Args:
        number: The Version number.
        label: The masked row text.

    """

    def __init__(self, number: str, label: str) -> None:
        """
        Show one Version's row text.

        Args:
            number: The Version number.
            label: The masked row text.

        """
        super().__init__(Static(label, markup=False))
        #: The Version number this row represents.
        self.number = number


class ShowApp(App[None]):
    """
    Read-only screen of one Environment's Functions and one open Version.

    The screen draws a snapshot. Opening a Version calls ``inspection.version``.
    ``s`` calls ``inspection.reveal``. Revealed plaintext is not masked.

    Args:
        snapshot: One row per Function, in config order.
        inspection: Reads a Version and the pinned Secrets on it.
        mask: Masks every rendered string except revealed Secret plaintext.

    """

    #: ``q`` quits, ``z`` switches the clock, and ``s`` reveals Secrets.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "quit", "Quit", priority=True),
        Binding("z", "toggle_zone", "UTC or local", priority=True),
        Binding("s", "toggle_secrets", "Secrets", priority=True),
    ]

    #: Three columns under a one-line zone label.
    CSS = """
    #zone { height: 1; }
    #columns { height: 1fr; }
    #functions { width: 1fr; }
    #versions { width: 1fr; }
    #detail { width: 2fr; }
    """

    def __init__(
        self,
        snapshot: Sequence[FunctionSnapshot],
        inspection: InspectionService,
        mask: Callable[[str], str],
    ) -> None:
        """
        Keep the snapshot, the reader and the mask.

        Args:
            snapshot: One row per Function, in config order.
            inspection: Reads a Version and the pinned Secrets on it.
            mask: Masks every rendered string except revealed Secret plaintext.

        """
        super().__init__()
        #: The startup snapshot, in config order.
        self.snapshot = tuple(snapshot)
        #: Reads one Version and its pinned Secrets.
        self._inspection = inspection
        #: Masks every rendered string except revealed Secret plaintext.
        self._mask = mask
        #: True when clocks are UTC. Local is the machine zone.
        self.utc = True
        #: True when Secret plaintext for the open Version is on screen.
        self.revealed = False
        #: Decrypted Secrets for the open Version. Empty when they are hidden.
        self._revealed: dict[str, SecretRead] = {}
        #: Index of the Function on screen.
        self._function_index = 0
        #: The Version number on screen, or None when that Function has none.
        self._version = _initial(self.snapshot)
        #: The open Version, once its read has returned.
        self._view: VersionView | None = None
        #: Function index and Version number of ``_view``.
        self._view_key: tuple[int, str] | None = None
        #: The Version read in flight, so a repeat highlight does not read again.
        self._pending: tuple[int, str] | None = None
        #: Ignore list highlights while the Version list is rebuilt.
        self._suspend = False
        #: Drops a Secret read that returns after the Version changed.
        self._reveal_token = 0

    def compose(self) -> ComposeResult:
        """
        Lay out the zone label and the three panes.

        Yields:
            The zone, the Function list, the Version list and the detail pane.

        """
        yield Static(self._zone_label(), id="zone", markup=False)
        with Horizontal(id="columns"):
            yield ListView(*self._function_items(), id="functions")
            yield self._version_widget(self._current())
            yield FocusText("", id="detail", markup=False)

    def on_mount(self) -> None:
        """Open the first Function's selected Version, or its error."""
        if self._version is None:
            self._paint_detail()
            return
        self._start_version_load()

    async def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        """
        Follow the highlighted Function or Version.

        Args:
            event: The list whose highlight changed.

        """
        if self._suspend:
            return
        listed = event.list_view
        if listed.id == "functions":
            await self._activate_function(listed.index)
            return
        if listed.id == "versions":
            self._activate_version(event.item)

    def action_toggle_zone(self) -> None:
        """Switch clocks between UTC and the machine zone."""
        self.utc = not self.utc
        self.query_one("#zone", Static).update(self._zone_label())
        self._refresh_version_labels()
        if self._pending is None:
            self._paint_detail()

    def action_toggle_secrets(self) -> None:
        """Reveal the open Version's Secrets, or hide them again."""
        if self.revealed:
            self._drop_reveal()
            self._paint_detail()
            return
        if self._version is None or self._view is None:
            return
        snap = self._current()
        if snap is None:
            return
        self._reveal_token += 1
        token = self._reveal_token
        number = self._version
        self.query_one("#detail", Static).update(self._mask("…"))
        self.run_worker(
            self._reveal(snap, number, token),
            group="reveal",
            exclusive=True,
            exit_on_error=False,
        )

    def _current(self) -> FunctionSnapshot | None:
        """
        Return the Function on screen.

        Returns:
            That row, or None when the snapshot is empty.

        """
        if not self.snapshot:
            return None
        return self.snapshot[self._function_index]

    def _zone_label(self) -> str:
        """
        Return the masked clock label.

        Returns:
            ``UTC`` or the machine zone key.

        """
        name = "UTC" if self.utc else _zone_name()
        return self._mask(name)

    def _function_items(self) -> list[ListItem]:
        """
        Build the Function rows.

        Returns:
            One row per Function. An error is on that row.

        """
        return [
            ListItem(Static(self._function_label(snap), markup=False))
            for snap in self.snapshot
        ]

    def _function_label(self, snap: FunctionSnapshot) -> str:
        """
        Return one Function's row text.

        Args:
            snap: That Function's snapshot.

        Returns:
            The name, and the error when the row has one.

        """
        if snap.error:
            return self._mask(f"{snap.name}  {snap.error}")
        return self._mask(snap.name)

    def _version_widget(self, snap: FunctionSnapshot | None) -> ListView | FocusText:
        """
        Build the middle pane for one Function.

        Args:
            snap: The Function, or None when the snapshot is empty.

        Returns:
            The Version list, or the error when the Function has no Versions.

        """
        if snap is None or not snap.versions:
            message = "" if snap is None else self._mask(snap.error or "")
            return FocusText(message, id="versions", markup=False)
        return ListView(
            *self._version_items(snap),
            id="versions",
            initial_index=self._selected_index(snap),
        )

    def _version_items(self, snap: FunctionSnapshot) -> list[VersionItem]:
        """
        Build the Version rows, newest first.

        Args:
            snap: The Function whose Versions are showing.

        Returns:
            One row per published Version.

        """
        return [
            VersionItem(fact.number, self._version_label(snap, fact))
            for fact in snap.versions
        ]

    def _version_label(self, snap: FunctionSnapshot, fact: VersionFact) -> str:
        """
        Return one Version's row text.

        Args:
            snap: The Function that published the Version.
            fact: The Version and its published time.

        Returns:
            The number, the clock, ``live`` on the Alias primary, and a weight.

        """
        parts = [fact.number, _clock(fact.published, self.utc)]
        if fact.number == snap.live_version:
            parts.append("live")
        weight = snap.routing.get(fact.number)
        if weight is not None:
            parts.append(_weight(weight))
        return self._mask("  ".join(parts))

    def _selected_index(self, snap: FunctionSnapshot) -> int:
        """
        Return the list index of the Version on screen.

        Args:
            snap: The Function whose Versions are showing.

        Returns:
            The index of ``_version``, or ``0`` when it is absent.

        """
        for index, fact in enumerate(snap.versions):
            if fact.number == self._version:
                return index
        return 0

    async def _activate_function(self, index: int | None) -> None:
        """
        Open another Function and drop any revealed Secrets.

        Args:
            index: The highlighted Function, or None when the list is empty.

        """
        if index is None or index == self._function_index:
            return
        self._function_index = index
        self._drop_reveal()
        self._view = None
        self._view_key = None
        self._pending = None
        snap = self.snapshot[index]
        self._version = initial_version(snap)
        await self._mount_versions(snap)

    def _activate_version(self, item: ListItem | None) -> None:
        """
        Open the highlighted Version and drop revealed Secrets when it changes.

        Args:
            item: The highlighted row, or None when the list is empty.

        """
        if self._suspend or not isinstance(item, VersionItem):
            return
        key = (self._function_index, item.number)
        if key in (self._view_key, self._pending):
            return
        if item.number != self._version:
            self._drop_reveal()
            self._view = None
            self._view_key = None
        self._version = item.number
        self._start_version_load()

    async def _mount_versions(self, snap: FunctionSnapshot) -> None:
        """
        Replace the middle pane with this Function's Versions or its error.

        Args:
            snap: The Function now on screen.

        """
        self._suspend = True
        try:
            await self._replace_versions(snap)
        finally:
            self._suspend = False
        if snap.versions:
            self._start_version_load()
            return
        self.workers.cancel_group(self, "version")
        self._paint_detail()

    async def _replace_versions(self, snap: FunctionSnapshot) -> None:
        """
        Mount the Version list, or the error that replaces it.

        Args:
            snap: The Function now on screen.

        """
        columns = self.query_one("#columns")
        current = self.query_one("#versions")
        if not snap.versions:
            self._version = None
            self._view = None
            self._view_key = None
            self._pending = None
            if isinstance(current, ListView):
                await current.remove()
                await columns.mount(self._version_widget(snap), before="#detail")
                return
            if isinstance(current, Static):
                current.update(self._mask(snap.error or ""))
            return
        if isinstance(current, ListView):
            await current.clear()
            await current.extend(self._version_items(snap))
            current.index = self._selected_index(snap)
            return
        await current.remove()
        await columns.mount(self._version_widget(snap), before="#detail")

    def _refresh_version_labels(self) -> None:
        """Rewrite Version rows after the clock switches."""
        current = self.query_one("#versions")
        if not isinstance(current, ListView):
            return
        snap = self._current()
        if snap is None:
            return
        facts = {fact.number: fact for fact in snap.versions}
        for item in current.query(VersionItem):
            fact = facts.get(item.number)
            if fact is not None:
                item.query_one(Static).update(self._version_label(snap, fact))

    def _start_version_load(self) -> None:
        """Read the open Version and show a busy mark until it returns."""
        snap = self._current()
        number = self._version
        if snap is None or number is None:
            self._view = None
            self._paint_detail()
            return
        key = (self._function_index, number)
        if key in (self._pending, self._view_key):
            return
        self._pending = key
        self.query_one("#detail", Static).update(self._mask("…"))
        self.run_worker(
            self._load_version(snap.function_name, number, key),
            group="version",
            exclusive=True,
            exit_on_error=False,
        )

    async def _load_version(
        self, function_name: str, number: str, key: tuple[int, str]
    ) -> None:
        """
        Read one Version off the UI thread, then paint it.

        Args:
            function_name: The Lambda function name.
            number: The published Version number.
            key: The Function index and Version this read is for.

        """
        try:
            view = await asyncio.to_thread(
                self._inspection.version, function_name, number
            )
        except Exception as exc:  # noqa: BLE001
            self._show_read_error(key, exc)
            return
        self._show_version(key, view)

    def _show_version(self, key: tuple[int, str], view: VersionView) -> None:
        """
        Paint a Version when it is still the one on screen.

        Args:
            key: The Function index and Version this read is for.
            view: The image and configuration.

        """
        if (self._function_index, self._version) != key:
            return
        self._pending = None
        self._view = view
        self._view_key = key
        self._paint_detail()

    def _show_read_error(self, key: tuple[int, str], exc: Exception) -> None:
        """
        Paint a failed Version read when it is still the one on screen.

        Args:
            key: The Function index and Version this read is for.
            exc: The failure from ``inspection.version``.

        """
        if (self._function_index, self._version) != key:
            return
        self._pending = None
        self._view = None
        self._view_key = None
        snap = self._current()
        lines = []
        if snap is not None and snap.error:
            lines.append(self._mask(snap.error))
        lines.append(self._mask(str(exc)))
        self.query_one("#detail", Static).update("\n".join(lines))

    async def _reveal(self, snap: FunctionSnapshot, number: str, token: int) -> None:
        """
        Read pinned Secrets off the UI thread, then paint them.

        Args:
            snap: The Function on screen.
            number: The open Version number.
            token: Drops this read when a later toggle or Version wins.

        """
        try:
            revealed = await asyncio.to_thread(
                self._inspection.reveal, snap, snap.function_name, number
            )
        except Exception as exc:  # noqa: BLE001
            self._show_reveal_error(token, exc)
            return
        self._show_revealed(token, revealed)

    def _show_revealed(self, token: int, revealed: dict[str, SecretRead]) -> None:
        """
        Paint revealed Secrets when this toggle is still current.

        Args:
            token: The toggle generation that started the read.
            revealed: One read per Secret. A failed read is masked.

        """
        if token != self._reveal_token:
            return
        self._revealed = revealed
        self.revealed = True
        self._paint_detail()

    def _show_reveal_error(self, token: int, exc: Exception) -> None:
        """
        Paint a failed Secret read and leave the toggle off.

        Args:
            token: The toggle generation that started the read.
            exc: The failure from ``inspection.reveal``.

        """
        if token != self._reveal_token:
            return
        self.revealed = False
        self._revealed = {}
        snap = self._current()
        lines = [self._detail_text()] if snap is not None else []
        lines.append(self._mask(str(exc)))
        self.query_one("#detail", Static).update("\n".join(lines))

    def _drop_reveal(self) -> None:
        """Hide Secret plaintext and ignore a read still in flight."""
        self.revealed = False
        self._revealed = {}
        self._reveal_token += 1
        self.workers.cancel_group(self, "reveal")

    def _paint_detail(self) -> None:
        """Replace the detail pane with the open Version, or the row error."""
        self.query_one("#detail", Static).update(self._detail_text())

    def _detail_text(self) -> str:
        """
        Return the detail pane text.

        Returns:
            The error when the Function has no Versions, otherwise the open
            Version's image, configuration, environment and Live move.

        """
        snap = self._current()
        if snap is None:
            return ""
        if not snap.versions:
            return self._mask(snap.error or "")
        lines: list[str] = []
        if snap.error:
            lines.append(self._mask(snap.error))
        view = self._view
        if view is None:
            return "\n".join(lines)
        if view.error:
            lines.append(self._mask(view.error))
        lines.extend(self._configuration_lines(view))
        lines.extend(self._environment_lines(view))
        lines.extend(self._move_lines(snap))
        return "\n".join(lines)

    def _configuration_lines(self, view: VersionView) -> list[str]:
        """
        Return the image and configuration lines.

        Args:
            view: The open Version.

        Returns:
            Masked lines. ``Code.ImageUri`` is included only when it differs.

        """
        lines = [self._mask(f"Code.ResolvedImageUri: {view.resolved_image_uri}")]
        if view.image_uri != view.resolved_image_uri:
            lines.append(self._mask(f"Code.ImageUri: {view.image_uri}"))
        command = " ".join(view.command) if view.command else "-"
        subnets = ", ".join(view.subnets) if view.subnets else "-"
        groups = ", ".join(view.security_groups) if view.security_groups else "-"
        lines.append(self._mask(f"description: {view.description}"))
        lines.append(self._mask(f"command: {command}"))
        lines.append(self._mask(f"memory: {view.memory}"))
        lines.append(self._mask(f"timeout: {view.timeout}"))
        lines.append(self._mask(f"ephemeral storage: {view.ephemeral_storage}"))
        lines.append(self._mask(f"subnets: {subnets}"))
        lines.append(self._mask(f"security groups: {groups}"))
        return lines

    def _environment_lines(self, view: VersionView) -> list[str]:
        """
        Return environment rows.

        Args:
            view: The open Version.

        Returns:
            A Secret's key and pin, plus plaintext or a pin error when revealed.
            Every other value is ``***``.

        """
        lines = []
        for key, value in view.environment.items():
            if SSM_REFERENCE.match(value):
                lines.append(self._secret_line(key, value))
            else:
                lines.append(self._mask(f"{key}  ***"))
        return lines

    def _secret_line(self, key: str, pin: str) -> str:
        """
        Return one Secret row.

        Args:
            key: The environment variable name.
            pin: The ``ssm:`` reference stored on the Version.

        Returns:
            The masked key and pin. Revealed plaintext is appended raw. A pin
            error is appended after the mask.

        """
        shown = f"{self._mask(key)}  {self._mask(pin)}"
        if not self.revealed or key not in self._revealed:
            return shown
        extra = self._revealed[key]
        if extra.failed:
            return f"{shown}  {self._mask(extra.text)}"
        return f"{shown}  {extra.text}"

    def _move_lines(self, snap: FunctionSnapshot) -> list[str]:
        """
        Return the Live move when it names the open Version and that is live.

        Args:
            snap: The Function on screen.

        Returns:
            The time, and the caller when one was recorded. Empty otherwise.

        """
        move = snap.live_move
        if move is None or self._version != snap.live_version:
            return []
        lines = [self._mask(f"live move: {_clock(move.at, self.utc)}")]
        if move.actor:
            lines.append(self._mask(f"caller: {move.actor}"))
        return lines


def _initial(snapshot: tuple[FunctionSnapshot, ...]) -> str | None:
    """
    Choose the Version the screen opens.

    Args:
        snapshot: The startup rows.

    Returns:
        The live Version of the first Function, or its newest, or None.

    """
    if not snapshot:
        return None
    return initial_version(snapshot[0])


def _read_snapshot(
    service: InspectionService,
    specs: Sequence[FunctionSpec],
    mask: Callable[[str], str],
) -> tuple[FunctionSnapshot, ...]:
    """
    Read every Function, advancing one progress step per Function.

    Args:
        service: The inspection service.
        specs: The Functions for this Environment.
        mask: Masks the Function name on the progress bar.

    Returns:
        One snapshot per Function, in ``specs`` order.

    """
    with Progress(
        TextColumn("{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        console=stderr_console,
    ) as progress:
        task = progress.add_task("Reading Functions", total=len(specs))

        def advance(function_name: str) -> None:
            progress.update(task, description=mask(function_name))
            progress.advance(task)

        return service.snapshot(specs, advance)


@cli.command(help="Open a full-screen view of each Function's Versions.")
@_apply(_common)
def show(environment: str, config_file: str, only: tuple[str, ...]) -> None:
    """
    Open the Version screen for one Environment.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    redactor = _Redactor()

    def go() -> None:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            click.echo("show needs a terminal; use lambwright status", err=True)
            raise SystemExit(EXIT_CONFIG)
        resolved = _build_specs(
            environment, config_file, only, BotocraftStateGateway(), redactor
        )
        env = resolved.environment
        service = InspectionService(
            BotocraftGateway(env.profile, env.region),
            BotocraftParameterGateway(env.profile, env.region),
        )
        rows = _read_snapshot(service, resolved.specs, redactor.mask)
        ShowApp(rows, service, redactor.mask).run()

    _run(go, redactor)
