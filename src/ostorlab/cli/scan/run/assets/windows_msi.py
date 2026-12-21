"""Asset of type Windows .msi file.
This module takes care of preparing a Windows .msi file before injecting it to the runtime instance.
"""

from typing import BinaryIO

import click

from ostorlab.assets import windows_msi as windows_msi_asset
from ostorlab.cli.scan.run import run
from ostorlab.cli.scan.run.assets import binary_file


@run.run.command(name="windows-msi")
@click.option("--file", type=click.File(mode="rb"), multiple=True, required=False)
@click.option("--url", required=False, multiple=True)
@click.pass_context
def scan_windows_msi(
    ctx: click.core.Context,
    file: tuple[BinaryIO, ...] = (),
    url: tuple[str, ...] = (),
) -> None:
    """Run scan for Windows .msi file."""
    binary_file.scan_binary_file(ctx, file, url, windows_msi_asset.WindowsMsi, "msi")
