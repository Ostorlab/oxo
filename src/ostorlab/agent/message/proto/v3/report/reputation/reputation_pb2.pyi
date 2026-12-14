from ostorlab.agent.message.proto.v3.asset.asn import asn_pb2 as _asn_pb2
from ostorlab.agent.message.proto.v3.asset.domain_name import domain_name_pb2 as _domain_name_pb2
from ostorlab.agent.message.proto.v3.asset.ip.v4 import v4_pb2 as _v4_pb2
from ostorlab.agent.message.proto.v3.asset.ip.v6 import v6_pb2 as _v6_pb2
from ostorlab.agent.message.proto.v3.asset.link import link_pb2 as _link_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Message(_message.Message):
    __slots__ = ("domain_name", "ipv4", "ipv6", "link", "asn", "source", "listed", "categories")
    DOMAIN_NAME_FIELD_NUMBER: _ClassVar[int]
    IPV4_FIELD_NUMBER: _ClassVar[int]
    IPV6_FIELD_NUMBER: _ClassVar[int]
    LINK_FIELD_NUMBER: _ClassVar[int]
    ASN_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    LISTED_FIELD_NUMBER: _ClassVar[int]
    CATEGORIES_FIELD_NUMBER: _ClassVar[int]
    domain_name: _domain_name_pb2.Message
    ipv4: _v4_pb2.Message
    ipv6: _v6_pb2.Message
    link: _link_pb2.Message
    asn: _asn_pb2.Message
    source: str
    listed: bool
    categories: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, domain_name: _Optional[_Union[_domain_name_pb2.Message, _Mapping]] = ..., ipv4: _Optional[_Union[_v4_pb2.Message, _Mapping]] = ..., ipv6: _Optional[_Union[_v6_pb2.Message, _Mapping]] = ..., link: _Optional[_Union[_link_pb2.Message, _Mapping]] = ..., asn: _Optional[_Union[_asn_pb2.Message, _Mapping]] = ..., source: _Optional[str] = ..., listed: bool = ..., categories: _Optional[_Iterable[str]] = ...) -> None: ...
