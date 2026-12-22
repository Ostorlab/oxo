"""`oxo scanner doctor`: check that this machine can run scans and show how to fix what is missing."""

import json
import logging
from collections.abc import Sequence

import click
from rich import text as rich_text

from ostorlab.cli import console as cli_console
from ostorlab.cli import input_validators
from ostorlab.cli.scanner import scanner as scanner_cli
from ostorlab.doctor import check
from ostorlab.doctor import doctor as doctor_runner
from ostorlab.scanner import saved_credentials

console = cli_console.Console()
logger = logging.getLogger(__name__)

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
@click.option(
    "--scanner-id",
    help="The scanner identifier. Defaults to the scanner last started on this machine by this user.",
    required=False,
)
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
@click.pass_context
def doctor(
    ctx: click.core.Context,
    scanner_id: str | None,
    targets: tuple[str, ...],
    api_url: str | None,
    scanner_url: str | None,
    as_json: bool,
) -> None:
    """Check that this machine can run scans, and show how to fix what is missing.

    It only reports: it always exits with code 0, whatever it finds.
    """
    saved = saved_credentials.load()
    if scanner_id is None and saved is not None:
        scanner_id = saved.scanner_id
    # A key given with --api-key wins. Otherwise the key the scanner runs with is checked, since it is the one that
    # must work; without either, the account check falls back to the `oxo auth login` token.
    api_key = (ctx.obj or {}).get("api_key")
    if api_key is None and saved is not None and saved.scanner_id == scanner_id:
        api_key = saved.api_key
    if saved is not None and saved.scanner_id == scanner_id:
        api_url = api_url or saved.api_url
        scanner_url = scanner_url or saved.scanner_url
    if as_json is False:
        if scanner_id is None:
            console.print(
                rich_text.Text(
                    "No scanner found on this machine for this user: only the machine is checked. Run it as the "
                    "user that runs the scanner, or pass --scanner-id and --api-key.",
                    style="yellow",
                )
            )
        else:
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
