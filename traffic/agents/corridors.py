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

Priority auction
----------------

Two corridors on crossing axes conflict when their windows, up to the expected
arrivals, overlap: both cannot have green at once, so one vehicle crosses
first and the other waits for the switch. The controller decides that order
with a sealed-bid **VCG auction** (Vickrey-Clarke-Groves):

* **Bids.** Every request carries a sealed bid (``CorridorRequest.bid``): the
  urgency of the call, from the triage, which says how much one second of that
  vehicle's delay is worth. The controller opens the bids only when there is a
  conflict, and no vehicle sees another's bid.
* **Order.** The newcomer either crosses before the granted corridors it
  conflicts with, all on the other axis, or after them. For each order the
  controller estimates the delays: the group that goes first crosses on time,
  and the other waits until ``lead_s`` seconds after the last vehicle of the
  first group, the time it takes to clear the intersection and switch. It
  picks the order with the lowest sum of bid times delay. On a tie the granted
  corridors go first, which is the old first-come rule. Nobody is refused:
  every vehicle keeps its corridor, and the controller serves them in that
  order.
* **Price.** Each vehicle pays the delay it imposes on the others, weighted by
  their bids: the Clarke pivot rule. The vehicle that goes first pays the
  weighted delay of the one that waits; the one that waits usually pays
  nothing. With these prices, bidding the true urgency is a dominant strategy
  in each auction. The price is charged when the corridor is used, in
  ``CorridorDone``, out of the vehicle's priority credits for the trip; a
  vehicle that has run out bids 0 (``traffic.agents.emergency``).

When the arrivals are a few seconds apart, crossing in order of arrival delays
nobody, and the auction keeps that order whatever the bids. It only puts a more
urgent vehicle first when they arrive almost together, which is when the order
matters. An earlier version gave the whole intersection to the highest bid and
withdrew the other corridor; the runs showed that it cost the loser 7 to 13 s
to save the winner nothing, because the controller could have served both.

The auction needs no extra messages, because the bids travel with the requests,
and it is decided at once, with no rounds to wait for: an emergency vehicle
asks only about 23 s before it arrives. ``CorridorConfig.auction`` set to False
restores the first-come rule, in which a conflicting request is refused, so
that the experiments can measure the auction. If a vehicle with a corridor is
late, the corridor ranked first keeps the priority until it ends.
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
        auction: Whether a priority auction orders conflicting corridors. If
            False, the later request is refused, first come, first served.
    """

    lead_s: int = 5
    hold_s: int = 15
    grace_s: int = 30
    auction: bool = True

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
    bid: int
    # Order in which the controller serves the corridors: the expected arrival,
    # unless an auction put the corridor before or after others.
    rank: float = 0.0
    # Credits owed for the auctions so far, charged when the vehicle crosses.
    price: int = 0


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
        conflicts = [
            corridor
            for corridor in self._open.values()
            if corridor.axis != axis
            and start <= corridor.eta_s
            and self.config.protects_from(corridor.eta_s) <= request.eta_s
        ]
        corridor = _Corridor(
            thread=thread,
            requester=sender,
            vehicle=request.vehicle,
            link=request.from_link,
            axis=axis,
            eta_s=request.eta_s,
            bid=request.bid,
            rank=request.eta_s,
        )
        if not conflicts:
            return [self._grant(corridor, now, delay_s=0)]
        if not self.config.auction:
            return [self._refuse(request, sender, thread, now, "conflicting corridor")]
        return [self._auction(corridor, conflicts, now)]

    def _delays(self, first: list[_Corridor], then: list[_Corridor]) -> dict[str, int]:
        """Estimate each vehicle's delay if one group crosses before the other.

        Args:
            first: Corridors served first, which cross on time.
            then: Corridors served after them, on the other axis.

        Returns:
            The delay of each corridor, by conversation.
        """
        clear_s = max(corridor.eta_s for corridor in first) + self.config.lead_s
        delays = {corridor.thread: 0 for corridor in first}
        delays.update({c.thread: max(0, clear_s - c.eta_s) for c in then})
        return delays

    def _cheapest(
        self, newcomer: _Corridor | None, defenders: list[_Corridor]
    ) -> tuple[bool, dict[str, int], int]:
        """Find the order with the lowest weighted delay.

        Args:
            newcomer: The new corridor, or None to leave it out.
            defenders: Granted corridors it conflicts with.

        Returns:
            Whether the newcomer goes first, the delays of that order, and
            its weighted delay. A side left empty delays nobody.
        """
        if newcomer is None or not defenders:
            return False, {}, 0
        bids = {c.thread: c.bid for c in [newcomer, *defenders]}
        best = None
        # Defenders first comes first, so that it wins ties.
        for newcomer_first in (False, True):
            order = ([newcomer], defenders) if newcomer_first else (defenders, [newcomer])
            delays = self._delays(*order)
            cost = sum(bids[thread] * delay for thread, delay in delays.items())
            if best is None or cost < best[2]:
                best = (newcomer_first, delays, cost)
        return best

    def _auction(
        self, newcomer: _Corridor, defenders: list[_Corridor], now: int
    ) -> Outgoing:
        """Order a new corridor and the granted ones it conflicts with, and price them.

        The rules are in the module docstring.

        Args:
            newcomer: The new corridor, not yet granted.
            defenders: Granted corridors on the other axis whose windows overlap.
            now: Current simulated second.

        Returns:
            The grant of the new corridor.
        """
        newcomer_first, delays, _ = self._cheapest(newcomer, defenders)
        everyone = [newcomer, *defenders]

        def weighted(thread_out: str, delays: dict[str, int]) -> int:
            return sum(
                c.bid * delays.get(c.thread, 0) for c in everyone if c.thread != thread_out
            )

        prices = {}
        for corridor in everyone:
            rest = [c for c in defenders if c.thread != corridor.thread]
            alone = None if corridor is newcomer else newcomer
            _, _, without = self._cheapest(alone, rest)
            prices[corridor.thread] = weighted(corridor.thread, delays) - without
        for corridor in everyone:
            corridor.price += prices[corridor.thread]
        if newcomer_first:
            newcomer.rank = min(c.rank for c in defenders) - 0.5
        else:
            newcomer.rank = max(newcomer.eta_s, max(c.rank for c in defenders) + 0.5)
        order = sorted(everyone, key=lambda c: (c.rank, c.thread))
        self._log(
            "corridor_auction",
            node=self._node,
            vehicle=order[0].vehicle,
            challenger=newcomer.vehicle,
            order=[c.vehicle for c in order],
            bids={c.vehicle: c.bid for c in everyone},
            delays={c.vehicle: delays[c.thread] for c in everyone},
            prices={c.vehicle: prices[c.thread] for c in everyone},
        )
        return self._grant(newcomer, now, delay_s=delays[newcomer.thread])

    def _grant(self, corridor: _Corridor, now: int, delay_s: int) -> Outgoing:
        self._open[corridor.thread] = corridor
        self._log(
            "corridor_granted",
            node=self._node,
            vehicle=corridor.vehicle,
            link=corridor.link,
            eta_s=corridor.eta_s,
            bid=corridor.bid,
        )
        granted = CorridorGranted(
            sim_time=now,
            ttl_s=max(1, corridor.eta_s - now + self.config.grace_s),
            vehicle=corridor.vehicle,
            green_at=max(corridor.eta_s + delay_s, now + self.config.lead_s),
        )
        return self._answer(corridor.requester, granted, corridor.thread)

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
            One ``CorridorDone`` per corridor used, with the price it owes.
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
                    price=corridor.price,
                )
                done = CorridorDone(
                    sim_time=now, vehicle=corridor.vehicle, price=corridor.price
                )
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
            The phase of the corridor ranked first, and whether the controller
            must switch to it (True) or only keep it (False). None when no
            corridor needs anything yet. Corridors are ranked by expected
            arrival, unless an auction ordered them otherwise.
        """
        due = [
            corridor
            for corridor in self._open.values()
            if now >= self.config.protects_from(corridor.eta_s)
        ]
        if not due:
            return None
        first = min(due, key=lambda corridor: (corridor.rank, corridor.thread))
        return first.axis, now >= first.eta_s - self.config.lead_s
