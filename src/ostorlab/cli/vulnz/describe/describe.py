"""Vulnz Describe command."""

import logging

import click

from ostorlab.cli import console as cli_console
from ostorlab.cli.vulnz.vulnz import vulnz
from ostorlab.runtimes.local import runtime as local_runtime

console = cli_console.Console()

logger = logging.getLogger(__name__)


@vulnz.command(name="describe")
@click.option(
    "--vuln-id", "-v", "vuln_id", help="Id of the vulnerability.", required=False
)
@click.option("--scan-id", "-s", "scan_id", help="Id of the scan.", required=False)
@click.pass_context
def describe_cli(
    ctx: click.core.Context, vuln_id: int | None = None, scan_id: int | None = None
) -> None:
    """Describe a vuln by id (--vuln-id) or all the vulnz for as specific scan.
    example of usage:
        - oxo vulnz describe --scan-id 4"""
    if (
        isinstance(ctx.obj["runtime"], local_runtime.LocalRuntime)
        and scan_id is None
        and vuln_id is None
    ):
        raise click.BadParameter(
            "Please provide --scan-id / -s or --vuln-id / -v when using local runtime"
        )
    runtime_instance = ctx.obj["runtime"]
    console.info("Fetching vulnerabilities...")
    runtime_instance.describe_vuln(scan_id=scan_id, vuln_id=vuln_id)
