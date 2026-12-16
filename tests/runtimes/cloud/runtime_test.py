"""Unittest for cloud runtime."""

import io
import json
import typing
from urllib import parse

import pytest
import pytest_httpx
import ubjson
from pytest_mock import plugin

from ostorlab.apis import request
from ostorlab.apis.runners import authenticated_runner
from ostorlab.assets import ipv4
from ostorlab.runtimes import definitions
from ostorlab.runtimes.cloud import runtime as cloud_runtime

_AGENT_GROUP_YAML = """
    kind: "AgentGroup"
    name: "big_fuzzing"
    description: "Fuzz big bytes"
    agents:
      - key: "agent/ostorlab/BigFuzzer"
        args:
          - name: "color"
            type: "string"
            value: "red"
          - name: "id"
            type: "number"
            value: 100
          - name: "is_hidden"
            type: "boolean"
            value: True
          - name: "urls"
            type: "array"
            value:
                - "url1"
                - "url2"
"""

_UNKNOWN_SCAN_FROM_DEFINITION_RESPONSE = {
    "errors": [
        {
            "message": 'Unknown type "AgentGroupDefinitionScanInputType". Perhaps you '
            'meant "AgentScanInputType"?'
        },
        {
            "message": 'Cannot query field "createScanFromAgentGroupDefinition" on '
            'type "Mutations".'
        },
    ],
    "data": None,
}

_CREATE_AGENT_SCAN_RESPONSE = {"data": {"createAgentScan": {"scan": {"id": "1"}}}}


def _add_graphql_responses(
    httpx_mock: pytest_httpx.HTTPXMock, responses: list[dict[str, typing.Any]]
) -> None:
    for response in responses:
        httpx_mock.add_response(
            method="POST",
            url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
            json=response,
        )


class MockCreateAgentGroupAPIRequest(request.APIRequest):
    """Persist agent group API request."""

    def __init__(
        self,
        name: str | None,
        description: str,
        agents: list[dict[str, typing.Any]],
    ) -> None:
        """Initializer"""
        self._name = name
        self._description = description
        self._agents = agents

    @property
    def query(self) -> str | None:
        """Sets the query of the API request.

        Returns:
            The query to create the agent group.
        """
        return """
            mutation PublishAgentGroup($agentGroup: AgentGroupCreateInputType!){
                publishAgentGroup(agentGroup: $agentGroup) {
                    agentGroup{
                        id
                    }
                }
            }
        """

    @property
    def data(self) -> typing.Optional[dict[str, typing.Any]]:
        """Sets the body of the API request.

        Returns:
            The body of the create agent group request.
        """
        return {"query": self.query, "variables": {}}


@pytest.mark.httpx_mock(can_send_already_matched_responses=True)
def testRuntimeScanStop_whenScanIdIsValid_RemovesScanService(
    mocker: plugin.MockerFixture,
    httpx_mock: pytest_httpx.HTTPXMock,
    data_list_agent: dict[str, typing.Any],
    data_create_agent_group: dict[str, typing.Any],
    data_create_asset: dict[str, typing.Any],
) -> None:
    """Unittest for the scan stop method when there are local scans available.
    Gets the docker services and checks for those with ostorlab.universe
    as one of the labels to find the service with the given scan id.
    Removes the scan service matching the provided id.
    """
    valid_yaml = """
        kind: "AgentGroup"
        description: "AgentGroup1 Should be here"
        image: "some/path/to/the/image"
        agents:
          - key: "agent/ostorlab/BigFuzzer"
            args:
              - name: "color"
                type: "string"
                value: "red"
              - name: "id"
                type: "number"
                value: 100
              - name: "is_hidden"
                type: "boolean"
                value: True
              - name: "urls"
                type: "array"
                value:
                    - "url1"
                    - "url2"
    """
    valid_yaml_def = io.StringIO(valid_yaml)

    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=data_list_agent,
    )
    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=data_create_asset,
    )
    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=_UNKNOWN_SCAN_FROM_DEFINITION_RESPONSE,
    )
    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=data_create_agent_group,
    )
    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=_CREATE_AGENT_SCAN_RESPONSE,
    )

    agent_group = definitions.AgentGroupDefinition.from_yaml(valid_yaml_def)
    mock_agent_group = mocker.patch(
        "ostorlab.apis.agent_group.CreateAgentGroupAPIRequest",
        side_effect=MockCreateAgentGroupAPIRequest,
    )

    cloud_runtime.CloudRuntime().scan(
        title="Cloud scan", agent_group_definition=agent_group, assets=[]
    )

    history = httpx_mock.get_requests()
    assert len(history) == 5
    assert mock_agent_group.call_args[0][2][0]["args"][0]["value"] == b"red"
    assert mock_agent_group.call_args[0][2][0]["args"][1]["value"] == b"100"
    assert mock_agent_group.call_args[0][2][0]["args"][2]["value"] == b"true"
    assert (
        mock_agent_group.call_args[0][2][0]["args"][3]["value"] == b'["url1", "url2"]'
    )


def testRuntimeScanList_whenNoStateIsProvided_returnsAllScans(
    httpx_mock: pytest_httpx.HTTPXMock,
) -> None:
    """Unittest for the scan list method without state filter.
    Should return all scans.
    """
    scans_data = {
        "data": {
            "scans": {
                "pageInfo": {},
                "scans": [
                    {
                        "id": "58215",
                        "assetType": "android_store",
                        "riskRating": "LOW",
                        "createdTime": "2022-03-08T00:00:12.308967+00:00",
                        "progress": "done",
                    },
                ],
            }
        }
    }

    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=scans_data,
    )

    scans = cloud_runtime.CloudRuntime().list()
    assert scans is not None

    assert len(scans) == 1
    assert scans[0].id == "58215"
    assert scans[0].progress == "done"

    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    request_body = requests[0].content.decode()
    assert "%22state%22" not in request_body


def testRuntimeScanList_whenStateIsProvided_forwardsStateToApi(
    httpx_mock: pytest_httpx.HTTPXMock,
) -> None:
    """Unittest for the scan list method with state filter.
    Should forward the state parameter to the GraphQL API.
    """
    scans_data = {
        "data": {
            "scans": {
                "pageInfo": {},
                "scans": [
                    {
                        "id": "58215",
                        "assetType": "android_store",
                        "riskRating": "LOW",
                        "createdTime": "2022-03-08T00:00:12.308967+00:00",
                        "progress": "in_progress",
                    },
                ],
            }
        }
    }

    httpx_mock.add_response(
        method="POST",
        url=authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        json=scans_data,
    )

    scans = cloud_runtime.CloudRuntime().list(state="in_progress")
    assert scans is not None

    assert len(scans) == 1
    assert scans[0].id == "58215"
    assert scans[0].progress == "in_progress"

    requests = httpx_mock.get_requests()
    assert len(requests) == 1
    request_body = requests[0].content.decode()
    assert "%22state%22%3A+%22in_progress%22" in request_body


def testPrepareVulnLocationMarkdown_whenHarmonyOSBundleName_shouldReturnFormattedValue() -> (
    None
):
    """Ensure cloud formatter supports HarmonyOS asset payloads."""
    runtime = cloud_runtime.CloudRuntime()

    formatted = runtime._prepare_vuln_location_markdown(
        {
            "asset": {"bundleName": "com.example.harmony"},
            "metadata": [
                {
                    "metadataType": "CODE_LOCATION",
                    "metadataValue": {"value": "Main.ets:42"},
                }
            ],
        }
    )

    assert "HarmonyOS bundle name: com.example.harmony" in formatted
    assert "CODE_LOCATION: Main.ets:42" in formatted


def testPrepareVulnLocationMarkdown_whenUnknownAsset_shouldRaiseValueError() -> None:
    """Ensure cloud formatter raises on unknown asset shapes."""
    runtime = cloud_runtime.CloudRuntime()

    with pytest.raises(ValueError, match="Unknown asset"):
        runtime._prepare_vuln_location_markdown(
            {
                "asset": {"someField": "someValue"},
                "metadata": [
                    {
                        "metadataType": "FILE_PATH",
                        "metadataValue": {"value": "/tmp/file"},
                    }
                ],
            }
        )


def testRuntimeStop_whenApiUrlSet_sendsRequestToConfiguredEndpoint(
    httpx_mock: pytest_httpx.HTTPXMock,
) -> None:
    """The cloud runtime calls the configured API instead of the default one."""
    httpx_mock.add_response(
        method="POST",
        url="https://re.example.com/apis/graphql",
        json={"data": {"stopScan": {"scan": {"id": "1"}}}},
    )
    cloud_runtime_instance = cloud_runtime.CloudRuntime()
    cloud_runtime_instance.api_url = "https://re.example.com/apis/graphql"

    cloud_runtime_instance.stop(scan_id=1)

    assert [str(r.url) for r in httpx_mock.get_requests()] == [
        "https://re.example.com/apis/graphql"
    ]


def testCloudRuntimeScan_whenApiCreatesScansFromDefinitions_sendsTheDefinitionWithoutAnAgentGroup(
    httpx_mock: pytest_httpx.HTTPXMock,
    data_list_agent: dict[str, typing.Any],
    data_create_asset: dict[str, typing.Any],
) -> None:
    _add_graphql_responses(
        httpx_mock,
        [
            data_list_agent,
            data_create_asset,
            {"data": {"createScanFromAgentGroupDefinition": {"scan": {"id": "1"}}}},
        ],
    )
    agent_group = definitions.AgentGroupDefinition.from_yaml(
        io.StringIO(_AGENT_GROUP_YAML)
    )

    cloud_runtime.CloudRuntime().scan(
        title="Cloud scan",
        agent_group_definition=agent_group,
        assets=[ipv4.IPv4(host="8.8.8.8")],
    )

    requests = httpx_mock.get_requests()
    assert len(requests) == 3
    assert all(b"publishAgentGroup" not in r.content for r in requests)
    create_scan_body = ubjson.loadb(requests[2].content)
    assert (
        "createScanFromAgentGroupDefinition(scan: $scan)" in (create_scan_body["query"])
    )
    assert create_scan_body["variables"] == {
        "scan": {
            "title": "Cloud scan",
            "assetId": "1",
            "agentGroupDefinition": {
                "name": "big_fuzzing",
                "agents": [
                    {
                        "agentKey": "agent/ostorlab/BigFuzzer",
                        "version": "0.0.1",
                        "args": [
                            {"name": "color", "type": "string", "value": b"red"},
                            {"name": "id", "type": "number", "value": b"100"},
                            {"name": "is_hidden", "type": "boolean", "value": b"true"},
                            {
                                "name": "urls",
                                "type": "array",
                                "value": b'["url1", "url2"]',
                            },
                        ],
                    }
                ],
            },
        }
    }


def testCloudRuntimeScan_whenApiDoesNotKnowScansFromDefinitions_publishesAnAgentGroupForTheScan(
    httpx_mock: pytest_httpx.HTTPXMock,
    data_list_agent: dict[str, typing.Any],
    data_create_asset: dict[str, typing.Any],
    data_create_agent_group: dict[str, typing.Any],
) -> None:
    _add_graphql_responses(
        httpx_mock,
        [
            data_list_agent,
            data_create_asset,
            _UNKNOWN_SCAN_FROM_DEFINITION_RESPONSE,
            data_create_agent_group,
            _CREATE_AGENT_SCAN_RESPONSE,
        ],
    )
    agent_group = definitions.AgentGroupDefinition.from_yaml(
        io.StringIO(_AGENT_GROUP_YAML)
    )

    cloud_runtime.CloudRuntime().scan(
        title="Cloud scan",
        agent_group_definition=agent_group,
        assets=[ipv4.IPv4(host="8.8.8.8")],
    )

    requests = httpx_mock.get_requests()
    assert len(requests) == 5
    publish_body = ubjson.loadb(requests[3].content)
    assert "publishAgentGroup(agentGroup: $agentGroup)" in publish_body["query"]
    assert publish_body["variables"]["agentGroup"]["name"] == "big_fuzzing"
    assert publish_body["variables"]["agentGroup"]["agents"][0]["args"][0] == {
        "name": "color",
        "type": "string",
        "value": b"red",
    }
    create_scan_form = parse.parse_qs(requests[4].content.decode())
    assert "createAgentScan(scan: $scan)" in create_scan_form["query"][0]
    assert json.loads(create_scan_form["variables"][0]) == {
        "scan": {"title": "Cloud scan", "assetId": "1", "agentGroupId": "1"}
    }


def testCloudRuntimeScan_whenApiRefusesTheDefinition_doesNotPublishAnAgentGroup(
    mocker: plugin.MockerFixture,
    httpx_mock: pytest_httpx.HTTPXMock,
    data_list_agent: dict[str, typing.Any],
    data_create_asset: dict[str, typing.Any],
) -> None:
    _add_graphql_responses(
        httpx_mock,
        [
            data_list_agent,
            data_create_asset,
            {
                "errors": [
                    {
                        "message": "User does not have access to agent: "
                        "agent/ostorlab/BigFuzzer."
                    }
                ],
                "data": None,
            },
        ],
    )
    console_error = mocker.patch.object(cloud_runtime.console, "error")
    agent_group = definitions.AgentGroupDefinition.from_yaml(
        io.StringIO(_AGENT_GROUP_YAML)
    )

    cloud_runtime.CloudRuntime().scan(
        title="Cloud scan",
        agent_group_definition=agent_group,
        assets=[ipv4.IPv4(host="8.8.8.8")],
    )

    assert len(httpx_mock.get_requests()) == 3
    console_error.assert_called_once_with(
        "Response errors: User does not have access to agent: agent/ostorlab/BigFuzzer."
    )
