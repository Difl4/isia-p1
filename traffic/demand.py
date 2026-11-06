"""Travel demand: turns time windows of flows into a reproducible list of trips.

Trips depend only on the seed, never on how signals are controlled. Two control
policies run with the same seed therefore face exactly the same vehicles, which
makes their results directly comparable.
"""

import math
import random
from dataclasses import dataclass

from traffic.network import SIDES, RoadNetwork, Side


@dataclass(frozen=True)
class Flow:
    """Vehicles travelling from one side of the grid to another.

    Attributes:
        origin: Side where vehicles enter.
        destination: Side where vehicles leave.
        veh_per_hour: Mean arrival rate at each terminal on the origin side.
    """

    origin: Side
    destination: Side
    veh_per_hour: float

    def __post_init__(self) -> None:
        """Reject unknown sides and non-positive rates."""
        for side in (self.origin, self.destination):
            if side not in SIDES:
                raise ValueError(f"Unknown side: {side!r}")
        if self.veh_per_hour <= 0:
            raise ValueError("A flow needs a positive rate")


@dataclass(frozen=True)
class DemandWindow:
    """Flows that apply during an interval of simulated time.

    Attributes:
        start_s: Start of the interval, inclusive.
        end_s: End of the interval, exclusive.
        flows: Flows active during the interval.
    """

    start_s: int
    end_s: int
    flows: tuple[Flow, ...]

    def __post_init__(self) -> None:
        """Reject empty or reversed intervals."""
        if not 0 <= self.start_s < self.end_s:
            raise ValueError(f"Invalid window: {self.start_s}..{self.end_s}")


@dataclass(frozen=True)
class Trip:
    """A vehicle to be released into the network.

    Attributes:
        vehicle_id: Unique identifier, in order of departure.
        depart_s: Second at which the vehicle wants to enter the network.
        route: Identifiers of the links it will traverse.
    """

    vehicle_id: int
    depart_s: int
    route: tuple[str, ...]


def generate_trips(
    network: RoadNetwork, windows: tuple[DemandWindow, ...], seed: int
) -> list[Trip]:
    """Draw the trips for a run, with Poisson arrivals at each origin terminal.

    Args:
        network: Network the trips run on.
        windows: Demand over time.
        seed: Seed for the random generator.

    Returns:
        Trips sorted by departure time.
    """
    rng = random.Random(seed)
    pending: list[tuple[int, tuple[str, ...]]] = []
    for window in windows:
        for flow in window.flows:
            rate_per_s = flow.veh_per_hour / 3600
            for origin in network.terminals(flow.origin):
                destinations = [
                    terminal
                    for terminal in network.terminals(flow.destination)
                    if terminal != origin
                ]
                time = window.start_s + rng.expovariate(rate_per_s)
                while time < window.end_s:
                    destination = rng.choice(destinations)
                    route = network.route(origin, destination, rng)
                    pending.append((math.ceil(time), route))
                    time += rng.expovariate(rate_per_s)
    pending.sort(key=lambda trip: trip[0])
    return [
        Trip(vehicle_id=index, depart_s=depart_s, route=route)
        for index, (depart_s, route) in enumerate(pending)
    ]
