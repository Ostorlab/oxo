"""Unit tests for LinuxElf asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.linux.elf import elf_pb2
from ostorlab.assets import linux_elf as linux_elf_asset


def testLinuxElfAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the linux elf selector with its fields."""
    raw = linux_elf_asset.LinuxElf(
        content=b"test", path="/a.elf", content_url="https://x/a.elf"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.linux.elf", raw)
    assert isinstance(unraw, elf_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.elf"
    assert unraw.content_url == "https://x/a.elf"


def testLinuxElfAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = linux_elf_asset.LinuxElf(path="/a.elf", content_url="https://x/a.elf")

    assert str(asset) == "Linux ELF:/a.elf:https://x/a.elf"


def testLinuxElfAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert linux_elf_asset.LinuxElf(content=b"x").proto_field == "linux_elf"
