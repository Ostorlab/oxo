"""Unittest for agent runtime."""

import re
from typing import Any

import docker
import pytest
from docker.types import services as docker_services
from pytest_mock import plugin

import ostorlab
from ostorlab.agent import definitions as agent_definitions
from ostorlab.runtimes import definitions
from ostorlab.runtimes.local import agent_runtime
from ostorlab.utils import definitions as utils_defintions


def container_name_mock(name: str) -> str:
    del name
    return "complex_long_name_special_duplicate_agent:v1026"


def testCreateAgentService_whenAgentDefAndAgentSettingsAreNotEmpty_serviceCreatedWithAgentSettings(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service : Case where agent definitions & agent settings have different values for
    some attributes, the agent settings values should override.
    """
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=["def_mount1", "def_mount2"],
        mem_limit=420000,
        restart_policy="",
        open_ports=[
            utils_defintions.PortMapping(20000, 30000),
            utils_defintions.PortMapping(20001, 30001),
        ],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    settings_open_ports = [
        utils_defintions.PortMapping(20000, 40000),
        utils_defintions.PortMapping(20002, 40002),
    ]
    agent_settings = definitions.AgentSettings(
        key="agent/org/name",
        mounts=["settings_mount1"],
        mem_limit=700000,
        restart_policy="on-failure",
        constraints=["constraint1"],
        open_ports=settings_open_ports,
    )

    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs

    # assert arguments were overridden by the agent settings.
    assert kwargs["resources"]["Limits"]["MemoryBytes"] == 700000
    assert len(kwargs["name"]) < 63
    assert "complex_long_name_special_duplicate_agent_42" in kwargs["name"]
    assert kwargs["mounts"] == ["settings_mount1"]
    assert kwargs["endpoint_spec"]["Ports"][0]["PublishedPort"] == 40000
    assert kwargs["restart_policy"]["Condition"] == "on-failure"
    assert kwargs["container_labels"] == {"ostorlab.scan_id": "42"}


def testCreateAgentService_whenAgentDefIsNotEmptyAndAgentSettingsIsEmpty_serviceCreatedWithAgentDef(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service : Case where agent settings values are empty,
    the agent definition values should be used.
    """
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=["def_mount1", "def_mount2"],
        mem_limit=620000,
        restart_policy="",
        open_ports=[
            utils_defintions.PortMapping(20000, 30000),
            utils_defintions.PortMapping(20001, 30001),
        ],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/org/name")

    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs

    # assert arguments from agent definition were used.
    assert kwargs["resources"]["Limits"]["MemoryBytes"] == 620000
    assert kwargs["mounts"] == ["def_mount1", "def_mount2"]
    assert kwargs["endpoint_spec"]["Ports"][0]["PublishedPort"] == 30000
    assert kwargs["restart_policy"]["Condition"] == "on-failure"


def testCreateAgentService_whenAgentHasOpenPort_serviceCreatedWithBothTcpAndUdp(
    mocker: plugin.MockerFixture,
) -> None:
    """Each declared open port must be published on both tcp and udp."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        restart_policy="",
        open_ports=[utils_defintions.PortMapping(20000, 56813)],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch(
        "ostorlab.runtimes.definitions.AgentSettings.container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/org/name")

    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    ports = create_service_mock.call_args.kwargs["endpoint_spec"]["Ports"]
    published_56813 = [port for port in ports if port["PublishedPort"] == 56813]
    assert {port["Protocol"] for port in published_56813} == {"tcp", "udp"}
    assert all(port["TargetPort"] == 20000 for port in published_56813)


def testCreateAgentService_whenReplicasIsProvided_serviceCreatedWithReplicas(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service : Case where agent definitions & agent settings have different values for
    some attributes, the agent settings values should override.
    """
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=["def_mount1", "def_mount2"],
        mem_limit=420000,
        restart_policy="",
        open_ports=[
            utils_defintions.PortMapping(20000, 30000),
            utils_defintions.PortMapping(20001, 30001),
        ],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    settings_open_ports = [
        utils_defintions.PortMapping(20000, 40000),
        utils_defintions.PortMapping(20002, 40002),
    ]
    agent_settings = definitions.AgentSettings(
        key="agent/org/name",
        mounts=["settings_mount1"],
        mem_limit=700000,
        restart_policy="on-failure",
        constraints=["constraint1"],
        open_ports=settings_open_ports,
    )

    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(
        network_name="test", extra_configs=[], replicas=3
    )

    kwargs = create_service_mock.call_args.kwargs
    assert kwargs["mode"] == {"replicated": {"Replicas": 3}}


def testCreateAgentService_whenServiceNameProvidedInAgentDefinition_serviceCreatedWithServiceName(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service : Case where agent definitions has a service name defined."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        service_name="custom_service_name",
        mounts=["def_mount1", "def_mount2"],
        mem_limit=420000,
        restart_policy="",
        open_ports=[
            utils_defintions.PortMapping(20000, 30000),
            utils_defintions.PortMapping(20001, 30001),
        ],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(
        key="agent/org/name",
        mounts=["settings_mount1"],
        mem_limit=700000,
        restart_policy="on-failure",
        constraints=["constraint1"],
    )
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs

    assert kwargs["resources"]["Limits"]["MemoryBytes"] == 700000
    assert kwargs["mounts"] == ["settings_mount1"]
    assert kwargs["endpoint_spec"]["Ports"][0]["PublishedPort"] == 30000
    assert kwargs["restart_policy"]["Condition"] == "on-failure"
    assert re.fullmatch(r"custom_service_name_42_\d{1,4}", kwargs["name"]) is not None
    assert kwargs["networks"] == [
        docker_services.NetworkAttachmentConfig(
            target="test", aliases=["custom_service_name"]
        )
    ]


def _create_agent_service(
    mocker: plugin.MockerFixture, service_name: str | None, universe: str
) -> dict[str, Any]:
    """Create the service of an agent in a universe and return the arguments given to Docker."""
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_definitions.AgentDefinition(
            name="crawler", service_name=service_name
        ),
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config"
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    runtime_agent = agent_runtime.AgentRuntime(
        definitions.AgentSettings(key="agent/ostorlab/crawler"),
        universe,
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
    )

    runtime_agent.create_agent_service(network_name=f"network_{universe}")

    kwargs: dict[str, Any] = docker_client.services.create.call_args.kwargs
    return kwargs


def testCreateAgentService_whenTwoUniversesRunTheSameNamedAgent_servicesHaveDifferentNamesAndTheSameAlias(
    mocker: plugin.MockerFixture,
) -> None:
    """Two universes of a host can run the same named agent, each one reaching its own by the configured name."""
    first = _create_agent_service(mocker, service_name="crawler", universe="511615")
    second = _create_agent_service(mocker, service_name="crawler", universe="511616")

    assert re.fullmatch(r"crawler_511615_\d{1,4}", first["name"]) is not None
    assert re.fullmatch(r"crawler_511616_\d{1,4}", second["name"]) is not None
    assert first["networks"] == [
        docker_services.NetworkAttachmentConfig(
            target="network_511615", aliases=["crawler"]
        )
    ]
    assert second["networks"] == [
        docker_services.NetworkAttachmentConfig(
            target="network_511616", aliases=["crawler"]
        )
    ]


def testCreateAgentService_whenServiceNameHasTheMaximumLength_shortensTheNameAndKeepsTheFullAlias(
    mocker: plugin.MockerFixture,
) -> None:
    """The Docker name is shortened to the maximum length, and the alias stays the configured name."""
    service_name = "c" * agent_runtime.MAX_SERVICE_NAME_LEN

    kwargs = _create_agent_service(mocker, service_name=service_name, universe="511615")

    assert re.fullmatch(r"c+_\d{1,4}", kwargs["name"]) is not None
    assert len(kwargs["name"]) == agent_runtime.MAX_SERVICE_NAME_LEN
    assert kwargs["networks"][0]["Aliases"] == [service_name]


def testCreateAgentService_whenAgentHasNoServiceName_attachesTheNetworkWithoutAlias(
    mocker: plugin.MockerFixture,
) -> None:
    """An agent without a configured service name is not reachable by a fixed name."""
    kwargs = _create_agent_service(mocker, service_name=None, universe="511615")

    assert kwargs["networks"] == ["network_511615"]


def testCreateAgentService_whenServiceNameProvidedInAgentDefinitionAndTooLong_raiseServiceNameTooLongException(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service : Case where agent definitions has a service name defined but too long."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        service_name="c" * 100,
        mounts=["def_mount1", "def_mount2"],
        mem_limit=420000,
        restart_policy="",
        open_ports=[
            utils_defintions.PortMapping(20000, 30000),
            utils_defintions.PortMapping(20001, 30001),
        ],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(
        key="agent/org/name",
        mounts=["settings_mount1"],
        mem_limit=700000,
        restart_policy="on-failure",
        constraints=["constraint1"],
    )
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
    )
    with pytest.raises(agent_runtime.ServiceNameTooLong):
        runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    assert create_service_mock.call_count == 0


def testCreateAgentService_whenServiceNameProvidedInAgentSettings_overridesAgentDefinitionServiceName(
    mocker: plugin.MockerFixture,
) -> None:
    """Test that service_name from AgentSettings (YAML) takes precedence over the image label service_name."""
    agent_def = agent_definitions.AgentDefinition(
        name="crawler",
        service_name="crawler",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(
        key="agent/ostorlab/crawler",
        service_name="crawler_bus",
        restart_policy="on-failure",
        constraints=[],
        mounts=[],
        open_ports=[],
    )
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert re.fullmatch(r"crawler_bus_42_\d{1,4}", kwargs["name"]) is not None
    assert kwargs["networks"] == [
        docker_services.NetworkAttachmentConfig(target="test", aliases=["crawler_bus"])
    ]


def testCreateAgentService_whenNoExplicitServiceName_serviceKeyLabelIsAgentName(
    mocker: plugin.MockerFixture,
) -> None:
    """Service key label should be the agent's logical name when no explicit service name is set."""
    agent_def = agent_definitions.AgentDefinition(
        name="nuclei",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/ostorlab/nuclei")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert kwargs["labels"]["ostorlab.queue_name"] == "nuclei"


def testCreateAgentService_whenGroupServiceName_queueNameLabelIsGroupServiceName(
    mocker: plugin.MockerFixture,
) -> None:
    """A service name set on the group renames the agent queue (crawler_bus_queue), so the label is that name."""
    agent_def = agent_definitions.AgentDefinition(
        name="crawler",
        service_name="crawler",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(
        key="agent/ostorlab/crawler",
        service_name="crawler_bus",
    )
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert re.fullmatch(r"crawler_bus_42_\d{1,4}", kwargs["name"]) is not None
    assert kwargs["labels"]["ostorlab.queue_name"] == "crawler_bus"


def testCreateAgentService_whenDefinitionServiceNameDiffersFromName_queueNameLabelIsAgentDefinitionName(
    mocker: plugin.MockerFixture,
) -> None:
    """An agent whose definition sets a service_name other than its name still declares the queue
    <name>_queue, so the label must be the agent name while the docker service uses the service_name."""
    agent_def = agent_definitions.AgentDefinition(
        name="example_agent",
        service_name="example_service",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/ostorlab/example_agent")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert re.fullmatch(r"example_service_42_\d{1,4}", kwargs["name"]) is not None
    assert kwargs["labels"]["ostorlab.queue_name"] == "example_agent"


def testCreateAgentService_whenImageNameTooLongForRandomSuffix_serviceNameTruncatedToFitSuffix(
    mocker: plugin.MockerFixture,
) -> None:
    """When the base service name is too long to append a random suffix, the base is truncated so the suffix always fits."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(lambda name: "a" * 70 + ":latest"),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.random.randrange", return_value=1234
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(
        key="agent/ostorlab/test",
        restart_policy="on-failure",
        constraints=[],
        mounts=[],
        open_ports=[],
    )
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "scanner0",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert len(kwargs["name"]) <= 63
    assert kwargs["name"].endswith("_1234")


def testCreateAgentService_whenServiceNameIsSet_serviceNameInjectedAsEnvVar(
    mocker: plugin.MockerFixture,
) -> None:
    """SERVICE_NAME env var must equal the docker service name so agents can label GCP logs."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        service_name="my_explicit_service",
        mounts=[],
        mem_limit=420000,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )

    docker_client = mocker.MagicMock()
    agent_settings = definitions.AgentSettings(key="agent/org/name")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = docker_client.services.create.call_args.kwargs
    service_name = kwargs["name"]
    assert f"SERVICE_NAME={service_name}" in kwargs["env"]


def testCreateAgentService_whenServiceNameIsSet_addsMachineNameAsEnvVar(
    mocker: plugin.MockerFixture,
) -> None:
    """Test creation of the agent service includes HOST_HOSTNAME in env."""
    mock_host_hostname = "test-mocked-hostname"
    mocker.patch("docker.DockerClient.info", return_value={"Name": mock_host_hostname})
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=["def_mount1"],
        mem_limit=420000,
        service_name="test",
        restart_policy="",
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config"
    )
    mocker.patch(
        "ostorlab.runtimes.definitions.AgentSettings.container_image",
        new_callable=mocker.PropertyMock,
    )
    mock_docker_client = mocker.MagicMock(spec=docker.DockerClient)
    mock_docker_client.info.return_value = {"Name": mock_host_hostname}
    create_service_mock = mock_docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/org/name")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        mock_docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )

    runtime_agent.create_agent_service(
        network_name="test", extra_configs=[], replicas=3
    )

    create_service_mock.assert_called_once()
    kwargs = create_service_mock.call_args.kwargs
    env_vars = kwargs.get("env", [])
    assert kwargs.get("mode") == {"replicated": {"Replicas": 3}}
    assert any(env.startswith("UNIVERSE") for env in env_vars), (
        "UNIVERSE not found in env variables"
    )
    assert f"HOST_HOSTNAME={mock_host_hostname}" in env_vars


def testCreateAgentService_whenContainerLabelsProvided_mergesIntoContainerLabels(
    mocker: plugin.MockerFixture,
) -> None:
    """Container labels should be merged into the container_labels dict when provided."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config"
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config"
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/org/name")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={"ostorlab.reference_scan_id": "ref-123"},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = create_service_mock.call_args.kwargs
    assert kwargs["container_labels"]["ostorlab.reference_scan_id"] == "ref-123"
    assert kwargs["container_labels"]["ostorlab.scan_id"] == "42"


def testCreateScanVolumeMounts_whenVolumeIsMissing_createsSharedScanVolumeMounts(
    mocker: plugin.MockerFixture,
) -> None:
    """Missing shared scan volumes should be created and mounted per scan."""
    mock_docker_client = mocker.MagicMock()
    mock_docker_client.info.return_value = {"Name": "host"}
    mock_docker_client.volumes.get.side_effect = [
        docker.errors.NotFound("missing"),
        mocker.MagicMock(),
    ]
    create_volume_mock = mock_docker_client.volumes.create
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mount_mock = mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.docker_types_services.Mount",
        side_effect=[
            mocker.Mock(spec=docker.types.Mount),
            mocker.Mock(spec=docker.types.Mount),
        ],
    )

    runtime_agent = agent_runtime.AgentRuntime(
        ostorlab.runtimes.definitions.AgentSettings(key="agent/org/name"),
        "scan-42",
        mock_docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )

    mounts = runtime_agent.create_scan_volume_mounts(
        [
            utils_defintions.Volume(
                name="repository_code", path="/code", read_only=False
            ),
            utils_defintions.Volume(name="shared_cache", path="/cache"),
        ]
    )

    assert len(mounts) == 2
    assert all(isinstance(mount, docker.types.Mount) for mount in mounts)
    mock_docker_client.volumes.get.assert_any_call("repository_code_scan-42")
    mock_docker_client.volumes.get.assert_any_call("shared_cache_scan-42")
    create_volume_mock.assert_called_once_with(
        name="repository_code_scan-42",
        labels={"ostorlab.universe": "scan-42"},
    )
    assert mount_mock.call_args_list[0].kwargs == {
        "target": "/code",
        "source": "repository_code_scan-42",
        "type": "volume",
        "read_only": False,
    }


def testCreateAgentService_always_serviceCreatedWithSwarmDefaultsSetExplicitly(
    mocker: plugin.MockerFixture,
) -> None:
    """Swarm fills unset spec fields with defaults when a client reads the spec with
    `insertDefaults=true`. A client that then resubmits that spec to scale the service sends values
    the stored spec never had, which Swarm reads as a changed task definition and answers by
    rolling the running tasks. Setting the fields at creation keeps the stored spec complete."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=[],
        mem_limit=420000,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )

    docker_client = mocker.MagicMock()
    runtime_agent = agent_runtime.AgentRuntime(
        definitions.AgentSettings(key="agent/org/name"),
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )
    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    kwargs = docker_client.services.create.call_args.kwargs
    assert kwargs["stop_grace_period"] == agent_runtime.STOP_GRACE_PERIOD
    assert kwargs["dns_config"] is not None
    assert "MemorySwappiness" in kwargs["resources"]
    assert kwargs["update_config"]["Parallelism"] == agent_runtime.UPDATE_PARALLELISM
    assert kwargs["update_config"]["Order"] == agent_runtime.UPDATE_ORDER
    assert kwargs["rollback_config"]["Parallelism"] == agent_runtime.UPDATE_PARALLELISM
    assert kwargs["rollback_config"]["Order"] == agent_runtime.UPDATE_ORDER


def testCreateAgentService_always_healthcheckProbesEveryStartIntervalWhileStarting(
    mocker: plugin.MockerFixture,
) -> None:
    """The agent service healthcheck is probed every 2 seconds during a 60 seconds start
    period, then every 30 seconds once the container is healthy."""
    agent_def = agent_definitions.AgentDefinition(
        name="agent_name_from_def",
        mounts=[],
        mem_limit=None,
        restart_policy="",
        open_ports=[],
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_agent_definition_from_label",
        return_value=agent_def,
    )
    mocker.patch.object(
        ostorlab.runtimes.definitions.AgentSettings,
        "container_image",
        property(container_name_mock),
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.update_agent_settings",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_settings_config",
        return_value=None,
    )
    mocker.patch(
        "ostorlab.runtimes.local.agent_runtime.AgentRuntime.create_definition_config",
        return_value=None,
    )
    docker_client = mocker.MagicMock(spec=docker.DockerClient)
    create_service_mock = docker_client.services.create
    agent_settings = definitions.AgentSettings(key="agent/org/name")
    runtime_agent = agent_runtime.AgentRuntime(
        agent_settings,
        "42",
        docker_client,
        mq_service=None,
        redis_service=None,
        jaeger_service=None,
        labels={},
    )

    runtime_agent.create_agent_service(network_name="test", extra_configs=[])

    healthcheck = create_service_mock.call_args.kwargs["healthcheck"]
    assert healthcheck["StartPeriod"] == 60 * 1000000000
    assert healthcheck["StartInterval"] == 2 * 1000000000
    assert healthcheck["Interval"] == 30 * 1000000000
