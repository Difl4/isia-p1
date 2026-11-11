"""Run a scenario with SPADE agents, in lockstep with the simulator.

Run with ``python -m traffic.run_agents scenarios/rush_hour.json --policy fixed:tuned``.
The results go to the same place and in the same format as those of
``run_baseline``, so the two can be compared directly.

Policies:

* ``maxpressure`` or ``maxpressure:<period>``: one max-pressure controller per
  intersection and one sensor per link entering an intersection. The sensors
  report every ``period`` seconds, 1 if omitted. A controller without fresh
  readings follows the scenario's ``tuned`` plan.
* ``system``, ``system:strict`` or ``system:noverify``: the whole system. On top
  of the above, the sensors report stalls, connected vehicles report what they
  see, the controllers verify incidents and contract the units. Phone calls still come,
  as late as in the conventional response, but go to the local controller as one
  more source instead of to a dispatcher. Emergency vehicles ask each
  controller ahead for a green corridor. ``strict`` confirms only with
  independent sources; ``noverify`` confirms an incident on its first report;
  ``nocorridor`` leaves the emergency vehicles without agents, so they cross as
  they would without the system.
* ``fixed:<plan>``: one agent per intersection follows a fixed plan of the
  scenario. Its results must match ``run_baseline`` exactly, which checks the
  lockstep execution.
"""

import argparse
import asyncio
import dataclasses
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from traffic.agents.controller import ControllerConfig, MaxPressureController
from traffic.agents.corridors import CorridorConfig
from traffic.agents.emergency import EmergencyLogic, EmergencyVehicleAgent
from traffic.agents.fixed_controller import FixedPlanController
from traffic.agents.hotline import Hotline
from traffic.agents.sensor import LinkSensor
from traffic.agents.unit import ResponseUnit
from traffic.agents.vehicle import ConnectedFleet
from traffic.agents.verification import VerificationConfig
from traffic.lockstep import SimAgent, Simulation
from traffic.demand import emergency_trips
from traffic.metrics import EventLog, compute_metrics, read_events
from traffic.network import RoadNetwork
from traffic.run_baseline import (
    conventional_dispatch,
    log_run_end,
    new_world,
    save_summary,
)
from traffic.runtime import run_checked
from traffic.scenario import Scenario, load_scenario
from traffic.views import EmergencyView, LinkSensing
from traffic.world import EventSink, World

XMPP_DOMAIN = "localhost"
PASSWORD = "traffic"
FALLBACK_PLAN = "tuned"



@dataclass
class Deployment:
    """The agents of one run.

    Attributes:
        agents: Agents that live for the whole run.
        fleet: Starts and stops the connected vehicles, if there are any.
        handles_incidents: Whether the agents detect and clear incidents. If
            not, the conventional response does.
    """

    agents: list[SimAgent] = field(default_factory=list)
    fleet: ConnectedFleet | None = None
    handles_incidents: bool = False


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
    return Deployment([
        FixedPlanController(
            agent_jid(prefix, f"ctrl_{node}"), PASSWORD, sim, node, plan
        )
        for node in sim.world.network.intersections
    ])


def _signal_agents(
    scenario: Scenario,
    sim: Simulation,
    prefix: str,
    config: ControllerConfig,
    with_incidents: bool,
) -> list[SimAgent]:
    """Create the sensors and the max-pressure controllers, and the units if asked.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        config: Configuration of every controller.
        with_incidents: Whether the sensors report stalls, the controllers
            verify incidents and contract the scenario's units.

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
    controllers: list[SimAgent] = []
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
        controllers.append(
            MaxPressureController(
                controller_jid(prefix, node),
                PASSWORD,
                sim,
                node,
                sensors={link_id: sensor_jid(prefix, network, link_id) for link_id in entering},
                neighbours=neighbours,
                fallback=fallback,
                config=config,
                units=units,
            )
        )
    responders: list[SimAgent] = [
        ResponseUnit(unit_jid(prefix, unit.name), PASSWORD, sim, unit)
        for unit in scenario.units
    ] if with_incidents else []
    return sensors + controllers + responders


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


def emergency_jid(prefix: str, name: str) -> str:
    """JID of an emergency vehicle."""
    return agent_jid(prefix, f"emerg_{name}")


def corridor_config(scenario: Scenario) -> CorridorConfig:
    """Corridor windows that fit the signal limits of a scenario.

    The lead covers the clearance, and the hold before it covers a whole
    minimum green after a clearance, with two seconds to spare in each, so a
    vehicle with a corridor always finds its phase green.

    Args:
        scenario: Scenario being run.
    """
    signals = scenario.signals
    return CorridorConfig(
        lead_s=signals.clearance_s + 2,
        hold_s=signals.min_green_s + signals.clearance_s + 2,
    )


def emergency_agents(scenario: Scenario, sim: Simulation, prefix: str) -> list[SimAgent]:
    """Create one agent per emergency vehicle of the scenario.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.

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
    return Deployment(_signal_agents(scenario, sim, prefix, config, with_incidents=False))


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
            ``noverify`` to confirm an incident on the first report; or
            ``nocorridor`` to leave the emergency vehicles without agents. The
            variants measure what each part of the system buys.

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
    }
    if variant not in variants:
        raise ValueError(f"Unknown variant of the system: {variant!r}")
    config = dataclasses.replace(
        ControllerConfig(),
        verification=variants[variant],
        corridor=corridor_config(scenario),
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
    agents = _signal_agents(scenario, sim, prefix, config, with_incidents=True)
    agents.append(hotline)
    if variant != "nocorridor":
        agents += emergency_agents(scenario, sim, prefix)
    return Deployment(agents, fleet=fleet, handles_incidents=True)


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
    try:
        for agent in deployment.agents:
            await agent.start()
        while world.time < scenario.duration_s:
            if deployment.fleet is not None:
                await deployment.fleet.update()
            if dispatch is not None:
                dispatch.act(world)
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
    return compute_metrics(read_events(events_path), scenario.warmup_s)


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
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    parse_policy(args.policy)
    label = "agents_" + args.policy.replace(":", "_")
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
