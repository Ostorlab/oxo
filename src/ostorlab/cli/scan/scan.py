"""Scan module that handles running a scan using a list of agent keys and a target asset."""

import click

from ostorlab.cli import input_validators
from ostorlab.cli.rootcli import rootcli
from ostorlab.runtimes import registry


@rootcli.group()
@click.option(
    "--runtime",
    type=click.Choice(["local", "litelocal", "cloud", "hybrid"]),
    help="""Runtime is in charge of preparing the environment to trigger a scan.\n
                    Specify which runtime to use: \n
                    local: on you local machine\n
                    litelocal: stripped down local runtime\n
                    cloud: list, stop and inspect Ostorlab cloud scans, running scans is not supported (requires login)\n
                    hybrid: running partially on Ostorlab cloud and partially on the local machine\n
                   """,
    default="local",
    required=True,
)
@click.option(
    "--bus-url",
    help="Bus URL, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--bus-vhost",
    help="Bus vhost, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--bus-management-url",
    help="Bus management URL, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--bus-exchange-topic",
    help="Bus exchange topic, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--network",
    help="Docker network to attach service and agents to.",
    required=False,
    hidden=True,
)
@click.option(
    "--redis-url",
    help="Redis URL, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--scan-id",
    help="Scan id, this flag is restricted to the lite local runtime..",
    required=False,
    hidden=True,
)
@click.option(
    "--labels",
    help="Additional container labels as key:value or key=value pairs. Can be specified multiple times.",
    required=False,
    hidden=True,
    multiple=True,
    callback=input_validators.validate_labels,
)
@click.option(
    "--experimental",
    "-x",
    "use_experimental_agents",
    is_flag=True,
    default=False,
    help="When set, experimental (prerelease) agent versions are eligible during install.",
    hidden=True,
)
@click.option(
    "--channel",
    "channel",
    default=None,
    help="Release channel to resolve agent versions from. Without it, stable versions are used.",
    hidden=True,
    callback=input_validators.validate_release_channel,
)
@click.option("--tracing/--no-tracing", help="Enable tracing mode", default=False)
@click.option(
    "--tracing-collector-url",
    help="Tracing Collector URL, this flag is restricted to the lite local runtime.",
    required=False,
    hidden=True,
)
@click.option(
    "--mq-exposed-ports",
    help="Ports to expose on RabbitMQ service_port1:host_port1,service_port2:host_port2",
    required=False,
    hidden=True,
    callback=input_validators.validate_port_binding_input,
)
@click.pass_context
def scan(
    ctx: click.core.Context,
    runtime: str,
    bus_url: str | None = None,
    bus_vhost: str | None = None,
    bus_management_url: str | None = None,
    bus_exchange_topic: str | None = None,
    scan_id: str | None = None,
    labels: dict[str, str] | None = None,
    use_experimental_agents: bool = False,
    channel: str | None = None,
    network: str | None = None,
    redis_url: str | None = None,
    tracing: bool = False,
    tracing_collector_url: str | None = None,
    mq_exposed_ports: str | None = None,
) -> None:
    """Use scan [subcommand] to list, start, pause, resume or stop a scan.\n
    Examples:\n
        - To show list of scans:\n
        oxo scan list\n
        - To stop a scan:\n
        oxo scan stop <scan-id>\n
        - To pause a scan and resume it later:\n
        oxo scan pause <scan-id>\n
        oxo scan resume <scan-id>\n
    """
    try:
        exposed_ports: dict[int, int] | None = None
        if mq_exposed_ports is not None:
            exposed_ports_list = mq_exposed_ports.split(",")
            exposed_ports = {
                int(port.split(":")[0]): int(port.split(":")[1])
                for port in exposed_ports_list
            }
        runtime_instance = registry.select_runtime(
            runtime,
            scan_id=scan_id,
            labels=labels or {},
            bus_url=bus_url,
            bus_vhost=bus_vhost,
            bus_management_url=bus_management_url,
            bus_exchange_topic=bus_exchange_topic,
            network=network,
            redis_url=redis_url,
            tracing=tracing,
            tracing_collector_url=tracing_collector_url,
            mq_exposed_ports=exposed_ports,
            gcp_logging_credential=ctx.obj.get("gcp_logging_credential"),
        )
        ctx.obj["runtime"] = runtime_instance
        ctx.obj["use_experimental_agents"] = use_experimental_agents
        ctx.obj["channel"] = channel
    except registry.RuntimeNotFoundError as e:
        raise click.ClickException(
            f"The selected runtime {runtime} is not supported."
        ) from e
    except ValueError as e:
        raise click.ClickException(f"Error initializing runtime {runtime}.") from e
