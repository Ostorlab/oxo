"""Linux .apk asset."""

import dataclasses

from ostorlab.assets import asset


@dataclasses.dataclass
@asset.selector("v3.asset.file.linux.alpine")
class LinuxAlpine(asset.Asset):
    """Linux .apk target asset."""

    content: bytes | None = None
    path: str | None = None
    content_url: str | None = None

    def __str__(self) -> str:
        """Return the asset label followed by its path and content url when set."""
        str_representation = "Linux .apk"
        if self.path is not None:
            str_representation = f"{str_representation}:{self.path}"
        if self.content_url is not None:
            str_representation = f"{str_representation}:{self.content_url}"

        return str_representation

    @property
    def proto_field(self) -> str:
        """Return the bus message field name of the asset."""
        return "linux_alpine"
