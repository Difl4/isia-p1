"""Traffic simulator: the environment the agents will sense and act on.

The model is store-and-forward. A vehicle crosses a link in a fixed time and then
joins a first-in, first-out queue at the stop line. The queue discharges at the
saturation flow while its signal is green and there is room on the next link, so
congestion can spill back into upstream intersections.

``World`` holds global state because it stands for the physical city. It is not
part of the multi-agent system and makes no traffic decisions.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from traffic.demand import Trip
from traffic.network import Axis, Link, RoadNetwork

EventSink = Callable[[dict], None]


@dataclass(frozen=True)
class SignalConfig:
    """Safety limits that every signal respects, whatever controls it.

    Attributes:
        min_green_s: Shortest time a phase stays green.
        clearance_s: All-red interval between two phases.
    """

    min_green_s: int = 10
    clearance_s: int = 3

    def __post_init__(self) -> None:
        """Reject values that would remove the safety margin."""
        if self.min_green_s < 1 or self.clearance_s < 1:
            raise ValueError("Signal limits must be at least one second")


@dataclass(frozen=True)
class SignalView:
    """Read-only state of a signal.

    Attributes:
        phase: Axis on green, or None during the all-red clearance.
        green_since: Second at which the current phase turned green.
    """

    phase: Axis | None
    green_since: int


@dataclass
class _Vehicle:
    id: int
    depart_s: int
    route: tuple[str, ...]
    position: int = 0


@dataclass
class _LinkState:
    running: deque[tuple[int, _Vehicle]] = field(default_factory=deque)
    queue: deque[_Vehicle] = field(default_factory=deque)
    credit: float = 0.0

    @property
    def occupancy(self) -> int:
        return len(self.running) + len(self.queue)


@dataclass
class _Signal:
    phase: Axis | None
    green_since: int = 0
    next_phase: Axis | None = None
    clearance_ends: int = 0


class World:
    """Simulated city, advanced one second at a time.

    Attributes:
        network: The road network.
        time: Current simulated second.
        spawned: Vehicles released so far, including those waiting to enter.
        finished: Vehicles that have completed their trip.
    """

    def __init__(
        self,
        network: RoadNetwork,
        trips: list[Trip],
        signals: SignalConfig | None = None,
        sink: EventSink | None = None,
        initial_phase: Axis = "NS",
        snapshot_every_s: int = 10,
    ) -> None:
        """Create the world with every link empty.

        Args:
            network: The road network.
            trips: Trips to release, sorted by departure time.
            signals: Safety limits of the signals.
            sink: Receives every event as a dictionary, if given.
            initial_phase: Phase on green at all intersections at the start.
            snapshot_every_s: Seconds between snapshots of queue lengths.
        """
        self.network = network
        self.time = 0
        self.spawned = 0
        self.finished = 0
        self._signal_config = signals or SignalConfig()
        self._sink = sink
        self._snapshot_every_s = snapshot_every_s
        self._trips = trips
        self._next_trip = 0
        self._links = {link_id: _LinkState() for link_id in network.links}
        self._signals = {
            node: _Signal(phase=initial_phase) for node in network.intersections
        }
        self._backlogs: dict[str, deque[_Vehicle]] = {}
        self._entry_credit: dict[str, float] = {}

    @property
    def active(self) -> int:
        """Vehicles released that have not finished yet."""
        return self.spawned - self.finished

    def queue_length(self, link_id: str) -> int:
        """Return the vehicles waiting at the stop line of a link."""
        return len(self._links[link_id].queue)

    def occupancy(self, link_id: str) -> int:
        """Return all vehicles on a link, moving or queued."""
        return self._links[link_id].occupancy

    def backlog(self) -> int:
        """Return the vehicles waiting outside the network for room to enter."""
        return sum(len(waiting) for waiting in self._backlogs.values())

    def signal(self, node: str) -> SignalView:
        """Return the state of the signal at an intersection."""
        signal = self._signals[node]
        return SignalView(phase=signal.phase, green_since=signal.green_since)

    def request_phase(self, node: str, phase: Axis) -> bool:
        """Ask for a phase, subject to the signal's safety limits.

        The change starts with the all-red clearance, and the new phase turns
        green when it ends.

        Args:
            node: Intersection whose signal should change.
            phase: Axis that should get green.

        Returns:
            True if the signal is on that phase or moving to it, False if the
            minimum green or an ongoing clearance prevents the change.
        """
        signal = self._signals[node]
        if signal.phase is None:
            return signal.next_phase == phase
        if signal.phase == phase:
            return True
        if self.time - signal.green_since < self._signal_config.min_green_s:
            return False
        signal.phase = None
        signal.next_phase = phase
        signal.clearance_ends = self.time + self._signal_config.clearance_s
        self._emit("phase_changed", node=node, phase=None)
        return True

    def step(self) -> None:
        """Advance the simulation by one second."""
        self._finish_clearances()
        self._release_trips()
        self._enter_network()
        self._move_to_stop_lines()
        for node in self.network.intersections:
            self._discharge(node)
        if self.time % self._snapshot_every_s == 0:
            self._snapshot()
        self.time += 1

    def _finish_clearances(self) -> None:
        for node, signal in self._signals.items():
            if signal.phase is None and self.time >= signal.clearance_ends:
                signal.phase = signal.next_phase
                signal.next_phase = None
                signal.green_since = self.time
                for link in self.network.in_links[node]:
                    if link.axis == signal.phase:
                        self._links[link.id].credit = 0.0
                self._emit("phase_changed", node=node, phase=signal.phase)

    def _release_trips(self) -> None:
        while (
            self._next_trip < len(self._trips)
            and self._trips[self._next_trip].depart_s <= self.time
        ):
            trip = self._trips[self._next_trip]
            self._next_trip += 1
            self.spawned += 1
            origin = self.network.links[trip.route[0]].source
            destination = self.network.links[trip.route[-1]].target
            self._backlogs.setdefault(origin, deque()).append(
                _Vehicle(id=trip.vehicle_id, depart_s=trip.depart_s, route=trip.route)
            )
            self._emit(
                "vehicle_spawned",
                vehicle=trip.vehicle_id,
                origin=origin,
                destination=destination,
                depart_s=trip.depart_s,
                free_flow_s=self.network.free_flow_time(trip.route),
            )

    def _enter_network(self) -> None:
        for origin, waiting in self._backlogs.items():
            if not waiting:
                # With nobody ahead, the next vehicle enters without waiting.
                self._entry_credit[origin] = 1.0
                continue
            saturation = self.network.links[waiting[0].route[0]].saturation_veh_s
            credit = min(
                self._entry_credit.get(origin, 1.0) + saturation, max(1.0, saturation)
            )
            while credit >= 1 and waiting:
                first_link = self.network.links[waiting[0].route[0]]
                if self._links[first_link.id].occupancy >= first_link.capacity:
                    break
                self._put_on_link(waiting.popleft(), first_link)
                credit -= 1
            self._entry_credit[origin] = credit

    def _move_to_stop_lines(self) -> None:
        for link_id, state in self._links.items():
            at_terminal = self.network.is_terminal(self.network.links[link_id].target)
            while state.running and state.running[0][0] <= self.time:
                _, vehicle = state.running.popleft()
                if at_terminal:
                    self._finish(vehicle)
                else:
                    state.queue.append(vehicle)

    def _discharge(self, node: str) -> None:
        phase = self._signals[node].phase
        if phase is None:
            return
        served = [link for link in self.network.in_links[node] if link.axis == phase]
        # Rotating the order stops one approach always claiming free space first.
        offset = self.time % len(served)
        for link in served[offset:] + served[:offset]:
            self._discharge_link(link)

    def _discharge_link(self, link: Link) -> None:
        state = self._links[link.id]
        state.credit = min(
            state.credit + link.saturation_veh_s, max(1.0, link.saturation_veh_s)
        )
        while state.credit >= 1 and state.queue:
            vehicle = state.queue[0]
            next_link = self.network.links[vehicle.route[vehicle.position + 1]]
            if self._links[next_link.id].occupancy >= next_link.capacity:
                return
            state.queue.popleft()
            state.credit -= 1
            vehicle.position += 1
            self._put_on_link(vehicle, next_link)

    def _put_on_link(self, vehicle: _Vehicle, link: Link) -> None:
        self._links[link.id].running.append((self.time + link.free_flow_s, vehicle))

    def _finish(self, vehicle: _Vehicle) -> None:
        self.finished += 1
        travel_s = self.time - vehicle.depart_s
        self._emit(
            "vehicle_finished",
            vehicle=vehicle.id,
            depart_s=vehicle.depart_s,
            travel_s=travel_s,
            delay_s=travel_s - self.network.free_flow_time(vehicle.route),
        )

    def _snapshot(self) -> None:
        self._emit(
            "snapshot",
            queues={
                link_id: len(state.queue)
                for link_id, state in self._links.items()
                if state.queue
            },
            occupancy={
                link_id: state.occupancy
                for link_id, state in self._links.items()
                if state.occupancy
            },
            backlog=self.backlog(),
            active=self.active,
        )

    def _emit(self, event_type: str, **fields) -> None:
        if self._sink is not None:
            self._sink({"t": self.time, "type": event_type, **fields})
