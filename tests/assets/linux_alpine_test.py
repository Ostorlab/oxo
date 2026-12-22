"""Unit tests for LinuxAlpine asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.linux.alpine import alpine_pb2
from ostorlab.assets import linux_alpine as linux_alpine_asset


def testLinuxAlpineAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the linux alpine selector with its fields."""
    raw = linux_alpine_asset.LinuxAlpine(
        content=b"test", path="/a.apk", content_url="https://x/a.apk"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.linux.alpine", raw)
    assert isinstance(unraw, alpine_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.apk"
    assert unraw.content_url == "https://x/a.apk"


def testLinuxAlpineAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = linux_alpine_asset.LinuxAlpine(path="/a.apk", content_url="https://x/a.apk")

    assert str(asset) == "Linux .apk:/a.apk:https://x/a.apk"


def testLinuxAlpineAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert linux_alpine_asset.LinuxAlpine(content=b"x").proto_field == "linux_alpine"
