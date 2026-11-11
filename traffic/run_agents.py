"""Run a scenario with SPADE agents, in lockstep with the simulator.

Run with ``python -m traffic.run_agents scenarios/rush_hour.json --policy fixed:tuned``.
The results go to the same place and in the same format as those of
``run_baseline``, so the two can be compared directly.

For now the only policy is ``fixed:<plan>``: one agent per intersection follows
a fixed plan of the scenario. Its results must match ``run_baseline`` exactly,
which checks the lockstep execution.
"""

import argparse
import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path

from traffic.agents.fixed_controller import FixedPlanController
from traffic.demand import generate_trips
from traffic.lockstep import SimAgent, Simulation
from traffic.metrics import EventLog, compute_metrics, read_events
from traffic.network import RoadNetwork
from traffic.run_baseline import log_run_end, save_summary
from traffic.runtime import run_checked
from traffic.scenario import Scenario, load_scenario
from traffic.world import EventSink, World

XMPP_DOMAIN = "localhost"
PASSWORD = "traffic"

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


POLICIES: dict[str, AgentFactory] = {"fixed": fixed_plan_agents}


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
        "--policy", default="fixed:tuned", help="agents to run, such as fixed:tuned"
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
