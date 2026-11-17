"""Emergency vehicle agent (role TRÂNSITO_EMERGÊNCIA): asks for green ahead.

As soon as the vehicle enters a link that ends at an intersection, it asks that
intersection's controller for a corridor (``CorridorRequest``, FIPA-Request),
with the second it will reach the stop line. It drives past the queue, so it
knows that second from the moment it enters the link. Each request is a
conversation of its own, and the vehicle asks only the next intersection, which
keeps a corridor short and leaves the others free to serve their traffic.

Each request carries a sealed bid for the priority auction that the controller
runs if two corridors collide (``traffic.agents.corridors``): the urgency of
the call, from the triage. The auction prices each vehicle at the delay it
imposes on the others, so bidding the true urgency is the best the vehicle can
do, and it does just that. When a corridor ends with ``CorridorDone``, the
vehicle pays the price it carries out of its priority credits for the trip.
Once they run out it bids 0: its delay then counts for nothing, and it goes
after any vehicle that still bids.

A request with no answer is sent again in the same conversation and with the
same ``msg_id``, a limited number of times; the controller answers a repetition
with the answer it already gave. A refusal, or no answer at all, leaves the
vehicle to cross as it would without the system. If the controller releases the
corridor with a failure while the vehicle is still on that link, it asks again,
once, in a new conversation.

The vehicle knows the controllers from the topology and the configuration, not
from a directory (rule R1).

If the city has an incident manager (``traffic.agents.incident_manager``), the
vehicle also tells it, on entering each link, which links it still has to
drive, and that its trip is over when it ends (``EmergencyRoute``). The manager
uses it to clear first the incidents on the way of an emergency.
"""

from collections.abc import Callable
from dataclasses import dataclass

from traffic.agents.base import ConversationIds, Outgoing
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    CorridorCancelled,
    CorridorDone,
    CorridorFailed,
    CorridorGranted,
    CorridorRefused,
    CorridorRequest,
    EmergencyRoute,
    NotUnderstood,
    Payload,
    decode,
    not_understood,
)
from traffic.mas.views import EmergencyView
from traffic.sim.network import RoadNetwork

ControllerFor = Callable[[str], str]


@dataclass(frozen=True)
class RequestConfig:
    """How an emergency vehicle insists on an answer.

    Attributes:
        reply_timeout_s: Seconds it waits for an answer before asking again.
        max_retries: Times it repeats an unanswered request before giving up.
        max_requests: Conversations it opens for one link, counting the first.
    """

    reply_timeout_s: int = 3
    max_retries: int = 2
    max_requests: int = 2

    def __post_init__(self) -> None:
        """Reject limits that make no sense."""
        if self.reply_timeout_s < 1 or self.max_requests < 1 or self.max_retries < 0:
            raise ValueError("Invalid limits for corridor requests")


@dataclass
class _Request:
    link: str
    controller: str
    thread: str
    payload: CorridorRequest
    status: str
    reply_by: int
    retries: int = 0


class EmergencyLogic:
    """What an emergency vehicle asks for and when, without SPADE."""

    def __init__(
        self,
        jid: str,
        view: EmergencyView,
        network: RoadNetwork,
        controller_for: ControllerFor,
        config: RequestConfig | None = None,
        urgency: int = 1,
        credits: int = 0,
        supervisor: str | None = None,
    ) -> None:
        """Create the logic of one emergency vehicle.

        Args:
            jid: The agent's JID.
            view: What the vehicle knows of its situation.
            network: Topology of the roads.
            controller_for: JID of the controller of an intersection.
            config: How the vehicle insists on an answer.
            urgency: Triage level of the call, which the vehicle bids.
            credits: Priority credits for the whole trip.
            supervisor: JID of the city's incident manager, to tell the route
                to, or None.
        """
        self.view = view
        self.config = config or RequestConfig()
        self.urgency = urgency
        self.credits = credits
        self._network = network
        self._controller_for = controller_for
        self._ids = ConversationIds(jid)
        self._requests: dict[str, _Request] = {}
        self._opened: dict[str, int] = {}
        self._supervisor = supervisor
        self._told_route: tuple[str, ...] | None = None

    def status(self, link: str) -> str | None:
        """State of the last request for a link, for tests and logs."""
        latest = [r for r in self._requests.values() if r.link == link]
        return latest[-1].status if latest else None

    def bid(self) -> int:
        """Return the bid for the next request: the urgency, or 0 without credits."""
        return self.urgency if self.credits > 0 else 0

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """React to an answer of a controller.

        Args:
            payload: The decoded message.
            sender: JID of the controller.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            A new request, if a corridor failed while the vehicle still needs it.

        Raises:
            ValueError: If the message is not one the vehicle understands.
        """
        if not isinstance(
            payload,
            (CorridorGranted, CorridorRefused, CorridorDone, CorridorFailed,
             CorridorCancelled, NotUnderstood),
        ):
            raise ValueError(f"An emergency vehicle does not handle {type(payload).__name__}")
        request = self._requests.get(thread)
        if request is None or sender != request.controller:
            return []
        if isinstance(payload, CorridorGranted):
            if request.status == "pending":
                request.status = "granted"
        elif isinstance(payload, (CorridorRefused, NotUnderstood)):
            request.status = "refused"
        elif isinstance(payload, CorridorDone):
            if request.status != "done":
                self.credits = max(0, self.credits - payload.price)
            request.status = "done"
        elif isinstance(payload, CorridorFailed):
            request.status = "failed"
            if self.view.link == request.link:
                return self._open(request.link, now)
        elif isinstance(payload, CorridorCancelled):
            request.status = "cancelled"
        return []

    def drive(self, now: int) -> list[Outgoing]:
        """Ask the next intersection for a corridor, and insist when unanswered.

        Args:
            now: Current simulated second.

        Returns:
            The requests to send.
        """
        messages = []
        link = self.view.link
        for request in self._requests.values():
            if request.status != "pending" or now <= request.reply_by:
                continue
            if request.link != link:
                request.status = "passed"
            elif request.retries >= self.config.max_retries:
                request.status = "gave_up"
            else:
                request.retries += 1
                request.reply_by = now + self.config.reply_timeout_s
                messages.append(Outgoing(request.controller, request.payload, request.thread))
        if link is not None and link not in self._opened:
            if not self._network.is_terminal(self._network.links[link].target):
                messages += self._open(link, now)
        if self._supervisor is not None:
            messages += self._tell_route(self.view.route_ahead, now)
        return messages

    def arrive(self, now: int) -> list[Outgoing]:
        """Tell the incident manager, once, that the trip is over.

        Args:
            now: Current simulated second.

        Returns:
            The empty route to send, if the manager has not been told yet.
        """
        return self._tell_route((), now)

    def _tell_route(self, route: tuple[str, ...], now: int) -> list[Outgoing]:
        if self._supervisor is None or route == self._told_route:
            return []
        if self._told_route is None and not route:
            return []
        self._told_route = route
        notice = EmergencyRoute(
            sim_time=now, vehicle=self.view.vehicle, links=route, urgency=self.urgency
        )
        return [Outgoing(self._supervisor, notice)]

    def _open(self, link: str, now: int) -> list[Outgoing]:
        opened = self._opened.get(link, 0)
        eta_s = self.view.stop_line_at
        if opened >= self.config.max_requests or eta_s is None:
            return []
        self._opened[link] = opened + 1
        thread = self._ids.new("corridor")
        controller = self._controller_for(self._network.links[link].target)
        payload = CorridorRequest(
            sim_time=now,
            ttl_s=max(1, eta_s - now),
            msg_id=thread,
            reply_by=now + self.config.reply_timeout_s,
            vehicle=self.view.vehicle,
            from_link=link,
            eta_s=eta_s,
            bid=self.bid(),
        )
        self._requests[thread] = _Request(
            link=link,
            controller=controller,
            thread=thread,
            payload=payload,
            status="pending",
            reply_by=payload.reply_by,
        )
        return [Outgoing(controller, payload, thread)]


class EmergencyVehicleAgent(SimAgent):
    """Agent that runs ``EmergencyLogic`` for one emergency vehicle.

    Attributes:
        logic: What the vehicle asks for.
        depart_s: Second at which the vehicle enters the network.
    """

    def __init__(
        self, jid: str, password: str, sim: Simulation, logic: EmergencyLogic, depart_s: int
    ) -> None:
        """Create the agent of one emergency vehicle.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            logic: What the vehicle asks for.
            depart_s: Second at which the vehicle enters the network.
        """
        super().__init__(jid, password, sim)
        self.logic = logic
        self.depart_s = depart_s

    class Drive(SteppedBehaviour):
        """Asks for corridors while the vehicle is on its way."""

        async def step(self, now: int) -> None:
            """Handle the answers, then ask ahead.

            Args:
                now: Current simulated second.
            """
            logic = self.agent.logic
            outgoing = []
            while (message := await self.receive()) is not None:
                try:
                    outgoing += logic.handle(
                        decode(message), str(message.sender), message.thread, now
                    )
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
            if logic.view.finished:
                outgoing += logic.arrive(now)
                self.sleep_until(10**9)
            elif now < self.agent.depart_s:
                self.sleep_until(self.agent.depart_s)
            else:
                outgoing += logic.drive(now)
            for item in outgoing:
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that asks for corridors."""
        self.add_behaviour(self.Drive())
