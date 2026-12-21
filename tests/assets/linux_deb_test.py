"""Unit tests for LinuxDeb asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.linux.deb import deb_pb2
from ostorlab.assets import linux_deb as linux_deb_asset


def testLinuxDebAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the linux deb selector with its fields."""
    raw = linux_deb_asset.LinuxDeb(
        content=b"test", path="/a.deb", content_url="https://x/a.deb"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.linux.deb", raw)
    assert isinstance(unraw, deb_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.deb"
    assert unraw.content_url == "https://x/a.deb"


def testLinuxDebAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = linux_deb_asset.LinuxDeb(path="/a.deb", content_url="https://x/a.deb")

    assert str(asset) == "Linux .deb:/a.deb:https://x/a.deb"


def testLinuxDebAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert linux_deb_asset.LinuxDeb(content=b"x").proto_field == "linux_deb"
