"""Unittest for cloud runtime."""

import io
import typing

import pytest
import pytest_httpx
from pytest_mock import plugin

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


def testCloudRuntimeScan_whenCalled_refusesWithoutSendingAnyRequest(
    mocker: plugin.MockerFixture,
    httpx_mock: pytest_httpx.HTTPXMock,
) -> None:
    console_error = mocker.patch.object(cloud_runtime.console, "error")
    agent_group = definitions.AgentGroupDefinition.from_yaml(
        io.StringIO(_AGENT_GROUP_YAML)
    )

    cloud_runtime.CloudRuntime().scan(
        title="Cloud scan",
        agent_group_definition=agent_group,
        assets=[ipv4.IPv4(host="8.8.8.8")],
    )

    assert len(httpx_mock.get_requests()) == 0
    console_error.assert_called_once_with(cloud_runtime.RUN_NOT_SUPPORTED_MESSAGE)


def testCloudRuntimeCanRun_whenCalled_returnsFalseWithoutSendingAnyRequest(
    mocker: plugin.MockerFixture,
    httpx_mock: pytest_httpx.HTTPXMock,
) -> None:
    console_error = mocker.patch.object(cloud_runtime.console, "error")
    agent_group = definitions.AgentGroupDefinition.from_yaml(
        io.StringIO(_AGENT_GROUP_YAML)
    )

    can_run = cloud_runtime.CloudRuntime().can_run(agent_group_definition=agent_group)

    assert can_run is False
    assert len(httpx_mock.get_requests()) == 0
    console_error.assert_called_once_with(cloud_runtime.RUN_NOT_SUPPORTED_MESSAGE)
