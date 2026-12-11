from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

if TYPE_CHECKING:
    from collections.abc import Sequence

console = Console()
stderr_console = Console(file=sys.stderr)


def create_progress() -> Progress:
    """
    Create a rich progress indicator for long-running operations.

    Returns:
        Configured progress indicator

    """
    return Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=stderr_console,
    )


def print_error(message: str, suggestions: list[str] | None = None):
    """
    Print error message with optional suggestions.

    Args:
        message: Error message
        suggestions: List of suggestions to fix the error

    """
    error_panel = Panel(
        f"[red]{escape(message)}[/red]",
        title="[bold red]Error[/bold red]",
        border_style="red",
    )
    stderr_console.print(error_panel)

    if suggestions:
        stderr_console.print("\n[bold]Suggestions:[/bold]")
        for suggestion in suggestions:
            stderr_console.print(f"  • {escape(suggestion)}")


def print_success(message: str):
    """
    Print success message.

    Args:
        message: Success message

    """
    success_panel = Panel(
        f"[green]{escape(message)}[/green]",
        title="[bold green]Success[/bold green]",
        border_style="green",
    )
    stderr_console.print(success_panel)


def print_info(message: str):
    """
    Print informational message.

    Args:
        message: Informational message

    """
    info_panel = Panel(
        f"[blue]{escape(message)}[/blue]",
        title="[bold blue]Info[/bold blue]",
        border_style="blue",
    )
    stderr_console.print(info_panel)


def print_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """
    Print rows as a table on stdout, every cell taken literally (no markup).

    Args:
        headers: The column titles.
        rows: The cells, one sequence per row; mask them before calling.

    """
    table = Table(*(escape(h) for h in headers))
    for row in rows:
        table.add_row(*(escape(cell) for cell in row))
    console.print(table)


def print_step(message: str) -> None:
    """
    Print one progress line on stderr, taken literally (no markup).

    Args:
        message: The line; mask it before calling.

    """
    stderr_console.print(message, markup=False, highlight=False)
