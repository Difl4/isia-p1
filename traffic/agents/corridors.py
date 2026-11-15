"""Green corridors for emergency vehicles: the controller's side of FIPA-Request.

An emergency vehicle asks the controller of the next intersection for green on
its approach (``CorridorRequest``), with the second it will reach the stop line.
The controller agrees (``CorridorGranted``) or refuses (``CorridorRefused``) and,
once it has agreed, owes the vehicle the end of the protocol:
``CorridorDone`` when it sees the vehicle cross, or ``CorridorFailed`` if the
vehicle has not crossed some time after it was expected, so that a corridor is
never held for ever.

While a corridor is open the request prevails over max-pressure (rule R2), but
never over the minimum green or the clearance, which the world enforces (rule
R3). The controller works in two windows before the expected arrival:

* in the last ``lead_s`` seconds it switches to the vehicle's phase, which is
  enough to get through the clearance in time;
* in the ``hold_s`` seconds before that it only refuses to leave that phase, so
  that a late switch away cannot leave the minimum green in the way.

A request whose windows, up to its expected arrival, overlap those of a
corridor already granted on the other axis is refused: two emergency vehicles
cannot have green on crossing approaches at once. The vehicle then crosses as
it would without a corridor. If a vehicle with a corridor is late, the
corridor expected first keeps the priority until it ends.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from traffic.agents.base import Outgoing
from traffic.mas.messages import (
    CorridorCancel,
    CorridorCancelled,
    CorridorDone,
    CorridorFailed,
    CorridorGranted,
    CorridorRefused,
    CorridorRequest,
    Payload,
)
from traffic.sim.network import Axis, RoadNetwork
from traffic.sim.world import EmergencyCrossing

Log = Callable[..., None]
CORRIDOR_SCHEMAS = (CorridorRequest, CorridorCancel)


def _no_log(kind: str, **fields) -> None:
    """Discard an event, for logic used outside a simulation."""


@dataclass(frozen=True)
class CorridorConfig:
    """When the controller acts on a corridor it has granted.

    Attributes:
        lead_s: Seconds before the expected arrival from which the controller
            switches to the vehicle's phase. It must cover the clearance.
        hold_s: Seconds before that window during which the controller does not
            leave the vehicle's phase. With the lead, it must cover the minimum
            green, or a switch away just before the lead window could hold the
            vehicle's phase red when it arrives.
        grace_s: Seconds after the expected arrival before an unused corridor
            is released with ``CorridorFailed``.
    """

    lead_s: int = 5
    hold_s: int = 15
    grace_s: int = 30

    def __post_init__(self) -> None:
        """Reject windows that are not positive."""
        if min(self.lead_s, self.hold_s, self.grace_s) < 1:
            raise ValueError("Corridor windows must be at least one second")

    def protects_from(self, eta_s: int) -> int:
        """Return the first second the controller gives up anything for a corridor."""
        return eta_s - self.lead_s - self.hold_s


@dataclass
class _Corridor:
    thread: str
    requester: str
    vehicle: str
    link: str
    axis: Axis
    eta_s: int


class CorridorManager:
    """The corridors of one intersection, from request to crossing."""

    def __init__(
        self,
        network: RoadNetwork,
        node: str,
        config: CorridorConfig | None = None,
        log: Log = _no_log,
    ) -> None:
        """Create a manager with no corridor open.

        Args:
            network: Topology of the roads.
            node: The intersection.
            config: When to act on a granted corridor.
            log: Records the decisions, for the metrics.
        """
        self.config = config or CorridorConfig()
        self._network = network
        self._node = node
        self._log = log
        self._approaches = {link.id: link.axis for link in network.in_links[node]}
        self._open: dict[str, _Corridor] = {}
        # Last answer in each conversation, sent again if a request is repeated.
        self._answers: dict[str, Outgoing] = {}

    def open_corridors(self) -> tuple[str, ...]:
        """Vehicles with a corridor granted and not yet ended, for tests and logs."""
        return tuple(sorted(corridor.vehicle for corridor in self._open.values()))

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """React to a request or a cancellation.

        Args:
            payload: The decoded message.
            sender: JID of the vehicle.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            The replies.
        """
        if isinstance(payload, CorridorRequest):
            return self._on_request(payload, sender, thread, now)
        if isinstance(payload, CorridorCancel):
            return self._on_cancel(payload, sender, thread, now)
        return []

    def _on_request(
        self, request: CorridorRequest, sender: str, thread: str, now: int
    ) -> list[Outgoing]:
        previous = self._answers.get(thread)
        if previous is not None:
            # A repetition after a lost answer: answer the same again.
            return [previous] if previous.to == sender else []
        axis = self._approaches.get(request.from_link)
        if axis is None:
            return [self._refuse(request, sender, thread, now, "not an approach of " + self._node)]
        start = self.config.protects_from(request.eta_s)
        for corridor in self._open.values():
            other_start = self.config.protects_from(corridor.eta_s)
            if corridor.axis != axis and start <= corridor.eta_s and other_start <= request.eta_s:
                return [self._refuse(request, sender, thread, now, "conflicting corridor")]
        self._open[thread] = _Corridor(
            thread=thread,
            requester=sender,
            vehicle=request.vehicle,
            link=request.from_link,
            axis=axis,
            eta_s=request.eta_s,
        )
        self._log(
            "corridor_granted",
            node=self._node,
            vehicle=request.vehicle,
            link=request.from_link,
            eta_s=request.eta_s,
        )
        granted = CorridorGranted(
            sim_time=now,
            ttl_s=max(1, request.eta_s - now + self.config.grace_s),
            vehicle=request.vehicle,
            green_at=max(request.eta_s, now + self.config.lead_s),
        )
        return [self._answer(sender, granted, thread)]

    def _refuse(
        self, request: CorridorRequest, sender: str, thread: str, now: int, reason: str
    ) -> Outgoing:
        self._log(
            "corridor_refused",
            node=self._node,
            vehicle=request.vehicle,
            link=request.from_link,
            reason=reason,
        )
        refusal = CorridorRefused(sim_time=now, vehicle=request.vehicle, reason=reason)
        return self._answer(sender, refusal, thread)

    def _answer(self, to: str, payload: Payload, thread: str) -> Outgoing:
        answer = Outgoing(to, payload, thread)
        self._answers[thread] = answer
        return answer

    def _on_cancel(
        self, cancel: CorridorCancel, sender: str, thread: str, now: int
    ) -> list[Outgoing]:
        corridor = self._open.get(thread)
        if corridor is None or corridor.requester != sender:
            return []
        del self._open[thread]
        self._log("corridor_cancelled", node=self._node, vehicle=corridor.vehicle)
        done = CorridorCancelled(sim_time=now, vehicle=corridor.vehicle)
        return [self._answer(sender, done, thread)]

    def observe(self, crossings: Iterable[EmergencyCrossing], now: int) -> list[Outgoing]:
        """End the corridors of the vehicles seen crossing.

        Args:
            crossings: Emergency vehicles that crossed the intersection lately.
            now: Current simulated second.

        Returns:
            One ``CorridorDone`` per corridor used.
        """
        messages = []
        for crossing in crossings:
            for thread, corridor in list(self._open.items()):
                if (corridor.vehicle, corridor.link) != (crossing.vehicle, crossing.link):
                    continue
                del self._open[thread]
                self._log(
                    "corridor_done",
                    node=self._node,
                    vehicle=corridor.vehicle,
                    late_s=crossing.t - corridor.eta_s,
                )
                done = CorridorDone(sim_time=now, vehicle=corridor.vehicle)
                messages.append(self._answer(corridor.requester, done, thread))
        return messages

    def maintain(self, now: int) -> list[Outgoing]:
        """Release the corridors whose vehicle never came.

        Args:
            now: Current simulated second.

        Returns:
            One ``CorridorFailed`` per corridor released.
        """
        messages = []
        for thread, corridor in list(self._open.items()):
            if now <= corridor.eta_s + self.config.grace_s:
                continue
            del self._open[thread]
            self._log("corridor_failed", node=self._node, vehicle=corridor.vehicle)
            failure = CorridorFailed(
                sim_time=now, vehicle=corridor.vehicle, reason="vehicle did not cross in time"
            )
            messages.append(self._answer(corridor.requester, failure, thread))
        return messages

    def priority(self, now: int) -> tuple[Axis, bool] | None:
        """Return the phase an open corridor needs now, if any.

        Args:
            now: Current simulated second.

        Returns:
            The phase of the corridor expected first, and whether the
            controller must switch to it (True) or only keep it (False). None
            when no corridor needs anything yet.
        """
        due = [
            corridor
            for corridor in self._open.values()
            if now >= self.config.protects_from(corridor.eta_s)
        ]
        if not due:
            return None
        first = min(due, key=lambda corridor: (corridor.eta_s, corridor.thread))
        return first.axis, now >= first.eta_s - self.config.lead_s
