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

from traffic.sim.demand import EmergencyTrip, Trip
from traffic.sim.network import Axis, Link, RoadNetwork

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
class Incident:
    """Something that blocks a link, such as a crash or a broken-down vehicle.

    The blockage sits at the end of the link, so vehicles still enter and queue
    behind it, and the queue spills back upstream as the link fills. It stays
    until a response unit on the spot has worked on it for ``work_s`` seconds.

    Attributes:
        link: The link blocked.
        start_s: Second at which it happens.
        severity: Share of the link's discharge it removes: 1 blocks the link
            completely, 0.5 halves its flow on green.
        work_s: Seconds a unit on the spot needs to clear it.
    """

    link: str
    start_s: int
    severity: float = 1.0
    work_s: int = 180

    def __post_init__(self) -> None:
        """Reject severities and times that have no meaning."""
        if not 0 < self.severity <= 1:
            raise ValueError("Severity must be above 0 and at most 1")
        if self.start_s < 0 or self.work_s < 1:
            raise ValueError("Incidents need a start time and a positive work time")


@dataclass(frozen=True)
class EmergencyCrossing:
    """An emergency vehicle crossing an intersection, as its controller sees it.

    Attributes:
        t: Second of the crossing.
        vehicle: Name of the emergency vehicle.
        link: Link it came from.
    """

    t: int
    vehicle: str
    link: str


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
    free_flow_s: int = 0
    position: int = 0
    entered: bool = False
    queued: bool = False


@dataclass
class _Emergency:
    trip: EmergencyTrip
    position: int = 0
    at_stop_line_s: int = 0
    red_wait_s: int = 0
    red_crossings: int = 0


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
        incidents: tuple[Incident, ...] = (),
        emergencies: tuple[EmergencyTrip, ...] = (),
        red_crossing_s: int = 15,
        pedestrians: tuple[tuple[int, str], ...] = (),
    ) -> None:
        """Create the world with every link empty.

        Args:
            network: The road network.
            trips: Trips to release, sorted by departure time.
            signals: Safety limits of the signals.
            sink: Receives every event as a dictionary, if given.
            initial_phase: Phase on green at all intersections at the start.
            snapshot_every_s: Seconds between snapshots of queue lengths.
            incidents: Incidents that will happen during the run.
            emergencies: Trips of emergency vehicles.
            red_crossing_s: Seconds an emergency vehicle waits at a red light
                before crossing against it, with care.
            pedestrians: Arrivals of pedestrians, as ``(second, crossing)``,
                sorted by time. They press the button and wait for the
                crossing's ``EW`` phase, and then all cross at once.

        Raises:
            KeyError: If an incident or an emergency trip is on a link that does
                not exist.
            ValueError: If two incidents are on the same link at the same time,
                two emergency vehicles share a name, or ``red_crossing_s`` is
                negative.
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
        for incident in incidents:
            network.links[incident.link]
        if len({incident.link for incident in incidents}) < len(incidents):
            raise ValueError("Only one incident per link is supported")
        self._pending_incidents = sorted(incidents, key=lambda i: i.start_s)
        self._blocked: dict[str, Incident] = {}
        self._departures = {link_id: 0 for link_id in network.links}
        self._vehicles: dict[int, _Vehicle] = {}
        for trip in emergencies:
            for link_id in trip.route:
                network.links[link_id]
        if len({trip.name for trip in emergencies}) < len(emergencies):
            raise ValueError("Emergency vehicles need unique names")
        if red_crossing_s < 0:
            raise ValueError("The wait before crossing a red light cannot be negative")
        self._red_crossing_s = red_crossing_s
        self._pending_emergencies = sorted(emergencies, key=lambda trip: trip.depart_s)
        self._emergencies: dict[str, _Emergency] = {}
        self._crossings: dict[str, list[EmergencyCrossing]] = {
            node: [] for node in network.intersections
        }
        for _, node in pedestrians:
            if node not in network.crossings:
                raise ValueError(f"Pedestrians arrive at {node}, which is not a crossing")
        self._pending_pedestrians = deque(sorted(pedestrians))
        self._walkers: dict[str, list[int]] = {node: [] for node in sorted(network.crossings)}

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

    @property
    def trips(self) -> tuple[Trip, ...]:
        """Every trip of the run, sorted by departure time."""
        return tuple(self._trips)

    def departures(self, link_id: str) -> int:
        """Return how many vehicles have left a link at its stop line so far."""
        return self._departures[link_id]

    def vehicle_link(self, vehicle_id: int) -> str | None:
        """Return the link a vehicle is on, or None outside the network.

        A vehicle is outside the network before it enters and after it finishes.
        """
        vehicle = self._vehicles.get(vehicle_id)
        if vehicle is None or not vehicle.entered:
            return None
        return vehicle.route[vehicle.position]

    def vehicle_route_ahead(self, vehicle_id: int) -> tuple[str, ...]:
        """Return the links a vehicle still has to take after its current one.

        Empty outside the network.
        """
        vehicle = self._vehicles.get(vehicle_id)
        if vehicle is None or not vehicle.entered:
            return ()
        return vehicle.route[vehicle.position + 1:]

    def reroute(self, vehicle_id: int, ahead: tuple[str, ...]) -> None:
        """Replace the rest of a vehicle's route, after its current link.

        The delay of the trip is still measured against the free-flow time of
        the route it started with, so a detour counts as the delay it is.

        Args:
            vehicle_id: The vehicle, which must be on a link.
            ahead: The links it will take after its current one, ending at the
                same destination.

        Raises:
            ValueError: If the vehicle is not on a link, or the new links do not
                continue from its current link to its destination.
        """
        vehicle = self._vehicles.get(vehicle_id)
        if vehicle is None or not vehicle.entered:
            raise ValueError(f"Vehicle {vehicle_id} is not on a link")
        current = self.network.links[vehicle.route[vehicle.position]]
        links = [self.network.links[link_id] for link_id in ahead]
        destination = self.network.links[vehicle.route[-1]].target
        node = current.target
        for link in links:
            if link.source != node:
                raise ValueError(f"{link.id} does not continue from {node}")
            node = link.target
        if not links or node != destination:
            raise ValueError(f"The new route of vehicle {vehicle_id} misses {destination}")
        previous = vehicle.route[vehicle.position + 1:]
        vehicle.route = vehicle.route[: vehicle.position + 1] + tuple(ahead)
        self._emit(
            "vehicle_rerouted",
            vehicle=vehicle_id,
            link=current.id,
            extra_links=len(ahead) - len(previous),
        )

    def vehicle_queued(self, vehicle_id: int) -> bool:
        """Return whether a vehicle is waiting at a stop line."""
        vehicle = self._vehicles.get(vehicle_id)
        return vehicle is not None and vehicle.queued

    def vehicle_finished(self, vehicle_id: int) -> bool:
        """Return whether a vehicle has been released and has finished its trip."""
        return vehicle_id < self._next_trip and vehicle_id not in self._vehicles

    def emergency_link(self, name: str) -> str | None:
        """Return the link an emergency vehicle is on, or None outside the network."""
        emergency = self._emergencies.get(name)
        if emergency is None:
            return None
        return emergency.trip.route[emergency.position]

    def emergency_route_ahead(self, name: str) -> tuple[str, ...]:
        """Return the links an emergency vehicle has still to drive, its own first.

        Empty outside the network.
        """
        emergency = self._emergencies.get(name)
        if emergency is None:
            return ()
        return emergency.trip.route[emergency.position:]

    def emergency_stop_line_at(self, name: str) -> int | None:
        """Return the second an emergency vehicle reaches, or reached, its stop line.

        It drives past the queue, so the time depends only on when it entered the
        link. None outside the network.
        """
        emergency = self._emergencies.get(name)
        return None if emergency is None else emergency.at_stop_line_s

    def emergency_finished(self, name: str) -> bool:
        """Return whether an emergency vehicle has completed its trip."""
        departed = all(trip.name != name for trip in self._pending_emergencies)
        return departed and name not in self._emergencies

    def emergency_crossings(self, node: str, since_s: int) -> tuple[EmergencyCrossing, ...]:
        """Return the emergency vehicles that crossed an intersection lately.

        Args:
            node: The intersection.
            since_s: First second of interest.

        Returns:
            The crossings from ``since_s`` on, oldest first.
        """
        return tuple(c for c in self._crossings[node] if c.t >= since_s)

    def pedestrians_waiting(self, node: str) -> int:
        """Return how many pedestrians wait at a crossing, as its push-button counts them.

        Zero at any node that is not a pedestrian crossing.
        """
        return len(self._walkers.get(node, ()))

    def blockage(self, link_id: str) -> Incident | None:
        """Return the incident blocking a link, or None if it is clear.

        This is ground truth. Agents never call it: a sensor sees an incident
        only through its effect on the queue, and a unit only once on the spot.
        """
        return self._blocked.get(link_id)

    def clear_incident(self, link_id: str) -> bool:
        """Remove the blockage of a link, once a unit has worked on it.

        Args:
            link_id: The link.

        Returns:
            True if the link was blocked and is now clear.
        """
        incident = self._blocked.pop(link_id, None)
        if incident is None:
            return False
        self._emit("incident_cleared", link=link_id, start_s=incident.start_s)
        return True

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
        self._start_incidents()
        if self._walkers:
            self._move_pedestrians()
        self._release_trips()
        self._enter_network()
        self._move_to_stop_lines()
        for node in self.network.intersections:
            self._discharge(node)
        self._release_emergencies()
        self._move_emergencies()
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

    def _move_pedestrians(self) -> None:
        """Let pedestrians arrive and, where their phase is green, cross.

        Pedestrians do not queue as vehicles do: everyone waiting crosses at
        once when the ``EW`` phase turns green, and anyone who arrives while it
        is green crosses straight away.
        """
        while self._pending_pedestrians and self._pending_pedestrians[0][0] <= self.time:
            arrived_s, node = self._pending_pedestrians.popleft()
            waiting = self._walkers[node]
            if not waiting and self._signals[node].phase != "EW":
                self._emit("button_pressed", node=node)
            waiting.append(arrived_s)
        for node, waiting in self._walkers.items():
            if waiting and self._signals[node].phase == "EW":
                self._emit(
                    "pedestrians_crossed",
                    node=node,
                    waits_s=[self.time - arrived_s for arrived_s in waiting],
                )
                waiting.clear()

    def _start_incidents(self) -> None:
        while self._pending_incidents and self._pending_incidents[0].start_s <= self.time:
            incident = self._pending_incidents.pop(0)
            self._blocked[incident.link] = incident
            # Credit saved up while the link was empty on green would let the
            # first vehicle through a blockage that should stop it.
            self._links[incident.link].credit = 0.0
            self._emit(
                "incident_started",
                link=incident.link,
                severity=incident.severity,
                work_s=incident.work_s,
            )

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
            vehicle = _Vehicle(
                id=trip.vehicle_id,
                depart_s=trip.depart_s,
                route=trip.route,
                free_flow_s=self.network.free_flow_time(trip.route),
            )
            self._vehicles[vehicle.id] = vehicle
            self._backlogs.setdefault(origin, deque()).append(vehicle)
            group = {} if trip.group is None else {"group": trip.group}
            self._emit(
                "vehicle_spawned",
                vehicle=trip.vehicle_id,
                origin=origin,
                destination=destination,
                depart_s=trip.depart_s,
                free_flow_s=vehicle.free_flow_s,
                route=list(trip.route),
                **group,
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
                    vehicle.queued = True
                    state.queue.append(vehicle)

    def _discharge(self, node: str) -> None:
        phase = self._signals[node].phase
        if phase is None:
            return
        served = [link for link in self.network.in_links[node] if link.axis == phase]
        if not served:
            # On a map, a junction can have no approach in one phase group: that
            # phase only lets pedestrians cross.
            return
        # Rotating the order stops one approach always claiming free space first.
        offset = self.time % len(served)
        for link in served[offset:] + served[:offset]:
            self._discharge_link(link)

    def _discharge_link(self, link: Link) -> None:
        state = self._links[link.id]
        saturation = link.saturation_veh_s
        incident = self._blocked.get(link.id)
        if incident is not None:
            saturation *= 1 - incident.severity
        state.credit = min(state.credit + saturation, max(1.0, link.saturation_veh_s))
        while state.credit >= 1 and state.queue:
            vehicle = state.queue[0]
            next_link = self.network.links[vehicle.route[vehicle.position + 1]]
            if self._links[next_link.id].occupancy >= next_link.capacity:
                return
            state.queue.popleft()
            state.credit -= 1
            self._departures[link.id] += 1
            vehicle.queued = False
            vehicle.position += 1
            self._put_on_link(vehicle, next_link)

    def _release_emergencies(self) -> None:
        while (
            self._pending_emergencies
            and self._pending_emergencies[0].depart_s <= self.time
        ):
            trip = self._pending_emergencies.pop(0)
            first = self.network.links[trip.route[0]]
            self._emergencies[trip.name] = _Emergency(
                trip=trip, at_stop_line_s=self.time + first.free_flow_s
            )
            self._emit(
                "emergency_spawned",
                vehicle=trip.name,
                origin=first.source,
                destination=self.network.links[trip.route[-1]].target,
                depart_s=trip.depart_s,
                free_flow_s=self.network.free_flow_time(trip.route),
                urgency=trip.urgency,
            )

    def _move_emergencies(self) -> None:
        """Move each emergency vehicle that has reached its stop line.

        Traffic makes way, so it passes the queue and enters the next link even
        when it is full, and a blockage does not stop it. It crosses at once on
        green. On red, or during the clearance, it waits, and after
        ``red_crossing_s`` it crosses against the light with care.
        """
        for name in sorted(self._emergencies):
            emergency = self._emergencies[name]
            if self.time < emergency.at_stop_line_s:
                continue
            link = self.network.links[emergency.trip.route[emergency.position]]
            if self.network.is_terminal(link.target):
                self._finish_emergency(emergency)
                continue
            waited_s = self.time - emergency.at_stop_line_s
            on_green = self._signals[link.target].phase == link.axis
            if not on_green and waited_s < self._red_crossing_s:
                continue
            emergency.red_wait_s += waited_s
            emergency.red_crossings += not on_green
            self._crossings[link.target].append(
                EmergencyCrossing(t=self.time, vehicle=name, link=link.id)
            )
            self._emit(
                "emergency_crossed",
                vehicle=name,
                node=link.target,
                link=link.id,
                waited_s=waited_s,
                on_red=not on_green,
            )
            emergency.position += 1
            following = self.network.links[emergency.trip.route[emergency.position]]
            emergency.at_stop_line_s = self.time + following.free_flow_s

    def _finish_emergency(self, emergency: _Emergency) -> None:
        trip = emergency.trip
        del self._emergencies[trip.name]
        travel_s = self.time - trip.depart_s
        self._emit(
            "emergency_finished",
            vehicle=trip.name,
            depart_s=trip.depart_s,
            travel_s=travel_s,
            delay_s=travel_s - self.network.free_flow_time(trip.route),
            red_wait_s=emergency.red_wait_s,
            red_crossings=emergency.red_crossings,
            urgency=trip.urgency,
        )

    def _put_on_link(self, vehicle: _Vehicle, link: Link) -> None:
        vehicle.entered = True
        self._links[link.id].running.append((self.time + link.free_flow_s, vehicle))
        # Only the replay page uses this: with the entry times, it can place each
        # vehicle on its link and in its queue.
        self._emit("vehicle_entered", vehicle=vehicle.id, link=link.id)

    def _finish(self, vehicle: _Vehicle) -> None:
        del self._vehicles[vehicle.id]
        self.finished += 1
        travel_s = self.time - vehicle.depart_s
        self._emit(
            "vehicle_finished",
            vehicle=vehicle.id,
            depart_s=vehicle.depart_s,
            travel_s=travel_s,
            delay_s=travel_s - vehicle.free_flow_s,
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
            **({"pedestrians": {node: len(w) for node, w in self._walkers.items() if w}}
               if self._walkers else {}),
        )

    def _emit(self, event_type: str, **fields) -> None:
        if self._sink is not None:
            self._sink({"t": self.time, "type": event_type, **fields})
