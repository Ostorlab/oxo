"""`oxo scanner doctor`: check that this machine can run scans and show how to fix what is missing."""

import json
from collections.abc import Sequence

import click
from rich import text as rich_text

from ostorlab import configuration_manager as config_manager
from ostorlab.cli import console as cli_console
from ostorlab.cli import input_validators
from ostorlab.cli.scanner import scanner as scanner_cli
from ostorlab.doctor import check
from ostorlab.doctor import doctor as doctor_runner
from ostorlab.scanner import saved_credentials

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
        console.print(
            rich_text.Text(
                f"! Doctor found issues in {len(issues)} "
                f"{'category' if len(issues) == 1 else 'categories'}.",
                style="bold yellow",
            )
        )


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

    Exits with code 1 when a problem blocks scans.
    """
    saved = saved_credentials.load()
    if scanner_id is None and saved is not None:
        scanner_id = saved.scanner_id
    # A key given on the command line or saved by `oxo auth login` wins over the one the scanner was started with.
    api_key = (ctx.obj or {}).get(
        "api_key"
    ) or config_manager.ConfigurationManager().api_key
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
        click.echo(json.dumps([result.to_dict() for result in results], indent=2))
    else:
        render(results)
    if doctor_runner.has_errors(results) is True:
        raise click.exceptions.Exit(1)
