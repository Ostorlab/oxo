"""Unit tests for LinuxRpm asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.linux.rpm import rpm_pb2
from ostorlab.assets import linux_rpm as linux_rpm_asset


def testLinuxRpmAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the linux rpm selector with its fields."""
    raw = linux_rpm_asset.LinuxRpm(
        content=b"test", path="/a.rpm", content_url="https://x/a.rpm"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.linux.rpm", raw)
    assert isinstance(unraw, rpm_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.rpm"
    assert unraw.content_url == "https://x/a.rpm"


def testLinuxRpmAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = linux_rpm_asset.LinuxRpm(path="/a.rpm", content_url="https://x/a.rpm")

    assert str(asset) == "Linux .rpm:/a.rpm:https://x/a.rpm"


def testLinuxRpmAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert linux_rpm_asset.LinuxRpm(content=b"x").proto_field == "linux_rpm"
