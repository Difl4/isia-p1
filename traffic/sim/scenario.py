"""Test scenarios, read from JSON files in ``scenarios/``."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from traffic.mas.netsim import NetworkConfig
from traffic.mas.views import ConnectedVehicles, FaultySensor, SensorConfig
from traffic.policies.fixed_plan import FixedPlan
from traffic.policies.incidents import ConventionalResponse, UnitConfig
from traffic.sim.demand import (
    DemandWindow,
    EmergencyConfig,
    EmergencyVehicle,
    Flow,
    PedestrianConfig,
    emergency_trips,
    flow_destinations,
)
from traffic.sim.failures import FALLBACK_PLAN, ControllerFailure
from traffic.sim.network import GridConfig, MapConfig, RoadNetwork
from traffic.sim.world import Incident, SignalConfig


@dataclass(frozen=True)
class Scenario:
    """Everything that defines an experiment apart from the control policy.

    Attributes:
        name: Short name, also used for the results folder.
        description: What the scenario tests.
        duration_s: Simulated seconds in a run.
        warmup_s: Initial seconds excluded from the metrics.
        snapshot_every_s: Seconds between snapshots of queue lengths.
        grid: The road network: a grid, with its size and link parameters, or a
            map of real streets (``road_map`` in the file, which names a map file
            next to the scenario).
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
        controller_failures: Controllers that go down during the run.
        event_zone: Intersections around an event, whose traffic the metrics
            report apart.
        pedestrians: Pedestrians at the signalised crossings of a map. With
            them on, each crossing is a node of ``grid``.
    """

    name: str
    description: str
    duration_s: int
    warmup_s: int
    snapshot_every_s: int
    grid: GridConfig | MapConfig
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
    controller_failures: tuple[ControllerFailure, ...] = ()
    event_zone: frozenset[str] = frozenset()
    pedestrians: PedestrianConfig = field(default_factory=PedestrianConfig)

    @property
    def demand_end_s(self) -> int:
        """Second at which the last demand window ends."""
        return max((window.end_s for window in self.demand), default=0)

    def __post_init__(self) -> None:
        """Reject inconsistent times, places and plans the signals could not follow."""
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
        network = RoadNetwork(self.grid)
        emergency_trips(network, self.emergency)
        for window in self.demand:
            for flow in window.flows:
                flow_destinations(network, flow)
        if self.pedestrians.enabled and not network.crossings:
            raise ValueError("Pedestrians need a map with signalised crossings")
        if not self.event_zone <= set(network.intersections):
            raise ValueError("The event zone must be made of intersections")
        self._check_failures(network)
        for name, plan in self.fixed_plans.items():
            if min(plan.ns_green_s, plan.ew_green_s) < self.signals.min_green_s:
                raise ValueError(f"Fixed plan {name!r} breaks the minimum green")

    def _check_failures(self, network: RoadNetwork) -> None:
        failures = sorted(self.controller_failures, key=lambda f: (f.node, f.start_s))
        if failures and FALLBACK_PLAN not in self.fixed_plans:
            raise ValueError(f"Controller failures need a {FALLBACK_PLAN!r} plan")
        for failure in failures:
            if failure.node not in network.intersections:
                raise ValueError(f"{failure.node!r} is not an intersection")
            if failure.start_s >= self.duration_s:
                raise ValueError("Controller failures must start within the run")
        for first, second in zip(failures, failures[1:]):
            if first.node == second.node and (
                first.end_s is None or second.start_s < first.end_s
            ):
                raise ValueError(f"Failures of {first.node} overlap")


def _sensor_config(data: dict) -> SensorConfig:
    faulty = tuple(FaultySensor(**item) for item in data.get("faulty", []))
    return SensorConfig(**{**data, "faulty": faulty})


def _emergency_config(data: dict) -> EmergencyConfig:
    vehicles = tuple(EmergencyVehicle(**item) for item in data.get("vehicles", []))
    return EmergencyConfig(**{**data, "vehicles": vehicles})


def _road_network(path: Path, data: dict) -> GridConfig | MapConfig:
    if ("grid" in data) == ("road_map" in data):
        raise KeyError("a scenario needs either 'grid' or 'road_map'")
    if "road_map" in data:
        road_map = MapConfig.from_file(Path(path).parent / data["road_map"])
        if PedestrianConfig(**data.get("pedestrians", {})).enabled:
            road_map = road_map.with_crossings()
        return road_map
    return GridConfig(**data["grid"])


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
            grid=_road_network(path, data),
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
            controller_failures=tuple(
                ControllerFailure(**item) for item in data.get("controller_failures", [])
            ),
            event_zone=frozenset(data.get("event_zone", [])),
            pedestrians=PedestrianConfig(**data.get("pedestrians", {})),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid scenario {path}: {exc}") from exc
