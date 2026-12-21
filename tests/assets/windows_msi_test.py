"""Unit tests for WindowsMsi asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.windows.msi import msi_pb2
from ostorlab.assets import windows_msi as windows_msi_asset


def testWindowsMsiAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the windows msi selector with its fields."""
    raw = windows_msi_asset.WindowsMsi(
        content=b"test", path="/a.msi", content_url="https://x/a.msi"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.windows.msi", raw)
    assert isinstance(unraw, msi_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.msi"
    assert unraw.content_url == "https://x/a.msi"


def testWindowsMsiAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = windows_msi_asset.WindowsMsi(path="/a.msi", content_url="https://x/a.msi")

    assert str(asset) == "Windows .msi:/a.msi:https://x/a.msi"


def testWindowsMsiAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert windows_msi_asset.WindowsMsi(content=b"x").proto_field == "windows_msi"
