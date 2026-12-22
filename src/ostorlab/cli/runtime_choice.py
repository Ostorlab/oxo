"""Click type for the `--runtime` option of the scan and vulnz commands."""

import typing

import click

RUNTIMES = ["local", "litelocal", "hybrid"]
REMOVED_CLOUD_RUNTIME = "cloud"
CLOUD_RUNTIME_REMOVED_MESSAGE = (
    "the cloud runtime was removed; run the scan locally or on your own "
    "infrastructure, or start it from the Ostorlab platform."
)


class RuntimeChoice(click.Choice[str]):
    """Runtime choice that explains why the removed cloud runtime is rejected."""

    def __init__(self) -> None:
        super().__init__(RUNTIMES)

    def convert(
        self,
        value: typing.Any,
        param: click.Parameter | None,
        ctx: click.Context | None,
    ) -> str:
        if value == REMOVED_CLOUD_RUNTIME:
            self.fail(CLOUD_RUNTIME_REMOVED_MESSAGE, param, ctx)
        return super().convert(value, param, ctx)
