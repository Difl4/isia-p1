"""Run a scenario under each of its fixed plans and write the results.

Run with ``python -m traffic.run_baseline scenarios/rush_hour.json``. These
policies need no agents, so the runs are fast and exactly reproducible.
"""

import argparse
import json
from pathlib import Path

from traffic.baseline import FixedPlan
from traffic.demand import generate_trips
from traffic.metrics import EventLog, compute_metrics, read_events, summarise
from traffic.network import RoadNetwork
from traffic.scenario import Scenario, load_scenario
from traffic.world import EventSink, World

REPORTED_METRICS = (
    "mean_travel_s",
    "p95_travel_s",
    "mean_delay_s",
    "mean_delay_from_west_s",
    "mean_delay_from_north_s",
    "throughput_veh_h",
    "mean_total_queue",
    "longest_link_queue",
    "peak_backlog",
    "unfinished",
    "longest_stall_s",
)


def simulate(scenario: Scenario, plan: FixedPlan, seed: int, sink: EventSink) -> World:
    """Run the whole scenario under a fixed plan.

    Args:
        scenario: Scenario to run.
        plan: Signal plan to apply.
        seed: Seed for the travel demand.
        sink: Receives the events of the run.

    Returns:
        The world in its final state.
    """
    network = RoadNetwork(scenario.grid)
    world = World(
        network,
        generate_trips(network, scenario.demand, seed),
        scenario.signals,
        sink=sink,
        snapshot_every_s=scenario.snapshot_every_s,
    )
    for _ in range(scenario.duration_s):
        plan.act(world)
        world.step()
    log_run_end(world, sink)
    return world


def log_run_end(world: World, sink: EventSink) -> None:
    """Log the event that closes a run, which the metrics require.

    Args:
        world: The world in its final state.
        sink: Receives the event.
    """
    sink(
        {
            "t": world.time,
            "type": "run_ended",
            "spawned": world.spawned,
            "finished": world.finished,
            "active": world.active,
        }
    )


def run_fixed_plan(
    scenario: Scenario, plan_name: str, seed: int, events_path: Path
) -> dict:
    """Simulate one run, log its events and compute its metrics.

    Args:
        scenario: Scenario to run.
        plan_name: Key of the plan in ``scenario.fixed_plans``.
        seed: Seed for the travel demand.
        events_path: JSON Lines file to write the events to.

    Returns:
        Metrics of the run.

    Raises:
        KeyError: If the scenario has no plan with that name.
    """
    plan = scenario.fixed_plans[plan_name]
    with EventLog(events_path) as log:
        log(
            {
                "t": 0,
                "type": "run_started",
                "scenario": scenario.name,
                "policy": f"fixed_plan_{plan_name}",
                "seed": seed,
            }
        )
        simulate(scenario, plan, seed, log)
    return compute_metrics(read_events(events_path), scenario.warmup_s)


def save_summary(folder: Path, runs: list[dict], title: str) -> None:
    """Write the summary of several runs and print the main metrics.

    Args:
        folder: Folder of the configuration, where ``summary.json`` goes.
        runs: Metrics of each run.
        title: Heading of the printed summary.
    """
    summary = summarise(runs)
    (folder / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(f"{title} / {len(runs)} runs")
    for name in REPORTED_METRICS:
        print(
            f"  {name:25} {summary[name]['mean']:9.1f}"
            f" ± {summary[name]['stdev']:.1f}"
        )


def main() -> None:
    """Run every plan and seed, write the results and print a summary."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", type=Path, help="scenario JSON file")
    parser.add_argument("--seeds", type=int, default=5, help="number of runs")
    parser.add_argument(
        "--output", type=Path, default=Path("results"), help="results folder"
    )
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    for plan_name in scenario.fixed_plans:
        folder = args.output / scenario.name / f"fixed_plan_{plan_name}"
        runs = []
        for seed in range(1, args.seeds + 1):
            run_folder = folder / f"seed_{seed}"
            metrics = run_fixed_plan(
                scenario, plan_name, seed, run_folder / "events.jsonl"
            )
            (run_folder / "metrics.json").write_text(
                json.dumps(metrics, indent=2), encoding="utf-8"
            )
            runs.append(metrics)

        save_summary(folder, runs, f"{scenario.name} / fixed_plan_{plan_name}")


if __name__ == "__main__":
    main()
