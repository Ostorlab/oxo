"""Unit tests for WindowsPe asset."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.file.windows.pe import pe_pb2
from ostorlab.assets import windows_pe as windows_pe_asset


def testWindowsPeAsset_whenSelectorIsSetAndCorrect_generatesProto() -> None:
    """Ensure the asset serializes to the windows pe selector with its fields."""
    raw = windows_pe_asset.WindowsPe(
        content=b"test", path="/a.pe", content_url="https://x/a.pe"
    ).to_proto()

    assert isinstance(raw, bytes)
    unraw = serializer.deserialize("v3.asset.file.windows.pe", raw)
    assert isinstance(unraw, pe_pb2.Message)
    assert unraw.content == b"test"
    assert unraw.path == "/a.pe"
    assert unraw.content_url == "https://x/a.pe"


def testWindowsPeAsset_whenCastToString_includesLabelPathAndUrl() -> None:
    """Ensure the string form carries the label, path and url."""
    asset = windows_pe_asset.WindowsPe(path="/a.pe", content_url="https://x/a.pe")

    assert str(asset) == "Windows PE:/a.pe:https://x/a.pe"


def testWindowsPeAsset_protoField_returnsFormatKey() -> None:
    """Ensure proto_field is the detected format key."""
    assert windows_pe_asset.WindowsPe(content=b"x").proto_field == "windows_pe"
