"""Asset of type Linux .deb file.
This module takes care of preparing a Linux .deb file before injecting it to the runtime instance.
"""

from typing import BinaryIO

import click

from ostorlab.assets import linux_deb as linux_deb_asset
from ostorlab.cli.scan.run import run
from ostorlab.cli.scan.run.assets import binary_file


@run.run.command(name="linux-deb")
@click.option("--file", type=click.File(mode="rb"), multiple=True, required=False)
@click.option("--url", required=False, multiple=True)
@click.pass_context
def scan_linux_deb(
    ctx: click.core.Context,
    file: tuple[BinaryIO, ...] = (),
    url: tuple[str, ...] = (),
) -> None:
    """Run scan for Linux .deb file."""
    binary_file.scan_binary_file(ctx, file, url, linux_deb_asset.LinuxDeb, "deb")
