"""Shared scan flow for the binary file asset subcommands.
This module takes care of building the assets from --file/--url and running the scan."""

import logging
from typing import BinaryIO
from typing import Protocol

import click

from ostorlab import exceptions
from ostorlab.assets import asset as base_asset
from ostorlab.cli import console as cli_console

console = cli_console.Console()
logger = logging.getLogger(__name__)


class BinaryAssetFactory(Protocol):
    """Constructor shared by the binary file asset classes."""

    def __call__(
        self,
        *,
        content: bytes | None = None,
        path: str | None = None,
        content_url: str | None = None,
    ) -> base_asset.Asset:
        """Builds a binary file asset from its content and path or its source url."""


def scan_binary_file(
    ctx: click.core.Context,
    file: tuple[BinaryIO, ...],
    url: tuple[str, ...],
    asset_class: BinaryAssetFactory,
    label: str,
) -> None:
    """Run a scan on binary file assets built from --file or --url options.

    Args:
        ctx: The click context holding the runtime and the agent group definition.
        file: The files passed with --file.
        url: The source urls passed with --url.
        asset_class: The asset class instantiated for each file or url.
        label: The file kind name used in error messages.
    """
    runtime = ctx.obj["runtime"]
    assets: list[base_asset.Asset] = []

    if url != () and file != ():
        console.error(f"Command accepts either path or source url of the {label} file.")
        raise click.exceptions.Exit(2)
    if url == () and file == ():
        console.error(
            f"Command missing either file path or source url of the {label} file."
        )
        raise click.exceptions.Exit(2)

    if file != ():
        for f in file:
            assets.append(asset_class(content=f.read(), path=str(f.name)))
    if url != ():
        for u in url:
            assets.append(asset_class(content_url=u))

    logger.debug("scanning assets %s", [str(asset) for asset in assets])
    try:
        created_scan = runtime.scan(
            title=ctx.obj["title"],
            agent_group_definition=ctx.obj["agent_group_definition"],
            assets=assets,
        )
        if created_scan is not None:
            runtime.link_agent_group_scan(
                created_scan, ctx.obj["agent_group_definition"]
            )
            runtime.link_assets_scan(created_scan.id, assets)

    except exceptions.OstorlabError as e:
        console.error(f"An error was encountered while running the scan: {e}")
