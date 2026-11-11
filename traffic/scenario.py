"""Test scenarios, read from JSON files in ``scenarios/``."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from traffic.baseline import FixedPlan
from traffic.demand import DemandWindow, Flow
from traffic.netsim import NetworkConfig
from traffic.network import GridConfig
from traffic.views import SensorConfig
from traffic.world import SignalConfig


@dataclass(frozen=True)
class Scenario:
    """Everything that defines an experiment apart from the control policy.

    Attributes:
        name: Short name, also used for the results folder.
        description: What the scenario tests.
        duration_s: Simulated seconds in a run.
        warmup_s: Initial seconds excluded from the metrics.
        snapshot_every_s: Seconds between snapshots of queue lengths.
        grid: Size of the network and link parameters.
        signals: Safety limits of the signals.
        fixed_plans: Reference signal plans, by name.
        demand: Travel demand over time.
        network: Latency, jitter and loss of the messages between agents.
        sensors: How exactly the roadside sensors measure.
    """

    name: str
    description: str
    duration_s: int
    warmup_s: int
    snapshot_every_s: int
    grid: GridConfig
    signals: SignalConfig
    fixed_plans: dict[str, FixedPlan]
    demand: tuple[DemandWindow, ...]
    network: NetworkConfig = field(default_factory=NetworkConfig)
    sensors: SensorConfig = field(default_factory=SensorConfig)

    def __post_init__(self) -> None:
        """Reject inconsistent times and plans the signals could not follow."""
        if not 0 <= self.warmup_s < self.duration_s:
            raise ValueError("The warm-up must end before the run does")
        if any(window.end_s > self.duration_s for window in self.demand):
            raise ValueError("Demand windows must fit within the run")
        for name, plan in self.fixed_plans.items():
            if min(plan.ns_green_s, plan.ew_green_s) < self.signals.min_green_s:
                raise ValueError(f"Fixed plan {name!r} breaks the minimum green")


def load_scenario(path: Path) -> Scenario:
    """Read and validate a scenario file.

    Args:
        path: JSON file describing the scenario.

    Returns:
        The scenario.

    Raises:
        ValueError: If a field is missing, unknown or inconsistent.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        return Scenario(
            name=data["name"],
            description=data["description"],
            duration_s=data["duration_s"],
            warmup_s=data["warmup_s"],
            snapshot_every_s=data["snapshot_every_s"],
            grid=GridConfig(**data["grid"]),
            signals=SignalConfig(**data["signals"]),
            fixed_plans={
                name: FixedPlan(**plan) for name, plan in data["fixed_plans"].items()
            },
            demand=tuple(
                DemandWindow(
                    start_s=window["start_s"],
                    end_s=window["end_s"],
                    flows=tuple(Flow(**flow) for flow in window["flows"]),
                )
                for window in data["demand"]
            ),
            network=NetworkConfig(**data.get("network", {})),
            sensors=SensorConfig(**data.get("sensors", {})),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid scenario {path}: {exc}") from exc
