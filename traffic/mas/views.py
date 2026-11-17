"""What each agent may see and change in the world.

``World`` holds the state of the whole city. An agent never gets the world
itself, only a view limited to its role, as set out in the environment model of
``docs/desenho.md``.
"""

import random
from dataclasses import dataclass

from traffic.sim.network import Axis
from traffic.sim.world import EmergencyCrossing, SignalView, World


class SignalControl:
    """A controller's access to the signal of its own intersection (rule R4).

    Attributes:
        node: The intersection.
    """

    def __init__(self, world: World, node: str) -> None:
        """Give access to the signal at one intersection.

        Args:
            world: The simulated city.
            node: The intersection.

        Raises:
            KeyError: If the node is not an intersection.
        """
        if node not in world.network.intersections:
            raise KeyError(f"{node!r} is not an intersection")
        self._world = world
        self.node = node

    @property
    def state(self) -> SignalView:
        """Current phase of the signal and when it turned green."""
        return self._world.signal(self.node)

    def request(self, phase: Axis) -> bool:
        """Ask for a phase, subject to the minimum green and the clearance.

        Args:
            phase: Axis that should get green.

        Returns:
            True if the signal is on that phase or moving to it.
        """
        return self._world.request_phase(self.node, phase)

    @property
    def pedestrians_waiting(self) -> int:
        """Pedestrians waiting at the push-button, if the node is a crossing.

        The button is equipment of the crossing itself, as the signal is: the
        controller counts who pressed it and has not crossed yet.
        """
        return self._world.pedestrians_waiting(self.node)

    def emergency_crossings(self, since_s: int) -> tuple[EmergencyCrossing, ...]:
        """Emergency vehicles that crossed the intersection from ``since_s`` on.

        This is ``crossing[n]`` of the environment model: the controller sees
        who crosses its own intersection, for example by a transponder.

        Args:
            since_s: First second of interest.
        """
        return self._world.emergency_crossings(self.node, since_s)


class EmergencyView:
    """What an emergency vehicle knows: its route, its link and when it reaches the end.

    Attributes:
        vehicle: Name of the vehicle.
    """

    def __init__(self, world: World, vehicle: str) -> None:
        """Give an emergency vehicle access to its own situation.

        Args:
            world: The simulated city.
            vehicle: Name of the vehicle.
        """
        self._world = world
        self.vehicle = vehicle

    @property
    def link(self) -> str | None:
        """Link the vehicle is on, or None outside the network."""
        return self._world.emergency_link(self.vehicle)

    @property
    def route_ahead(self) -> tuple[str, ...]:
        """Links the vehicle has still to drive, its own first."""
        return self._world.emergency_route_ahead(self.vehicle)

    @property
    def stop_line_at(self) -> int | None:
        """Second at which it reaches, or reached, the end of its link."""
        return self._world.emergency_stop_line_at(self.vehicle)

    @property
    def finished(self) -> bool:
        """Whether the vehicle has completed its trip."""
        return self._world.emergency_finished(self.vehicle)


@dataclass(frozen=True)
class FaultySensor:
    """A sensor that raises false alarms, such as one with a stuck detector.

    Attributes:
        link: Link of the faulty sensor.
        false_report_every_s: Mean seconds between two false suspicions.
    """

    link: str
    false_report_every_s: int = 300

    def __post_init__(self) -> None:
        """Reject a period that is not positive."""
        if self.false_report_every_s < 1:
            raise ValueError("False reports need a positive mean period")


@dataclass(frozen=True)
class SensorConfig:
    """How the roadside sensors measure their link and when they suspect.

    Attributes:
        noise_sd: Standard deviation, in vehicles, of the error added to each
            measurement of the queue and of the occupancy. The result is
            rounded and kept within what the link can physically hold. The
            count of vehicles leaving the link has no error.
        stall_s: Seconds with vehicles queued and none leaving after which a
            sensor suspects that its link is blocked. It must be longer than a
            red light, or every red would raise a suspicion; the longest red is
            the maximum red of max-pressure plus the clearance.
        min_queue: Vehicles that must be queued for a stall to count.
        repeat_s: Seconds between two reports of the same stall while it lasts,
            so that the report is still valid when other sources arrive.
        faulty: Sensors that raise false alarms.
    """

    noise_sd: float = 0.0
    stall_s: int = 90
    min_queue: int = 3
    repeat_s: int = 240
    faulty: tuple[FaultySensor, ...] = ()

    def __post_init__(self) -> None:
        """Reject values that have no meaning."""
        if self.noise_sd < 0:
            raise ValueError("Sensor noise cannot be negative")
        if min(self.stall_s, self.min_queue, self.repeat_s) < 1:
            raise ValueError("Stall time, minimum queue and repeat time must be positive")

    @property
    def confidence(self) -> float:
        """Confidence a sensor declares in its readings: 1 without noise."""
        return 1 / (1 + self.noise_sd)


@dataclass(frozen=True)
class Measurement:
    """One reading of a link.

    Attributes:
        queue: Vehicles waiting at the stop line.
        occupancy: Vehicles on the link, moving or queued.
        departures: Vehicles that have left the link at the stop line since the
            start, as a loop detector counts them.
    """

    queue: int
    occupancy: int
    departures: int


class LinkSensing:
    """A sensor's access to the one link it covers, with measurement noise.

    Attributes:
        link: The link covered.
        config: How exactly the sensor measures.
    """

    def __init__(
        self, world: World, link: str, config: SensorConfig, rng: random.Random
    ) -> None:
        """Give access to one link.

        Args:
            world: The simulated city.
            link: The link covered.
            config: How exactly the sensor measures.
            rng: Source of the noise, of the sensor's own.

        Raises:
            KeyError: If the link does not exist.
        """
        self._capacity = world.network.links[link].capacity
        self._world = world
        self._rng = rng
        self.link = link
        self.config = config

    def measure(self) -> Measurement:
        """Measure the link now.

        Returns:
            The queue and occupancy, with noise. The occupancy is never below
            the queue nor above the capacity of the link.
        """
        queue = self._world.queue_length(self.link)
        occupancy = self._world.occupancy(self.link)
        if self.config.noise_sd > 0:
            queue = self._noisy(queue, 0)
            occupancy = self._noisy(occupancy, queue)
        return Measurement(
            queue=queue,
            occupancy=occupancy,
            departures=self._world.departures(self.link),
        )

    def _noisy(self, value: int, floor: int) -> int:
        noisy = round(value + self._rng.gauss(0, self.config.noise_sd))
        return min(max(noisy, floor), self._capacity)


@dataclass(frozen=True)
class ConnectedVehicles:
    """Which vehicles carry the connected-vehicle app, and how they report.

    Attributes:
        share: Probability that a trip is made by a connected vehicle.
        observe_s: Seconds a connected vehicle waits behind an obstacle before
            reporting it, so that it does not report every brief stop.
        compliance: Probability that the driver of a connected vehicle follows
            route advice, drawn once per trip. A driver who does still declines
            a detour longer than ``max_detour_links``.
        max_detour_links: Extra links a driver accepts to avoid the advised
            links.
    """

    share: float = 0.0
    observe_s: int = 10
    compliance: float = 0.0
    max_detour_links: int = 2

    def __post_init__(self) -> None:
        """Reject shares outside 0 to 1 and non-positive limits."""
        if not 0 <= self.share <= 1 or not 0 <= self.compliance <= 1:
            raise ValueError("Shares of connected vehicles must be from 0 to 1")
        if self.observe_s < 1:
            raise ValueError("The observation time must be positive")
        if self.max_detour_links < 0:
            raise ValueError("The accepted detour cannot be negative")


class VehicleView:
    """What a connected vehicle knows: its own link and route, and what is ahead.

    A driver queued on a blocked link sees the obstacle at the end of it. A
    driver on any other link only sees that traffic is not moving. The vehicle
    may change the rest of its own route, and nobody else's.

    Attributes:
        vehicle: Identifier of the vehicle.
    """

    def __init__(self, world: World, vehicle: int) -> None:
        """Give a vehicle access to its own situation.

        Args:
            world: The simulated city.
            vehicle: Identifier of the vehicle.
        """
        self._world = world
        self.vehicle = vehicle

    @property
    def link(self) -> str | None:
        """Link the vehicle is on, or None outside the network."""
        return self._world.vehicle_link(self.vehicle)

    @property
    def queued(self) -> bool:
        """Whether the vehicle is waiting at a stop line."""
        return self._world.vehicle_queued(self.vehicle)

    @property
    def route_ahead(self) -> tuple[str, ...]:
        """Links the vehicle still has to take after its current one."""
        return self._world.vehicle_route_ahead(self.vehicle)

    def reroute(self, ahead: tuple[str, ...]) -> None:
        """Change the rest of the vehicle's own route (``route[v]``).

        Args:
            ahead: The links to take after the current one.
        """
        self._world.reroute(self.vehicle, ahead)

    @property
    def obstacle_ahead(self) -> bool:
        """Whether the vehicle is queued behind a blockage on its link."""
        link = self.link
        return self.queued and link is not None and self._world.blockage(link) is not None

    @property
    def finished(self) -> bool:
        """Whether the vehicle has completed its trip."""
        return self._world.vehicle_finished(self.vehicle)


class OnSiteAccess:
    """What a response unit can do once it is at an incident.

    The unit only learns whether there is a blockage, and how long it will take
    to clear, when it gets there; before that it knows only what it was told.
    """

    def __init__(self, world: World) -> None:
        """Give a unit access to the links it visits.

        Args:
            world: The simulated city.
        """
        self._world = world

    def work_needed_s(self, link: str) -> int | None:
        """Seconds of work the blockage on a link needs, or None if it is clear.

        Args:
            link: The link the unit has reached.
        """
        incident = self._world.blockage(link)
        return incident.work_s if incident is not None else None

    def clear(self, link: str) -> bool:
        """Remove the blockage of the link the unit is working on.

        Args:
            link: The link.

        Returns:
            True if there was a blockage.
        """
        return self._world.clear_incident(link)
