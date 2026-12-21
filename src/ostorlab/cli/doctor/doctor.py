"""Doctor command: check that this machine can run scans and show how to fix what is missing."""

import json
from collections.abc import Sequence

import click
from rich import text as rich_text

from ostorlab.cli import console as cli_console
from ostorlab.cli.rootcli import rootcli
from ostorlab.doctor import check
from ostorlab.doctor import doctor as doctor_runner

console = cli_console.Console()

_MARKERS = {
    check.Status.OK: ("[✓]", "green"),
    check.Status.WARNING: ("[!]", "yellow"),
    check.Status.ERROR: ("[✗]", "red"),
}


def render(results: Sequence[check.CheckResult]) -> None:
    """Print the results like `flutter doctor`: one line per category, then the fix of each problem."""
    for result in results:
        marker, color = _MARKERS[result.status]
        line = rich_text.Text()
        line.append(marker, style=f"bold {color}")
        line.append(f" {result.name}: {result.summary}")
        console.print(line)
        if result.status != check.Status.OK:
            for detail in result.details:
                console.print(rich_text.Text(f"    • {detail}"))
            if result.fix is not None:
                console.print(rich_text.Text(f"    → {result.fix}", style=color))

    issues = [result for result in results if result.status != check.Status.OK]
    console.print(rich_text.Text(""))
    if len(issues) == 0:
        console.print(rich_text.Text("• No issues found!", style="bold green"))
    else:
        console.print(
            rich_text.Text(
                f"! Doctor found issues in {len(issues)} "
                f"{'category' if len(issues) == 1 else 'categories'}.",
                style="bold yellow",
            )
        )


@rootcli.command()
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Print the results as JSON.",
)
def doctor(as_json: bool) -> None:
    """Check that this machine can run scans, and show how to fix what is missing.

    Exits with code 1 when a problem blocks scans.
    """
    results = doctor_runner.run_checks()
    if as_json is True:
        click.echo(json.dumps([result.to_dict() for result in results], indent=2))
    else:
        render(results)
    if doctor_runner.has_errors(results) is True:
        raise click.exceptions.Exit(1)
