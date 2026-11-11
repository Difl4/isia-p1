"""Test scenarios, read from JSON files in ``scenarios/``."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from traffic.baseline import FixedPlan
from traffic.demand import (
    DemandWindow,
    EmergencyConfig,
    EmergencyVehicle,
    Flow,
    emergency_trips,
)
from traffic.incidents import ConventionalResponse, UnitConfig
from traffic.netsim import NetworkConfig
from traffic.network import GridConfig, RoadNetwork
from traffic.views import ConnectedVehicles, FaultySensor, SensorConfig
from traffic.world import Incident, SignalConfig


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
        sensors: How the roadside sensors measure and when they suspect.
        connected: Which vehicles carry the connected-vehicle app.
        incidents: Incidents that happen during the run.
        units: Response units that can clear incidents.
        conventional_response: How incidents are handled by the references,
            which have no agents to detect them.
        emergency: Emergency vehicles and how they treat a red light.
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
    connected: ConnectedVehicles = field(default_factory=ConnectedVehicles)
    incidents: tuple[Incident, ...] = ()
    units: tuple[UnitConfig, ...] = ()
    conventional_response: ConventionalResponse = field(
        default_factory=ConventionalResponse
    )
    emergency: EmergencyConfig = field(default_factory=EmergencyConfig)

    def __post_init__(self) -> None:
        """Reject inconsistent times and plans the signals could not follow."""
        if not 0 <= self.warmup_s < self.duration_s:
            raise ValueError("The warm-up must end before the run does")
        if any(window.end_s > self.duration_s for window in self.demand):
            raise ValueError("Demand windows must fit within the run")
        if any(incident.start_s >= self.duration_s for incident in self.incidents):
            raise ValueError("Incidents must start within the run")
        if self.incidents and not self.units:
            raise ValueError("A scenario with incidents needs response units")
        if len({unit.name for unit in self.units}) < len(self.units):
            raise ValueError("Unit names must be unique")
        if any(
            not 0 <= vehicle.depart_s < self.duration_s
            for vehicle in self.emergency.vehicles
        ):
            raise ValueError("Emergency vehicles must depart within the run")
        emergency_trips(RoadNetwork(self.grid), self.emergency)
        for name, plan in self.fixed_plans.items():
            if min(plan.ns_green_s, plan.ew_green_s) < self.signals.min_green_s:
                raise ValueError(f"Fixed plan {name!r} breaks the minimum green")


def _sensor_config(data: dict) -> SensorConfig:
    faulty = tuple(FaultySensor(**item) for item in data.get("faulty", []))
    return SensorConfig(**{**data, "faulty": faulty})


def _emergency_config(data: dict) -> EmergencyConfig:
    vehicles = tuple(EmergencyVehicle(**item) for item in data.get("vehicles", []))
    return EmergencyConfig(**{**data, "vehicles": vehicles})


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
            sensors=_sensor_config(data.get("sensors", {})),
            connected=ConnectedVehicles(**data.get("connected_vehicles", {})),
            incidents=tuple(Incident(**item) for item in data.get("incidents", [])),
            units=tuple(UnitConfig(**item) for item in data.get("units", [])),
            conventional_response=ConventionalResponse(
                **data.get("conventional_response", {})
            ),
            emergency=_emergency_config(data.get("emergency_vehicles", {})),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid scenario {path}: {exc}") from exc
