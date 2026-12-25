"""`oxo scanner doctor`: check that this machine can run scans and show how to fix what is missing."""

import json
from collections.abc import Sequence

import click
from rich import text as rich_text

from ostorlab.cli import console as cli_console
from ostorlab.cli import input_validators
from ostorlab.cli.scanner import scanner as scanner_cli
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
    if len(results) == 0:
        console.print(rich_text.Text("• No checks ran.", style="bold yellow"))
    elif len(issues) == 0:
        console.print(rich_text.Text("• No issues found!", style="bold green"))
    else:
        problems = sum(1 for result in issues if result.status == check.Status.ERROR)
        warnings = len(issues) - problems
        found = []
        if problems > 0:
            found.append(f"{problems} problem{'' if problems == 1 else 's'}")
        if warnings > 0:
            found.append(f"{warnings} warning{'' if warnings == 1 else 's'}")
        if problems > 0:
            closing = rich_text.Text(
                f"✗ Doctor found {' and '.join(found)}.", style="bold red"
            )
        else:
            closing = rich_text.Text(
                f"! Doctor found {' and '.join(found)}.", style="bold yellow"
            )
        console.print(closing)


@scanner_cli.scanner.command(name="doctor")
@click.option("--api-key", help="The API key the scanner runs with.", required=True)
@click.option("--scanner-id", help="The scanner identifier.", required=True)
@click.option(
    "--target",
    "targets",
    multiple=True,
    help="A URL the scans will reach, tested from this machine and from a container. Can be repeated.",
)
@click.option(
    "--api-url",
    help="Ostorlab API GraphQL endpoint, when the scanner uses a custom one.",
    required=False,
    callback=input_validators.validate_endpoint_url,
)
@click.option(
    "--scanner-url",
    help="Ostorlab scanner GraphQL endpoint, when the scanner uses a custom one.",
    required=False,
    callback=input_validators.validate_endpoint_url,
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Print the results as JSON.",
)
def doctor(
    api_key: str,
    scanner_id: str,
    targets: tuple[str, ...],
    api_url: str | None,
    scanner_url: str | None,
    as_json: bool,
) -> None:
    """Check that this machine can run scans, and show how to fix what is missing.

    It only reports: it always exits with code 0, whatever it finds.
    """
    if (
        len(api_key) == 0
        or api_key.isascii() is False
        or api_key.isprintable() is False
        or " " in api_key
    ):
        raise click.BadParameter(
            "Provide a nonempty API key without whitespace or control characters.",
            param_hint="--api-key",
        )
    if len(scanner_id.strip()) == 0:
        raise click.BadParameter(
            "Provide a scanner identifier.", param_hint="--scanner-id"
        )
    if as_json is False:
        console.print(rich_text.Text(f"Scanner {scanner_id}", style="bold"))
    context = check.Context(
        api_key=api_key,
        scanner_id=scanner_id,
        api_url=api_url,
        scanner_url=scanner_url,
        targets=targets,
    )
    results = doctor_runner.run_checks(context)
    if as_json is True:
        click.echo(
            json.dumps(
                [result.to_dict() for result in results], indent=2, ensure_ascii=False
            )
        )
    else:
        render(results)
