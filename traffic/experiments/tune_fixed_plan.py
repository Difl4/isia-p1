"""Find the best split of green time for a fixed plan with the same cycle.

Run with ``python -m traffic.experiments.tune_fixed_plan scenarios/rush_hour.json``.
The tuned plan is the strongest reference available: it stands for a traffic
engineer who knows the demand in advance. The sweep uses seeds that the
experiments do not, so the plan is not fitted to the runs it is later evaluated
on. It also leaves out the scenario's incidents: an engineer tunes a plan for a
normal day, not for an accident nobody can predict.
"""

import argparse
import dataclasses
import statistics
from pathlib import Path

from traffic.experiments.run_baseline import simulate
from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.metrics import compute_metrics
from traffic.sim.scenario import Scenario, load_scenario

TUNING_SEEDS = tuple(range(101, 111))


def sweep_green_split(
    scenario: Scenario,
    reference_plan: str,
    seeds: tuple[int, ...] = TUNING_SEEDS,
    step_s: int = 2,
) -> list[tuple[FixedPlan, float]]:
    """Evaluate every green split that keeps the cycle of a reference plan.

    Args:
        scenario: Scenario to evaluate the plans on.
        reference_plan: Key of the plan whose total green time is kept.
        seeds: Seeds to average over.
        step_s: Difference in green time between consecutive candidates.

    Returns:
        Each plan with its mean delay in seconds, best first.
    """
    scenario = dataclasses.replace(scenario, incidents=())
    reference = scenario.fixed_plans[reference_plan]
    total_green = reference.ns_green_s + reference.ew_green_s
    minimum = scenario.signals.min_green_s
    results = []
    for ns_green_s in range(minimum, total_green - minimum + 1, step_s):
        plan = FixedPlan(ns_green_s, total_green - ns_green_s)
        delays = []
        for seed in seeds:
            events: list[dict] = []
            simulate(scenario, plan, seed, events.append)
            delays.append(compute_metrics(events, scenario.warmup_s)["mean_delay_s"])
        results.append((plan, statistics.mean(delays)))
    return sorted(results, key=lambda result: result[1])


def main() -> None:
    """Print the plans, best first."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", type=Path, help="scenario JSON file")
    parser.add_argument(
        "--reference", default="equal", help="plan whose cycle is kept"
    )
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    for plan, delay in sweep_green_split(scenario, args.reference):
        print(f"NS {plan.ns_green_s:3} s  EW {plan.ew_green_s:3} s  delay {delay:6.1f} s")


if __name__ == "__main__":
    main()
