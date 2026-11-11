"""Run a scenario with SPADE agents, in lockstep with the simulator.

Run with ``python -m traffic.run_agents scenarios/rush_hour.json --policy fixed:tuned``.
The results go to the same place and in the same format as those of
``run_baseline``, so the two can be compared directly.

Policies:

* ``maxpressure`` or ``maxpressure:<period>``: one max-pressure controller per
  intersection and one sensor per link entering an intersection. The sensors
  report every ``period`` seconds, 1 if omitted. A controller without fresh
  readings follows the scenario's ``tuned`` plan.
* ``fixed:<plan>``: one agent per intersection follows a fixed plan of the
  scenario. Its results must match ``run_baseline`` exactly, which checks the
  lockstep execution.
"""

import argparse
import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path

from traffic.agents.controller import ControllerConfig, MaxPressureController
from traffic.agents.fixed_controller import FixedPlanController
from traffic.agents.sensor import LinkSensor
from traffic.demand import generate_trips
from traffic.lockstep import SimAgent, Simulation
from traffic.metrics import EventLog, compute_metrics, read_events
from traffic.network import RoadNetwork
from traffic.run_baseline import log_run_end, save_summary
from traffic.runtime import run_checked
from traffic.scenario import Scenario, load_scenario
from traffic.views import LinkSensing
from traffic.world import EventSink, World

XMPP_DOMAIN = "localhost"
PASSWORD = "traffic"
FALLBACK_PLAN = "tuned"

AgentFactory = Callable[[Scenario, Simulation, str, str], list[SimAgent]]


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
    return [
        FixedPlanController(
            agent_jid(prefix, f"ctrl_{node}"), PASSWORD, sim, node, plan
        )
        for node in sim.world.network.intersections
    ]


def max_pressure_agents(
    scenario: Scenario, sim: Simulation, prefix: str, period: str
) -> list[SimAgent]:
    """Create the sensors and the max-pressure controllers.

    Args:
        scenario: Scenario being run.
        sim: The simulation the agents live in.
        prefix: Prefix of the JIDs of this run.
        period: Seconds between readings, as text; 1 if empty.

    Returns:
        The agents, not yet started: the sensors first, then the controllers.

    Raises:
        KeyError: If the scenario has no ``tuned`` plan to fall back on.
        ValueError: If the period is not a positive whole number.
    """
    config = ControllerConfig(reading_period_s=int(period) if period else 1)
    fallback = scenario.fixed_plans[FALLBACK_PLAN]
    network = sim.world.network

    def sensor_jid(link_id: str) -> str:
        link = network.links[link_id]
        return agent_jid(prefix, f"sens_{link.source}_{link.target}")

    def controller_jid(node: str) -> str:
        return agent_jid(prefix, f"ctrl_{node}")

    sensors: list[SimAgent] = []
    controllers: list[SimAgent] = []
    for node in network.intersections:
        entering = [link.id for link in network.in_links[node]]
        for link_id in entering:
            sensing = LinkSensing(
                sim.world, link_id, scenario.sensors, sim.rng_for(sensor_jid(link_id))
            )
            sensors.append(LinkSensor(sensor_jid(link_id), PASSWORD, sim, sensing))
        neighbours = {
            link.target: controller_jid(link.target)
            for link in network.out_links[node]
            if not network.is_terminal(link.target)
        }
        controllers.append(
            MaxPressureController(
                controller_jid(node),
                PASSWORD,
                sim,
                node,
                sensors={link_id: sensor_jid(link_id) for link_id in entering},
                neighbours=neighbours,
                fallback=fallback,
                config=config,
            )
        )
    return sensors + controllers


POLICIES: dict[str, AgentFactory] = {
    "fixed": fixed_plan_agents,
    "maxpressure": max_pressure_agents,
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
    network = RoadNetwork(scenario.grid)
    world = World(
        network,
        generate_trips(network, scenario.demand, seed),
        scenario.signals,
        sink=sink,
        snapshot_every_s=scenario.snapshot_every_s,
    )
    sim = Simulation(world, seed, scenario.network, sink)
    agents = factory(scenario, sim, prefix, argument)
    try:
        for agent in agents:
            await agent.start()
        await sim.run(scenario.duration_s)
    finally:
        for agent in agents:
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
