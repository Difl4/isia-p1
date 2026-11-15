"""Find the switch margin and maximum red that suit max-pressure best.

Run with ``python -m traffic.experiments.tune_max_pressure scenarios/rush_hour.json``.
The sweep uses max-pressure with perfect information and the same seeds as the
tuning of the fixed plan, which the experiments do not use. The controller
agents then use the chosen values as they are, so the two policies differ only
in the information they get.
"""

import argparse
import itertools
import statistics
from pathlib import Path

from traffic.experiments.run_baseline import simulate
from traffic.experiments.tune_fixed_plan import TUNING_SEEDS
from traffic.policies.max_pressure import (
    MaxPressureConfig,
    PerfectInformationMaxPressure,
)
from traffic.sim.metrics import compute_metrics
from traffic.sim.scenario import Scenario, load_scenario

SWITCH_MARGINS = (0.0, 1.0, 2.0, 3.0, 4.0, 6.0)
MAX_REDS_S = (30, 45, 60, 90, 120)


def sweep_max_pressure(
    scenario: Scenario,
    seeds: tuple[int, ...] = TUNING_SEEDS,
    margins: tuple[float, ...] = SWITCH_MARGINS,
    max_reds_s: tuple[int, ...] = MAX_REDS_S,
) -> list[tuple[MaxPressureConfig, float, int]]:
    """Evaluate every combination of switch margin and maximum red.

    Args:
        scenario: Scenario to evaluate on.
        seeds: Seeds to average over.
        margins: Switch margins to try.
        max_reds_s: Maximum reds to try.

    Returns:
        Each configuration with its mean delay in seconds and the number of
        measured vehicles left unfinished over all seeds, best first. A
        configuration that leaves vehicles behind always ranks after one that
        does not, because its mean delay leaves out the slowest vehicles.
    """
    results = []
    for margin, max_red_s in itertools.product(margins, max_reds_s):
        config = MaxPressureConfig(switch_margin=margin, max_red_s=max_red_s)
        delays = []
        unfinished = 0
        for seed in seeds:
            events: list[dict] = []
            simulate(scenario, PerfectInformationMaxPressure(config), seed, events.append)
            metrics = compute_metrics(events, scenario.warmup_s)
            delays.append(metrics["mean_delay_s"])
            unfinished += metrics["unfinished"]
        results.append((config, statistics.mean(delays), unfinished))
    return sorted(results, key=lambda result: (result[2] > 0, result[1]))


def main() -> None:
    """Print the configurations, best first."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", type=Path, help="scenario JSON file")
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    for config, delay, unfinished in sweep_max_pressure(scenario):
        print(
            f"margin {config.switch_margin:3.0f} veh  max red {config.max_red_s:4} s"
            f"  delay {delay:6.1f} s  unfinished {unfinished}"
        )


if __name__ == "__main__":
    main()
