"""Runtime agent module gives access to methods to create the specific agent configurations & run the agent.

Usage
    agent_runtime = AgentRuntime(agent_settings, runtime_name, docker_client, mq_service, redis_service, jaeger_service)
    agent_service = agent_runtime.create_agent_service(network_name, extra_configs)
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import random
import typing
import uuid
from typing import Any

import docker
from docker import constants
from docker import errors
from docker.types import services as docker_types_services

from ostorlab import configuration_manager
from ostorlab import exceptions
from ostorlab.agent import definitions as agent_definitions
from ostorlab.runtimes import definitions
from ostorlab.runtimes.local.services import jaeger
from ostorlab.runtimes.local.services import mq
from ostorlab.runtimes.local.services import redis
from ostorlab.utils import definitions as utils_definitions

logger = logging.getLogger(__name__)

MOUNT_VARIABLES = {"$CONFIG_HOME": str(configuration_manager.OSTORLAB_PRIVATE_DIR)}

HEALTHCHECK_HOST = "0.0.0.0"
HEALTHCHECK_PORT = 5000
SECOND = 1000000000
HEALTHCHECK_RETRIES = 10
HEALTHCHECK_TIMEOUT = 30 * SECOND
HEALTHCHECK_START_PERIOD = 60 * SECOND
HEALTHCHECK_START_INTERVAL = 2 * SECOND
HEALTHCHECK_INTERVAL = 30 * SECOND
MAX_SERVICE_NAME_LEN = 63
MAX_RANDOM_NAME_LEN = 5
# Swarm stores these fields only when they are set explicitly, and fills them in on read when
# asked for defaults. A client that scales a service by re-fetching the spec with
# `insertDefaults=true` then submits values the stored spec never had, which Swarm reads as a
# changed task definition and answers by rolling the running tasks. Setting them at creation
# keeps the stored spec complete so no such diff can appear. Values match Docker's own defaults.
STOP_GRACE_PERIOD = 10 * SECOND
UPDATE_MONITOR = 5 * SECOND
UPDATE_PARALLELISM = 1
UPDATE_FAILURE_ACTION: typing.Literal["pause"] = "pause"
UPDATE_MAX_FAILURE_RATIO = 0
UPDATE_ORDER: typing.Literal["stop-first"] = "stop-first"


class _MountParser(typing.Protocol):
    parse_mount_string: typing.Callable[[str], docker_types_services.Mount]


class Error(exceptions.OstorlabError):
    """Base Error."""


class MissingAgentDefinitionLabel(Error):
    """Agent definition label is missing from the agent image. This is likely due to the agent built directly with a
    docker command and not agent build."""


class ServiceNameTooLong(Error):
    """Raised when the agent definition service_name exceeds the maximum allowed length."""


def _parse_mount_string_windows(string: str) -> docker_types_services.Mount:
    """Handles parsing mounts on Windows OS."""
    parts = string.split(":")
    if len(parts) == 1:
        # This supposes only having a target like /root.
        return docker_types_services.Mount(target=parts[0], source=None)
    elif len(parts) == 2:
        # This supposes having a source linux style and target. Like /var/run/docker.sock:/var/run/docker.sock.
        target = parts[1]
        source = parts[0]
        mount_type: typing.Literal["volume", "bind"] = "volume"
        if source.startswith("/"):
            # Paths likes /var/run/docker.sock map to //var/run/docker.sock on windows.
            source = f"/{source}"
            mount_type = "bind"
        return docker_types_services.Mount(
            target, source, read_only=False, type=mount_type
        )
    elif len(parts) == 3:
        # This supposes two cases. First case is windows style with linux, like C:/Users/bob:/root. The second
        # case is /root:/root:ro
        if parts[2] in ("ro", "rw", "z", "Z"):
            target = parts[1]
            source = parts[0]
            mount_type = "volume"
            if source.startswith("/"):
                # Paths likes /var/run/docker.sock map to //var/run/docker.sock on windows.
                source = f"/{source}"
                mount_type = "bind"
            read_only = parts[2] != "rw"
            return docker_types_services.Mount(
                target, source, read_only=read_only, type=mount_type
            )
        else:
            target = parts[2]
            source = ":".join(parts[:2])
            source = source.replace("\\", "/")
            mount_type = "bind"
            return docker_types_services.Mount(
                target, source, read_only=False, type=mount_type
            )
    elif len(parts) == 4:
        # This covers the case C:/Users/bob:/root:ro
        target = parts[2]
        source = ":".join(parts[:2])
        source = source.replace("\\", "/")
        mount_type = "bind"
        read_only = not (len(parts) == 3 or parts[3] == "rw")
        return docker_types_services.Mount(
            target, source, read_only=read_only, type=mount_type
        )
    else:
        raise errors.InvalidArgument(f'Invalid mount format "{string}"')


def _parse_mount_string_unix(string: str) -> docker_types_services.Mount:
    """Handles parsing of mounts on Unix OS like Linux, Cygwin and MacOS."""
    parts = string.split(":")
    if len(parts) > 3:
        raise errors.InvalidArgument(f'Invalid mount format "{string}"')
    if len(parts) == 1:
        return docker_types_services.Mount(target=parts[0], source=None)
    else:
        target = parts[1]
        source = parts[0]
        mount_type: typing.Literal["volume", "bind"] = "volume"
        if source.startswith("/"):
            mount_type = "bind"
        read_only = not (len(parts) == 2 or parts[2] == "rw")
        return docker_types_services.Mount(
            target, source, read_only=read_only, type=mount_type
        )


def _parse_mount_string(string: str) -> docker_types_services.Mount:
    """This is a fix to a bug in the Docker Python API by monkey patching the buggy method.

    The method is knowingly not supporting Windows. Until a fix PR is merged, we are hot patching the method to handle
    windows paths with : like C:/Users/bob/:/root.
    """
    if constants.IS_WINDOWS_PLATFORM:
        return _parse_mount_string_windows(string)
    else:
        return _parse_mount_string_unix(string)


typing.cast(
    _MountParser, docker_types_services.Mount
).parse_mount_string = _parse_mount_string


class AgentRuntime:
    """Class to consolidate the agent settings and agent default definition, and create the agent service."""

    def __init__(
        self,
        agent_settings: definitions.AgentSettings,
        runtime_name: int | str,
        docker_client: docker.DockerClient,
        mq_service: typing.Optional[mq.LocalRabbitMQ],
        redis_service: typing.Optional[redis.LocalRedis],
        jaeger_service: typing.Optional[jaeger.LocalJaeger],
        gcp_logging_credential: typing.Optional[str] = None,
        labels: typing.Optional[dict[str, str]] = None,
    ) -> None:
        """Constructs all the necessary attributes for the object.

        Args:
            agent: an agent definition containing all the settings of how agent should run and what arguments to pass.
            runtime_name: local runtime instance name.
            docker_client: docker client.
        """
        # Unique identifier to allow running multiple instance of the same agent with different configs.
        self._uuid = uuid.uuid4()
        self._docker_client = docker_client
        self.agent = agent_settings
        self.image_name = typing.cast(str, agent_settings.container_image).split(
            ":", maxsplit=1
        )[0]
        self.runtime_name = runtime_name
        self.labels = labels if labels is not None else {}
        self.mq_service = mq_service
        self.redis_service = redis_service
        self.jaeger_service = jaeger_service
        self._gcp_logging_credential = gcp_logging_credential
        self._host_hostname = self._docker_client.info().get("Name")
        self.update_agent_settings()

    def create_settings_config(self) -> docker.types.ConfigReference:
        """Create a docker configuration of the  agent settings.

        Returns:
            docker ConfigReference of the settings configuration
        """
        agent_instance_settings_proto = self.agent.to_raw_proto()
        # The name is hashed to work around size limitation of Docker Config.
        config_name = hashlib.md5(
            f"config_settings_{self.image_name}_{self.runtime_name}_{self._uuid}".encode()
        ).hexdigest()

        try:
            settings_config = self._docker_client.configs.get(config_name)
            logger.warning("found existing config %s, config will removed", config_name)
            settings_config.remove()
        except docker.errors.NotFound:
            logger.debug("all good, config %s is new", config_name)

        docker_config = self._docker_client.configs.create(
            name=config_name,
            labels={"ostorlab.universe": self.runtime_name},
            data=agent_instance_settings_proto,
        )
        return docker.types.ConfigReference(
            config_id=typing.cast(str, docker_config.id),
            config_name=config_name,
            filename="/tmp/settings.binproto",
        )

    def create_definition_config(self) -> docker.types.ConfigReference:
        """Create a docker configuration of the  agent definition.

        Returns:
            docker configuration reference of the agent definition configuration.
        """
        agent_definition = self._docker_client.images.get(
            typing.cast(str, self.agent.container_image)
        ).labels.get("agent_definition")
        # The name is hashed to work around size limitation of Docker Config.
        config_name = hashlib.md5(
            f"config_definition_{self.image_name}__{self.runtime_name}_{self._uuid}".encode()
        ).hexdigest()

        try:
            settings_config = self._docker_client.configs.get(config_name)
            logger.warning("found existing config %s, config will removed", config_name)
            settings_config.remove()
        except docker.errors.NotFound:
            logger.debug("all good, config %s is new", config_name)

        docker_config = self._docker_client.configs.create(
            name=config_name,
            labels={"ostorlab.universe": self.runtime_name},
            data=str.encode(typing.cast(str, agent_definition)),
        )
        return docker.types.ConfigReference(
            config_id=typing.cast(str, docker_config.id),
            config_name=config_name,
            filename="/tmp/ostorlab.yaml",
        )

    def create_agent_definition_from_label(self) -> agent_definitions.AgentDefinition:
        """Read the agent yaml definition from the docker image labels.

        Returns:
            the agent definition.
        """
        docker_image = self._docker_client.images.get(
            typing.cast(str, self.agent.container_image)
        )
        yaml_definition_string = docker_image.labels.get("agent_definition")
        if yaml_definition_string is None:
            raise MissingAgentDefinitionLabel(
                f"agent definition label is missing from image {docker_image.tags[0]}"
            )
        with io.StringIO(yaml_definition_string) as file:
            agent_definition = agent_definitions.AgentDefinition.from_yaml(file)
            return agent_definition

    def update_agent_settings(self) -> None:
        """Update agent settings with values from the local runtime."""
        self.agent.bus_url = typing.cast(mq.LocalRabbitMQ, self.mq_service).url
        self.agent.bus_exchange_topic = f"ostorlab_topic_{self.runtime_name}"
        self.agent.bus_management_url = typing.cast(
            mq.LocalRabbitMQ, self.mq_service
        ).management_url
        self.agent.bus_vhost = typing.cast(mq.LocalRabbitMQ, self.mq_service).vhost
        self.agent.healthcheck_host = HEALTHCHECK_HOST
        self.agent.healthcheck_port = HEALTHCHECK_PORT
        self.agent.redis_url = typing.cast(redis.LocalRedis, self.redis_service).url
        self.agent.tracing_collector_url = (
            self.jaeger_service.url if self.jaeger_service is not None else None
        )

    def create_docker_healthchek(self) -> docker.types.Healthcheck:
        """Create a docker healthcheck configuration for the agent service.

        Until the container is healthy, during the start period, the healthcheck is probed
        every start interval, then every interval once the container is healthy.

        Returns:
            docker healthcheck configuration.
        """
        healthcheck = docker.types.Healthcheck(
            test=["CMD", "ostorlab", "agent", "healthcheck"],
            retries=HEALTHCHECK_RETRIES,
            timeout=HEALTHCHECK_TIMEOUT,
            start_period=HEALTHCHECK_START_PERIOD,
            interval=HEALTHCHECK_INTERVAL,
        )
        healthcheck["StartInterval"] = HEALTHCHECK_START_INTERVAL
        return healthcheck

    def replace_variable_mounts(self, mounts: typing.Sequence[str]) -> list[str]:
        """Replace path variables for the container mounts

        Args:
            mounts: List of src:dst paths to mount
        """

        replaced_mounts = []
        for mount in mounts:
            for mount_variable, mount_value in MOUNT_VARIABLES.items():
                mount = mount.replace(mount_variable, mount_value)
            replaced_mounts.append(mount)
        return replaced_mounts

    def create_scan_volume_mounts(
        self, volumes: list[utils_definitions.Volume]
    ) -> list[docker.types.Mount]:
        """Ensure each declared shared scan volume exists and build its mount.

        Agents declaring the same logical volume name share a single per-scan
        Docker volume, named `{name}_{runtime_name}`. The volume is created
        empty on first use; later writes by any agent are visible to all.

        Args:
            volumes: Shared scan volumes declared in the agent definition.

        Returns:
            List of docker Mounts for the declared volumes.
        """
        volume_mounts = []
        for volume in volumes:
            volume_name = f"{volume.name}_{self.runtime_name}"
            try:
                self._docker_client.volumes.get(volume_name)
            except errors.NotFound:
                self._docker_client.volumes.create(
                    name=volume_name,
                    labels={"ostorlab.universe": self.runtime_name},
                )
            volume_mounts.append(
                docker_types_services.Mount(
                    target=volume.path,
                    source=volume_name,
                    type="volume",
                    read_only=volume.read_only,
                )
            )
        return volume_mounts

    def create_agent_service(
        self,
        network_name: str,
        extra_configs: typing.Optional[list[docker.types.ConfigReference]] = None,
        extra_mounts: typing.Optional[list[docker.types.Mount]] = None,
        replicas: int = 1,
    ) -> docker.models.services.Service:
        """Create the docker agent service with proper configs and policies.

        Swarm service names are unique on the whole host, and several universes can run on it: every name ends with the
        universe and a random number. A configured service name stays the alias of the service on the private network of
        the universe, where the other agents reach it by that name.

        Args:
            replicas:  number of replicas to create
            network_name: network name to attach the service to.
            extra_configs: list of docker ConfigReferences that will be exposed to the service.

        Returns:
            the agent docker service.
        """
        agent_definition = self.create_agent_definition_from_label()
        self.agent.open_ports = self.agent.open_ports or agent_definition.open_ports
        if self.agent.open_ports:
            endpoint_spec = typing.cast(
                typing.Callable[..., docker_types_services.EndpointSpec],
                docker_types_services.EndpointSpec,
            )(ports=utils_definitions.to_endpoint_port_configs(self.agent.open_ports))
        else:
            endpoint_spec = typing.cast(
                typing.Callable[..., docker_types_services.EndpointSpec],
                docker_types_services.EndpointSpec,
            )(mode="dnsrr")

        configs = []
        configs.append(self.create_settings_config())
        configs.append(self.create_definition_config())
        if extra_configs is not None:
            configs.extend(extra_configs)

        raw_mounts = self.agent.mounts or agent_definition.mounts
        mounts: list[str | docker.types.Mount] = list(
            self.replace_variable_mounts(raw_mounts)
        )
        mounts.extend(self.create_scan_volume_mounts(agent_definition.volumes))
        if extra_mounts is not None:
            mounts.extend(extra_mounts)

        constraints = self.agent.constraints or agent_definition.constraints
        mem_limit = self.agent.mem_limit or agent_definition.mem_limit
        restart_policy = (
            self.agent.restart_policy or agent_definition.restart_policy or "on-failure"
        )
        caps = self.agent.caps or agent_definition.caps or []

        group_service_name = self.agent.service_name
        definition_service_name = agent_definition.service_name
        if group_service_name is not None:
            service_name = group_service_name
        elif definition_service_name is not None:
            service_name = definition_service_name
        else:
            service_name = None

        if service_name is not None:
            if len(service_name) > MAX_SERVICE_NAME_LEN:
                raise ServiceNameTooLong(
                    f'service name "{service_name}" exceeds max length of {MAX_SERVICE_NAME_LEN}'
                )
            base_name = service_name
            network: str | docker_types_services.NetworkAttachmentConfig = (
                docker_types_services.NetworkAttachmentConfig(
                    target=network_name, aliases=[service_name]
                )
            )
        else:
            base_name = (
                typing.cast(str, self.agent.container_image)
                .split(":")[0]
                .replace(".", "")
            )
            network = network_name

        base_service_name = f"{base_name}_{self.runtime_name}"
        random_suffix = "_" + str(random.randrange(0, 9999))
        if len(base_service_name) + len(random_suffix) <= MAX_SERVICE_NAME_LEN:
            docker_service_name = base_service_name + random_suffix
        else:
            docker_service_name = (
                base_service_name[: MAX_SERVICE_NAME_LEN - len(random_suffix)]
                + random_suffix
            )

        # `Resources` is built as a plain dict rather than with `docker_types_services.Resources`,
        # which has no parameter for `MemorySwappiness`. Swarm defaults that field when it is
        # unset, so leaving it out keeps the stored spec incomplete.
        resources: dict[str, Any] = {"MemorySwappiness": None}
        if mem_limit is not None:
            resources["Limits"] = {"MemoryBytes": mem_limit}

        env = [
            f"UNIVERSE={self.runtime_name}",
            f"SERVICE_NAME={docker_service_name}",
            f"HOST_HOSTNAME={self._host_hostname}",
        ]

        if self._gcp_logging_credential is not None:
            env.append(
                f"GCP_LOGGING_CREDENTIAL={base64.b64encode(self._gcp_logging_credential.encode()).decode()}"
            )

        agent_service = typing.cast(
            typing.Callable[..., docker.models.services.Service],
            self._docker_client.services.create,
        )(
            image=self.agent.container_image,
            networks=[network],
            env=env,
            name=docker_service_name,
            restart_policy=docker_types_services.RestartPolicy(
                condition=typing.cast(
                    typing.Literal["none", "on-failure", "any"], restart_policy
                )
            ),
            mounts=mounts,
            healthcheck=self.create_docker_healthchek(),
            labels={
                "ostorlab.universe": self.runtime_name,
                ## queue_name is used by the autoscaler to identify agent queues and to decide on exclusion/inclusion.
                ## An agent declares its queue as `<agent_settings.service_name or agent_definition.name>_queue` (see
                ## agent.py), so the label follows the same rule: the service name set on the group, never the one of
                ## the agent definition, which only names the docker service.
                "ostorlab.queue_name": group_service_name
                if group_service_name is not None and group_service_name != ""
                else agent_definition.name,
            },
            container_labels=self.labels
            | {
                "ostorlab.scan_id": self.runtime_name,
            },
            configs=configs,
            constraints=constraints,
            endpoint_spec=endpoint_spec,
            resources=resources,
            cap_add=caps,
            mode=docker_types_services.ServiceMode("replicated", replicas),
            stop_grace_period=STOP_GRACE_PERIOD,
            dns_config=docker_types_services.DNSConfig(),
            update_config=docker_types_services.UpdateConfig(
                parallelism=UPDATE_PARALLELISM,
                failure_action=UPDATE_FAILURE_ACTION,
                monitor=UPDATE_MONITOR,
                max_failure_ratio=UPDATE_MAX_FAILURE_RATIO,
                order=UPDATE_ORDER,
            ),
            rollback_config=docker_types_services.RollbackConfig(
                parallelism=UPDATE_PARALLELISM,
                failure_action=UPDATE_FAILURE_ACTION,
                monitor=UPDATE_MONITOR,
                max_failure_ratio=UPDATE_MAX_FAILURE_RATIO,
                order=UPDATE_ORDER,
            ),
        )

        return agent_service
