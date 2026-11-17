"""Travel demand: turns time windows of flows into a reproducible list of trips.

Trips depend only on the seed, never on how signals are controlled. Two control
policies run with the same seed therefore face exactly the same vehicles, which
makes their results directly comparable.
"""

import math
import random
from dataclasses import dataclass

from traffic.sim.network import TERMINAL_PREFIX, RoadNetwork


@dataclass(frozen=True)
class Flow:
    """Vehicles travelling from one gate of the network to another, or to one place.

    A gate is a group of terminals: a side of the grid (``north``, ``east``…)
    or a named entry of a map, such as ``boavista_west``.

    Attributes:
        origin: Gate where vehicles enter.
        destination: Gate where vehicles leave, or one terminal, such as
            ``T_east_2``, for traffic bound for a single place like a stadium.
            Origin terminals that are the destination itself send nobody.
        veh_per_hour: Mean arrival rate at each terminal of the origin gate.
        group: Name that the metrics use to report these vehicles apart, such
            as ``event`` or ``background``; None to report them only overall.
    """

    origin: str
    destination: str
    veh_per_hour: float
    group: str | None = None

    def __post_init__(self) -> None:
        """Reject malformed gates and non-positive rates.

        Whether the gates exist depends on the network, which the scenario
        checks.
        """
        if not self.origin.isidentifier() or self.origin.startswith(TERMINAL_PREFIX):
            raise ValueError(f"The origin must be a gate: {self.origin!r}")
        if not self.destination.isidentifier():
            raise ValueError(f"Unknown gate or terminal: {self.destination!r}")
        if self.veh_per_hour <= 0:
            raise ValueError("A flow needs a positive rate")
        if self.group is not None and not self.group.isidentifier():
            raise ValueError(f"A group name must be a plain word: {self.group!r}")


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
        group: Group of the flow that produced it, if the flow has one.
    """

    vehicle_id: int
    depart_s: int
    route: tuple[str, ...]
    group: str | None = None


#: Highest triage level of an emergency call, such as a cardiac arrest. The
#: lowest, 1, is a call with no immediate risk to life.
MAX_URGENCY = 3


def check_urgency(urgency: int) -> None:
    """Reject a triage level outside 1..``MAX_URGENCY``.

    Args:
        urgency: The triage level.

    Raises:
        ValueError: If the level is out of range.
    """
    if not 1 <= urgency <= MAX_URGENCY:
        raise ValueError(f"Urgency must be between 1 and {MAX_URGENCY}, got {urgency}")


@dataclass(frozen=True)
class EmergencyTrip:
    """A trip of an emergency vehicle, such as an ambulance on call.

    Attributes:
        name: Unique name, which the controllers recognise as it crosses.
        depart_s: Second at which it enters the network.
        route: Identifiers of the links it will traverse.
        urgency: Triage level of the call, from 1 (least urgent) to
            ``MAX_URGENCY``. Only the vehicle's agent uses it, to bid.
    """

    name: str
    depart_s: int
    route: tuple[str, ...]
    urgency: int = 1

    def __post_init__(self) -> None:
        """Reject a trip with no route or a negative departure."""
        if not self.route or self.depart_s < 0:
            raise ValueError("An emergency trip needs a route and a departure time")
        check_urgency(self.urgency)


@dataclass(frozen=True)
class EmergencyVehicle:
    """An emergency call of a scenario: who drives, from where, to where and when.

    Attributes:
        name: Unique name of the vehicle.
        origin: Terminal where it enters.
        destination: Terminal where it leaves.
        depart_s: Second at which it enters.
        urgency: Triage level of the call, from 1 to ``MAX_URGENCY``. It is
            given by whoever triaged the call, not chosen by the crew.
    """

    name: str
    origin: str
    destination: str
    depart_s: int
    urgency: int = 1

    def __post_init__(self) -> None:
        """Reject a triage level out of range."""
        check_urgency(self.urgency)


@dataclass(frozen=True)
class EmergencyConfig:
    """The emergency vehicles of a scenario, and how they treat a red light.

    Attributes:
        red_crossing_s: Seconds an emergency vehicle waits at a red light before
            crossing against it, with care. It stands for slowing down, making
            sure cross traffic has stopped, and going. Without a corridor every
            red costs up to this much.
        priority_credits: Credits each vehicle gets for a trip, to pay for
            the delay it imposes on others when a priority auction lets it
            cross first. One credit is one second of delay of a call of
            urgency 1. They make a high bid cost something, so that no crew
            gains by claiming more urgency than the call has.
        vehicles: The emergency calls of the run.
    """

    red_crossing_s: int = 15
    priority_credits: int = 60
    vehicles: tuple[EmergencyVehicle, ...] = ()

    def __post_init__(self) -> None:
        """Reject a negative wait and repeated names."""
        if self.red_crossing_s < 0:
            raise ValueError("The wait before crossing a red light cannot be negative")
        if self.priority_credits < 0:
            raise ValueError("Priority credits cannot be negative")
        if len({vehicle.name for vehicle in self.vehicles}) < len(self.vehicles):
            raise ValueError("Emergency vehicles need unique names")


def emergency_trips(
    network: RoadNetwork, config: EmergencyConfig
) -> tuple[EmergencyTrip, ...]:
    """Route the emergency vehicles along a shortest path.

    The route of each vehicle depends only on its name, never on the seed or on
    the policy, so every run of a scenario sends it the same way.

    Args:
        network: Network the trips run on.
        config: The emergency calls.

    Returns:
        One trip per vehicle, sorted by departure time.

    Raises:
        ValueError: If an origin or a destination is not a terminal.
    """
    trips = []
    for vehicle in config.vehicles:
        for node in (vehicle.origin, vehicle.destination):
            if not network.is_terminal(node) or node not in network.out_links:
                raise ValueError(f"{vehicle.name}: {node!r} is not a terminal")
        if not network.can_reach(vehicle.origin, vehicle.destination):
            raise ValueError(
                f"{vehicle.name}: no route from {vehicle.origin} to {vehicle.destination}"
            )
        route = network.route(
            vehicle.origin, vehicle.destination, random.Random(vehicle.name)
        )
        trips.append(
            EmergencyTrip(vehicle.name, vehicle.depart_s, route, vehicle.urgency)
        )
    return tuple(sorted(trips, key=lambda trip: trip.depart_s))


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

    Raises:
        ValueError: If a flow goes to a terminal the network does not have.
    """
    rng = random.Random(seed)
    pending: list[tuple[int, tuple[str, ...], str | None]] = []
    for window in windows:
        for flow in window.flows:
            rate_per_s = flow.veh_per_hour / 3600
            for origin in network.terminals(flow.origin):
                # On a map, a one-way street can end in a terminal that is only
                # an exit, or leave no route to some destinations. On the grid
                # every terminal is both and reaches every other.
                if not network.out_links.get(origin):
                    continue
                destinations = [
                    terminal
                    for terminal in flow_destinations(network, flow)
                    if terminal != origin and network.can_reach(origin, terminal)
                ]
                if not destinations:
                    continue
                time = window.start_s + rng.expovariate(rate_per_s)
                while time < window.end_s:
                    destination = rng.choice(destinations)
                    route = network.route(origin, destination, rng)
                    pending.append((math.ceil(time), route, flow.group))
                    time += rng.expovariate(rate_per_s)
    pending.sort(key=lambda trip: trip[0])
    return [
        Trip(vehicle_id=index, depart_s=depart_s, route=route, group=group)
        for index, (depart_s, route, group) in enumerate(pending)
    ]


def flow_destinations(network: RoadNetwork, flow: Flow) -> tuple[str, ...]:
    """Return the terminals a flow can end at.

    Args:
        network: Network the flow runs on.
        flow: The flow.

    Returns:
        Every terminal of the destination gate, or the one terminal named.

    Raises:
        ValueError: If the flow names a gate or a terminal the network does not
            have.
    """
    if flow.origin not in network.gates:
        raise ValueError(f"{flow.origin!r} is not a gate of the network")
    if flow.destination in network.gates:
        return network.terminals(flow.destination)
    if flow.destination not in network.out_links or not network.is_terminal(
        flow.destination
    ):
        raise ValueError(f"{flow.destination!r} is not a terminal of the network")
    return (flow.destination,)


@dataclass(frozen=True)
class PedestrianConfig:
    """Pedestrians who press the button at each signalised crossing of a map.

    Attributes:
        per_hour: Mean arrivals per hour at each crossing. Zero turns the
            pedestrians off, and the crossings are then not nodes at all, so
            the network is the same as in a scenario without them.
        end_s: Second after which nobody else arrives; the end of the last
            demand window if omitted.
    """

    per_hour: float = 0.0
    end_s: int | None = None

    def __post_init__(self) -> None:
        """Reject a negative rate and a negative end."""
        if self.per_hour < 0:
            raise ValueError("The pedestrian rate cannot be negative")
        if self.end_s is not None and self.end_s < 0:
            raise ValueError("The end of the pedestrian arrivals cannot be negative")

    @property
    def enabled(self) -> bool:
        """Whether any pedestrian arrives."""
        return self.per_hour > 0


def generate_pedestrians(
    network: RoadNetwork, config: PedestrianConfig, end_s: int, seed: int
) -> tuple[tuple[int, str], ...]:
    """Draw the pedestrians of a run, with Poisson arrivals at each crossing.

    They come from a generator of their own, so turning them on or off leaves
    the vehicles of the run exactly as they were.

    Args:
        network: Network whose crossings they use.
        config: How many arrive.
        end_s: Second after which nobody arrives, unless the config says.
        seed: Seed of the run.

    Returns:
        ``(second, crossing)`` pairs, sorted by time.
    """
    if not config.enabled:
        return ()
    rng = random.Random(f"pedestrians:{seed}")
    rate_per_s = config.per_hour / 3600
    stop = end_s if config.end_s is None else config.end_s
    arrivals = []
    for node in sorted(network.crossings):
        time = rng.expovariate(rate_per_s)
        while time < stop:
            arrivals.append((math.ceil(time), node))
            time += rng.expovariate(rate_per_s)
    return tuple(sorted(arrivals))
