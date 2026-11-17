"""Run a scenario under each reference policy and write the results.

Run with ``python -m traffic.experiments.run_baseline scenarios/rush_hour.json``.
The references are the fixed plans of the scenario and max-pressure with perfect
information. They need no agents, so the runs are fast and exactly reproducible.
"""

import argparse
import json
from pathlib import Path
from typing import Protocol

from traffic.policies.fixed_plan import PushButtonCrossings
from traffic.policies.incidents import CentralDispatch
from traffic.policies.max_pressure import PerfectInformationMaxPressure
from traffic.sim.demand import emergency_trips, generate_pedestrians, generate_trips
from traffic.sim.failures import FALLBACK_PLAN, WithFailures
from traffic.sim.metrics import EventLog, compute_metrics, read_events, summarise
from traffic.sim.network import RoadNetwork
from traffic.sim.scenario import Scenario, load_scenario
from traffic.sim.world import EventSink, World

REPORTED_METRICS = (
    "mean_travel_s",
    "p95_travel_s",
    "mean_delay_s",
    "mean_delay_from_west_s",
    "mean_delay_from_north_s",
    "mean_delay_event_s",
    "mean_delay_background_s",
    "mean_delay_background_in_zone_s",
    "mean_delay_background_off_zone_s",
    "throughput_veh_h",
    "mean_total_queue",
    "longest_link_queue",
    "peak_backlog",
    "unfinished",
    "longest_stall_s",
    "messages_per_vehicle",
    "messages_lost",
    "mean_incident_s",
    "uncleared_incidents",
    "mean_detection_s",
    "undetected_incidents",
    "false_alarms",
    "mean_emergency_delay_s",
    "max_emergency_delay_s",
    "mean_emergency_red_crossings",
    "weighted_emergency_delay_s",
    "mean_emergency_delay_u3_s",
    "corridors_granted",
    "corridors_failed",
    "corridor_auctions",
    "rerouted_vehicles",
    "mean_detour_links",
    "pedestrians",
    "mean_pedestrian_wait_s",
    "p95_pedestrian_wait_s",
    "max_pedestrian_wait_s",
)


class Policy(Protocol):
    """Signal control that reads and changes the world directly, without agents."""

    def act(self, world: World) -> None:
        """Change the signals, if needed, before the world advances a second."""


def reference_policies(scenario: Scenario) -> dict[str, Policy]:
    """Return the policies every agent-based one is compared with.

    Args:
        scenario: Scenario whose fixed plans are included.

    Returns:
        Each policy, by the name of its results folder.
    """
    policies: dict[str, Policy] = {
        f"fixed_plan_{name}": plan for name, plan in scenario.fixed_plans.items()
    }
    policies["max_pressure_perfect"] = PerfectInformationMaxPressure()
    if scenario.pedestrians.enabled and "tuned" in scenario.fixed_plans:
        policies["fixed_plan_tuned_button"] = PushButtonCrossings(scenario.fixed_plans["tuned"])
    return policies


def new_world(scenario: Scenario, seed: int, sink: EventSink) -> World:
    """Create the world of one run, with its demand, incidents and emergencies.

    Args:
        scenario: Scenario to run.
        seed: Seed for the travel demand.
        sink: Receives the events of the run.

    Returns:
        The world, at second 0.
    """
    network = RoadNetwork(scenario.grid)
    return World(
        network,
        generate_trips(network, scenario.demand, seed),
        scenario.signals,
        sink=sink,
        snapshot_every_s=scenario.snapshot_every_s,
        incidents=scenario.incidents,
        emergencies=emergency_trips(network, scenario.emergency),
        red_crossing_s=scenario.emergency.red_crossing_s,
        pedestrians=generate_pedestrians(
            network, scenario.pedestrians, scenario.demand_end_s, seed
        ),
    )


def conventional_dispatch(scenario: Scenario, world: World) -> CentralDispatch:
    """Create the phone-and-dispatcher response for one run.

    Args:
        scenario: Scenario being run.
        world: The world of the run.

    Returns:
        The dispatcher, with every unit free at its depot.
    """
    return CentralDispatch(
        world.network, scenario.incidents, scenario.units, scenario.conventional_response
    )


def simulate(scenario: Scenario, policy: Policy, seed: int, sink: EventSink) -> World:
    """Run the whole scenario under a policy that needs no agents.

    Incidents are handled by the conventional response: phone reports and a
    central dispatcher (see ``traffic.policies.incidents``). An intersection whose
    controller is down follows the ``tuned`` plan meanwhile, as with agents
    (see ``traffic.sim.failures``).

    Args:
        scenario: Scenario to run.
        policy: Signal control to apply.
        seed: Seed for the travel demand.
        sink: Receives the events of the run.

    Returns:
        The world in its final state.
    """
    world = new_world(scenario, seed, sink)
    dispatch = conventional_dispatch(scenario, world)
    if scenario.controller_failures:
        policy = WithFailures(
            policy,
            scenario.controller_failures,
            scenario.fixed_plans[FALLBACK_PLAN],
            sink,
        )
    for _ in range(scenario.duration_s):
        dispatch.act(world)
        policy.act(world)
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


def run_policy(
    scenario: Scenario, policy: Policy, label: str, seed: int, events_path: Path
) -> dict:
    """Simulate one run, log its events and compute its metrics.

    Args:
        scenario: Scenario to run.
        policy: Signal control to apply.
        label: Name of the policy in the log.
        seed: Seed for the travel demand.
        events_path: JSON Lines file to write the events to.

    Returns:
        Metrics of the run.
    """
    with EventLog(events_path) as log:
        log(
            {
                "t": 0,
                "type": "run_started",
                "scenario": scenario.name,
                "policy": label,
                "seed": seed,
            }
        )
        simulate(scenario, policy, seed, log)
    return compute_metrics(
        read_events(events_path), scenario.warmup_s, scenario.event_zone
    )


def run_fixed_plan(
    scenario: Scenario, plan_name: str, seed: int, events_path: Path
) -> dict:
    """Simulate one run under a fixed plan of the scenario.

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
    return run_policy(scenario, plan, f"fixed_plan_{plan_name}", seed, events_path)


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
    for name in (name for name in REPORTED_METRICS if name in summary):
        print(
            f"  {name:25} {summary[name]['mean']:9.1f}"
            f" ± {summary[name]['stdev']:.1f}"
        )


def main() -> None:
    """Run every reference policy and seed, write the results and print a summary."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", type=Path, help="scenario JSON file")
    parser.add_argument("--seeds", type=int, default=5, help="number of runs")
    parser.add_argument(
        "--output", type=Path, default=Path("results"), help="results folder"
    )
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    for label, policy in reference_policies(scenario).items():
        folder = args.output / scenario.name / label
        runs = []
        for seed in range(1, args.seeds + 1):
            run_folder = folder / f"seed_{seed}"
            metrics = run_policy(
                scenario, policy, label, seed, run_folder / "events.jsonl"
            )
            (run_folder / "metrics.json").write_text(
                json.dumps(metrics, indent=2), encoding="utf-8"
            )
            runs.append(metrics)

        save_summary(folder, runs, f"{scenario.name} / {label}")


if __name__ == "__main__":
    main()
