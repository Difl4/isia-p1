"""Run a scenario with SPADE agents, in lockstep with the simulator.

Run with::

    python -m traffic.experiments.run_agents scenarios/rush_hour.json --policy fixed:tuned

The results go to the same place and in the same format as those of
``run_baseline``, so the two can be compared directly.

Policies:

* ``maxpressure`` or ``maxpressure:<period>``: one max-pressure controller per
  intersection and one sensor per link entering an intersection. The sensors
  report every ``period`` seconds, 1 if omitted. A controller without fresh
  readings follows the scenario's ``tuned`` plan.
* ``system``, ``system:strict``, ``system:noverify``, ``system:nocorridor``,
  ``system:fcfs`` or ``system:bdi``: the whole system. On top
  of the above, the sensors report stalls, connected vehicles report what they
  see, the controllers verify incidents and contract the units. Phone calls still come,
  as late as in the conventional response, but go to the local controller as one
  more source instead of to a dispatcher. Emergency vehicles ask each
  controller ahead for a green corridor. ``strict`` confirms only with
  independent sources; ``noverify`` confirms an incident on its first report;
  ``nocorridor`` leaves the emergency vehicles without agents, so they cross as
  they would without the system; ``fcfs`` keeps the corridors but settles two
  that collide by who asked first, instead of by the priority auction; ``bdi``
  adds the city's incident manager, a BDI agent that decides where the units
  go first and asks the controllers to make it so
  (``traffic.agents.incident_manager``).
* ``fixed:<plan>``: one agent per intersection follows a fixed plan of the
  scenario. Its results must match ``run_baseline`` exactly, which checks the
  lockstep execution.

In a scenario with controller failures, each failing controller leaves the run
at the start of its failure, and its signal follows the ``tuned`` plan, as in
the references (``traffic.sim.failures``). At the end of the failure a new
controller starts, knowing nothing of the old one.

``--share`` and ``--compliance`` replace the scenario's share of connected
vehicles and the share of their drivers who follow route advice, and add them
to the name of the results folder.
"""

import argparse
import dataclasses
import json
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from traffic.agents.controller import ControllerConfig, MaxPressureController
from traffic.agents.corridors import CorridorConfig
from traffic.agents.emergency import EmergencyLogic, EmergencyVehicleAgent
from traffic.agents.fixed_controller import FixedPlanController
from traffic.agents.hotline import Hotline
from traffic.agents.incident_manager import IncidentManager
from traffic.agents.sensor import LinkSensor
from traffic.agents.unit import ResponseUnit
from traffic.agents.vehicle import ConnectedFleet
from traffic.agents.verification import VerificationConfig
from traffic.experiments.run_baseline import (
    conventional_dispatch,
    log_run_end,
    new_world,
    save_summary,
)
from traffic.mas.lockstep import SimAgent, Simulation
from traffic.mas.runtime import run_checked
from traffic.mas.views import EmergencyView, LinkSensing
from traffic.sim.demand import emergency_trips
from traffic.sim.failures import FALLBACK_PLAN, SignalCabinet, transitions
from traffic.sim.metrics import EventLog, compute_metrics, read_events
from traffic.sim.network import RoadNetwork
from traffic.sim.scenario import Scenario, load_scenario
from traffic.sim.world import EventSink, World

XMPP_DOMAIN = "localhost"
PASSWORD = "traffic"

ControllerFactory = Callable[[int], SimAgent]


@dataclass
class Deployment:
    """The agents of one run.

    Attributes:
        agents: Agents that live for the whole run, unless they fail.
        fleet: Starts and stops the connected vehicles, if there are any.
        handles_incidents: Whether the agents detect and clear incidents. If
            not, the conventional response does.
        controllers: The controller agent of each intersection, among
            ``agents``.
        new_controller: Creates the controller of an intersection again, given
            how many times it has restarted, after a failure.
    """

    agents: list[SimAgent] = field(default_factory=list)
    fleet: ConnectedFleet | None = None
    handles_incidents: bool = False
    controllers: dict[str, SimAgent] = field(default_factory=dict)
    new_controller: dict[str, ControllerFactory] = field(default_factory=dict)


def _with_controllers(
    before: list[SimAgent],
    new_controller: dict[str, ControllerFactory],
    after: list[SimAgent] | None = None,
) -> Deployment:
    """Create the first controller of each intersection and add it to the agents.

    Args:
        before: Agents that come before the controllers.
        new_controller: Creates the controller of each intersection.
        after: Agents that come after the controllers.

    Returns:
        The deployment, without a connected fleet.
    """
    controllers = {node: factory(0) for node, factory in new_controller.items()}
    return Deployment(
        before + list(controllers.values()) + (after or []),
        controllers=controllers,
        new_controller=new_controller,
    )


class Outages:
    """Takes failing controllers out of the run and starts them again.

    While a controller is down, its signal cabinet follows the fixed plan. Like
    the world, this belongs to the environment: it decides nothing for the
    agents and passes nothing between them.
    """

    def __init__(self, scenario: Scenario, sim: Simulation, deployment: Deployment) -> None:
        """Prepare the failures of a run.

        Args:
            scenario: Scenario being run.
            sim: The simulation the agents live in.
            deployment: The agents of the run, whose controllers fail.
        """
        self._sim = sim
        self._deployment = deployment
        self._cabinet = SignalCabinet(
            scenario.controller_failures,
            scenario.fixed_plans[FALLBACK_PLAN],
        ) if scenario.controller_failures else None
        self._restarts: dict[str, int] = defaultdict(int)

    async def update(self) -> None:
        """Fail or restart the controllers due now, then run the cabinets.

        Call it once per second, before the simulation steps.
        """
        if self._cabinet is None:
            return
        deployment = self._deployment
        for kind, node in transitions(self._cabinet.failures, self._sim.now):
            self._sim.log(kind, node=node)
            if kind == "controller_failed":
                agent = deployment.controllers.pop(node)
                deployment.agents.remove(agent)
                self._sim.disable(agent)
                await agent.stop()
            else:
                self._restarts[node] += 1
                agent = deployment.new_controller[node](self._restarts[node])
                deployment.controllers[node] = agent
                deployment.agents.append(agent)
                await agent.start()
        self._cabinet.act(self._sim.world)


AgentFactory = Callable[[Scenario, Simulation, str, str], Deployment]


def agent_jid(prefix: str, name: str) -> str:
    """Build a JID that is unique within the process.

    Args:
        prefix: Identifies the run, so agents of successive runs never clash.
        name: Name of the agent within the run.

    Returns:
        The JID.
    """
    return f"{prefix}{name}".lower() + f"@{XMPP_DOMAIN}"


def fixed_plan_agents(
    scenario: Scenario, sim: Simulation, prefix: str, plan_name: str
) -> list[SimAgent]:
    """Create one fixed-plan controller per intersection.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        plan_name: Key of the plan in ``scenario.fixed_plans``.

    Returns:
        The agents, not yet started.

    Raises:
        KeyError: If the scenario has no plan with that name.
    """
    plan = scenario.fixed_plans[plan_name]

    def factory(node: str) -> ControllerFactory:
        return lambda _: FixedPlanController(
            agent_jid(prefix, f"ctrl_{node}"), PASSWORD, sim, node, plan
        )

    return _with_controllers(
        [], {node: factory(node) for node in sim.world.network.intersections}
    )


def _signal_agents(
    scenario: Scenario,
    sim: Simulation,
    prefix: str,
    config: ControllerConfig,
    with_incidents: bool,
    supervisor: str | None = None,
) -> Deployment:
    """Create the sensors and the max-pressure controllers, and the units if asked.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        config: Configuration of every controller.
        with_incidents: Whether the sensors report stalls, the controllers
            verify incidents and contract the scenario's units.
        supervisor: JID of the city's incident manager, which the controllers
            keep informed, if there is one.

    Returns:
        The agents, not yet started: sensors, then controllers, then units.

    Raises:
        KeyError: If the scenario has no ``tuned`` plan to fall back on.
    """
    fallback = scenario.fixed_plans[FALLBACK_PLAN]
    network = sim.world.network
    units = {
        unit.name: unit_jid(prefix, unit.name) for unit in scenario.units
    } if with_incidents else None

    sensors: list[SimAgent] = []
    new_controller: dict[str, ControllerFactory] = {}
    for node in network.intersections:
        entering = [link.id for link in network.in_links[node]]
        for link_id in entering:
            jid = sensor_jid(prefix, network, link_id)
            sensing = LinkSensing(sim.world, link_id, scenario.sensors, sim.rng_for(jid))
            verifier = controller_jid(prefix, node) if with_incidents else None
            sensors.append(LinkSensor(jid, PASSWORD, sim, sensing, verifier))
        neighbours = {
            link.target: controller_jid(prefix, link.target)
            for link in network.out_links[node]
            if not network.is_terminal(link.target)
        }
        new_controller[node] = _controller_factory(
            sim,
            node,
            controller_jid(prefix, node),
            sensors={link_id: sensor_jid(prefix, network, link_id) for link_id in entering},
            neighbours=neighbours,
            fallback=fallback,
            config=config,
            units=units,
            supervisor=supervisor,
        )
    responders: list[SimAgent] = [
        ResponseUnit(unit_jid(prefix, unit.name), PASSWORD, sim, unit)
        for unit in scenario.units
    ] if with_incidents else []
    return _with_controllers(sensors, new_controller, responders)


def _controller_factory(sim: Simulation, node: str, jid: str, **options) -> ControllerFactory:
    """Return a function that creates the controller of an intersection.

    Args:
        sim: The simulation the agent lives in.
        node: The intersection.
        jid: The controller's JID, the same in every life.
        **options: The other arguments of ``MaxPressureController``.
    """
    return lambda incarnation: MaxPressureController(
        jid, PASSWORD, sim, node, incarnation=incarnation, **options
    )


def sensor_jid(prefix: str, network: RoadNetwork, link_id: str) -> str:
    """JID of the sensor of a link."""
    link = network.links[link_id]
    return agent_jid(prefix, f"sens_{link.source}_{link.target}")


def controller_jid(prefix: str, node: str) -> str:
    """JID of the controller of an intersection."""
    return agent_jid(prefix, f"ctrl_{node}")


def unit_jid(prefix: str, name: str) -> str:
    """JID of a response unit."""
    return agent_jid(prefix, f"unit_{name}")


def manager_jid(prefix: str) -> str:
    """JID of the city's incident manager."""
    return agent_jid(prefix, "incident_manager")


def emergency_jid(prefix: str, name: str) -> str:
    """JID of an emergency vehicle."""
    return agent_jid(prefix, f"emerg_{name}")


def corridor_config(scenario: Scenario, auction: bool = True) -> CorridorConfig:
    """Corridor windows that fit the signal limits of a scenario.

    The lead covers the clearance, and the hold before it covers a whole
    minimum green after a clearance, with two seconds to spare in each, so a
    vehicle with a corridor always finds its phase green.

    Args:
        scenario: Scenario being run.
        auction: Whether conflicting corridors go to a priority auction,
            rather than to whoever asked first.
    """
    signals = scenario.signals
    return CorridorConfig(
        lead_s=signals.clearance_s + 2,
        hold_s=signals.min_green_s + signals.clearance_s + 2,
        auction=auction,
    )


def emergency_agents(
    scenario: Scenario, sim: Simulation, prefix: str, supervisor: str | None = None
) -> list[SimAgent]:
    """Create one agent per emergency vehicle of the scenario.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        supervisor: JID of the city's incident manager, which the vehicles tell
            their route, if there is one.

    Returns:
        The agents, not yet started.
    """
    agents: list[SimAgent] = []
    for trip in emergency_trips(sim.world.network, scenario.emergency):
        jid = emergency_jid(prefix, trip.name)
        logic = EmergencyLogic(
            jid,
            EmergencyView(sim.world, trip.name),
            sim.world.network,
            controller_for=lambda node: controller_jid(prefix, node),
            urgency=trip.urgency,
            credits=scenario.emergency.priority_credits,
            supervisor=supervisor,
        )
        agents.append(EmergencyVehicleAgent(jid, PASSWORD, sim, logic, trip.depart_s))
    return agents


def max_pressure_agents(
    scenario: Scenario, sim: Simulation, prefix: str, period: str
) -> Deployment:
    """Create the sensors and the max-pressure controllers, for signals only.

    Incidents are left to the conventional response.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        period: Seconds between readings, as text; 1 if empty.

    Returns:
        The agents, not yet started.

    Raises:
        KeyError: If the scenario has no ``tuned`` plan to fall back on.
        ValueError: If the period is not a positive whole number.
    """
    config = ControllerConfig(reading_period_s=int(period) if period else 1)
    return _signal_agents(scenario, sim, prefix, config, with_incidents=False)


def system_agents(
    scenario: Scenario, sim: Simulation, prefix: str, variant: str
) -> Deployment:
    """Create the whole system: signals, incident handling and connected vehicles.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        variant: Empty for the system as designed; ``strict`` to confirm only
            with independent sources, without the persistence rule;
            ``noverify`` to confirm an incident on the first report;
            ``nocorridor`` to leave the emergency vehicles without agents; or
            ``fcfs`` to settle conflicting corridors by who asked first,
            without the priority auction; or ``bdi`` to add the city's incident
            manager. The variants measure what each part of the system buys.

    Returns:
        The agents, not yet started, and the connected fleet.

    Raises:
        ValueError: If the variant is unknown.
    """
    variants = {
        "": VerificationConfig(),
        "strict": VerificationConfig(persistence=0),
        "noverify": VerificationConfig(min_sources=1, min_weight=0),
        "nocorridor": VerificationConfig(),
        "fcfs": VerificationConfig(),
        "bdi": VerificationConfig(),
    }
    if variant not in variants:
        raise ValueError(f"Unknown variant of the system: {variant!r}")
    config = dataclasses.replace(
        ControllerConfig(),
        verification=variants[variant],
        corridor=corridor_config(scenario, auction=variant != "fcfs"),
    )
    network = sim.world.network
    fleet = ConnectedFleet(
        sim,
        scenario.connected,
        jid_for=lambda vehicle: agent_jid(prefix, f"veh_{vehicle}"),
        password=PASSWORD,
        verifier_for=lambda link: controller_jid(prefix, network.links[link].target),
    )
    hotline = Hotline(
        agent_jid(prefix, "hotline"),
        PASSWORD,
        sim,
        scenario.incidents,
        scenario.conventional_response.report_after_s,
        verifier_for=lambda link: controller_jid(prefix, network.links[link].target),
    )
    supervisor = manager_jid(prefix) if variant == "bdi" else None
    if supervisor is not None:
        # The manager's messages draw their losses from a generator of their
        # own, so every other message is lost or delivered as in ``system``.
        sim.network.isolate(supervisor, sim.rng_for(f"network:{supervisor}"))
    deployment = _signal_agents(
        scenario, sim, prefix, config, with_incidents=True, supervisor=supervisor
    )
    deployment.agents.append(hotline)
    if variant != "nocorridor":
        deployment.agents += emergency_agents(scenario, sim, prefix, supervisor)
    if supervisor is not None:
        deployment.agents.append(IncidentManager(supervisor, PASSWORD, sim))
    deployment.fleet = fleet
    deployment.handles_incidents = True
    return deployment


POLICIES: dict[str, AgentFactory] = {
    "fixed": fixed_plan_agents,
    "maxpressure": max_pressure_agents,
    "system": system_agents,
}


def parse_policy(policy: str) -> tuple[AgentFactory, str]:
    """Split a policy such as ``fixed:tuned`` into its factory and argument.

    Args:
        policy: Policy name, optionally followed by a colon and an argument.

    Returns:
        The function that creates the agents, and the argument.

    Raises:
        ValueError: If the policy is unknown.
    """
    name, _, argument = policy.partition(":")
    if name not in POLICIES:
        raise ValueError(f"Unknown policy {name!r}; known: {sorted(POLICIES)}")
    return POLICIES[name], argument


async def simulate_with_agents(
    scenario: Scenario, policy: str, seed: int, sink: EventSink, prefix: str
) -> World:
    """Run the whole scenario with agents controlling the signals.

    Unless the policy's agents handle incidents themselves, the conventional
    response does: phone reports and a central dispatcher.

    Args:
        scenario: Scenario to run.
        policy: Which agents to create, such as ``fixed:tuned``.
        seed: Seed for the travel demand and for every agent.
        sink: Receives the events of the run.
        prefix: Prefix of the JIDs of this run.

    Returns:
        The world in its final state.
    """
    factory, argument = parse_policy(policy)
    world = new_world(scenario, seed, sink)
    sim = Simulation(world, seed, scenario.network, sink)
    deployment = factory(scenario, sim, prefix, argument)
    dispatch = None if deployment.handles_incidents else conventional_dispatch(scenario, world)
    outages = Outages(scenario, sim, deployment)
    try:
        for agent in deployment.agents:
            await agent.start()
        while world.time < scenario.duration_s:
            if deployment.fleet is not None:
                await deployment.fleet.update()
            if dispatch is not None:
                dispatch.act(world)
            await outages.update()
            await sim.step()
    finally:
        if deployment.fleet is not None:
            await deployment.fleet.stop()
        for agent in deployment.agents:
            await agent.stop()
    log_run_end(world, sink)
    return world


async def run_with_agents(
    scenario: Scenario, policy: str, seed: int, events_path: Path, prefix: str
) -> dict:
    """Simulate one run with agents, log its events and compute its metrics.

    Args:
        scenario: Scenario to run.
        policy: Which agents to create, such as ``fixed:tuned``.
        seed: Seed of the run.
        events_path: JSON Lines file to write the events to.
        prefix: Prefix of the JIDs of this run.

    Returns:
        Metrics of the run.
    """
    with EventLog(events_path) as log:
        log(
            {
                "t": 0,
                "type": "run_started",
                "scenario": scenario.name,
                "policy": f"agents_{policy}",
                "seed": seed,
            }
        )
        await simulate_with_agents(scenario, policy, seed, log, prefix)
    return compute_metrics(
        read_events(events_path), scenario.warmup_s, scenario.event_zone
    )


def with_connected(
    scenario: Scenario, share: float | None, compliance: float | None
) -> tuple[Scenario, str]:
    """Replace the shares of connected vehicles and of drivers who follow advice.

    Args:
        scenario: Scenario to change.
        share: New share of connected vehicles, or None to keep it.
        compliance: New share of drivers who follow advice, or None to keep it.

    Returns:
        The scenario, and the suffix for the results folder, empty if nothing
        changed.
    """
    changes, suffix = {}, ""
    if share is not None:
        changes["share"] = share
        suffix += f"_share{round(share * 100)}"
    if compliance is not None:
        changes["compliance"] = compliance
        suffix += f"_compliance{round(compliance * 100)}"
    if not changes:
        return scenario, ""
    connected = dataclasses.replace(scenario.connected, **changes)
    return dataclasses.replace(scenario, connected=connected), suffix


def main() -> None:
    """Run the policy for every seed, write the results and print a summary."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", type=Path, help="scenario JSON file")
    parser.add_argument(
        "--policy",
        default="fixed:tuned",
        help="agents to run, such as fixed:tuned or maxpressure:2",
    )
    parser.add_argument("--seeds", type=int, default=5, help="number of runs")
    parser.add_argument(
        "--output", type=Path, default=Path("results"), help="results folder"
    )
    parser.add_argument("--share", type=float, help="share of connected vehicles")
    parser.add_argument(
        "--compliance", type=float, help="share of drivers who follow route advice"
    )
    args = parser.parse_args()

    scenario, suffix = with_connected(
        load_scenario(args.scenario), args.share, args.compliance
    )
    parse_policy(args.policy)
    label = "agents_" + args.policy.replace(":", "_") + suffix
    folder = args.output / scenario.name / label

    async def run_all() -> None:
        runs = []
        for seed in range(1, args.seeds + 1):
            run_folder = folder / f"seed_{seed}"
            started = time.perf_counter()
            metrics = await run_with_agents(
                scenario,
                args.policy,
                seed,
                run_folder / "events.jsonl",
                prefix=f"s{seed}_",
            )
            elapsed_s = time.perf_counter() - started
            (run_folder / "metrics.json").write_text(
                json.dumps(metrics, indent=2), encoding="utf-8"
            )
            print(f"seed {seed}: {elapsed_s:.1f} s")
            runs.append(metrics)
        save_summary(folder, runs, f"{scenario.name} / {label}")

    run_checked(run_all)


if __name__ == "__main__":
    main()
