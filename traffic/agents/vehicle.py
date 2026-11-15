"""Connected vehicle agent (role VIAGEM_LIGADA), and the fleet that runs them.

A connected vehicle reports what its driver sees: queued behind an obstacle on
its link for ``observe_s`` seconds, it sends one ``IncidentReport`` to the
controller at the end of that link, which verifies incidents there. It reports
each link once. It sees nothing of other links, and a plain queue is not an
obstacle, so a vehicle never reports the congestion an incident causes upstream.

On entering a link that ends at an intersection, the vehicle tells that
intersection's controller that it is coming (``VehicleApproaching``), and the
controller may advise it to avoid some of its exits (``RouteAdvice``). If the
rest of the route uses one of them, a driver who follows advice takes a
shortest route that avoids them, as long as it is at most ``max_detour_links``
longer; a driver who does not, or a detour that is too long, keeps the route
(rule R6). The vehicle never turns back on the link it is on.

Each connected trip gets its own agent, for as long as the trip lasts: the app
switches on when the vehicle departs and off when it arrives. ``ConnectedFleet``
starts and stops them; it is part of the environment, not of the system.
"""

import random
from collections.abc import Callable

from traffic.agents.base import Outgoing
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    IncidentReport,
    Payload,
    RouteAdvice,
    VehicleApproaching,
    decode,
    not_understood,
)
from traffic.mas.views import ConnectedVehicles, VehicleView
from traffic.sim.network import RoadNetwork

SIGHTING_CONFIDENCE = 0.9
REPORT_TTL_S = 120
APPROACH_TTL_S = 60

VerifierFor = Callable[[str], str]


class VehicleLogic:
    """What a connected vehicle reports, without SPADE.

    Attributes:
        view: What the vehicle knows of its situation.
    """

    def __init__(
        self,
        view: VehicleView,
        verifier_for: VerifierFor,
        observe_s: int,
        network: RoadNetwork | None = None,
        follows_advice: bool = False,
        max_detour_links: int = 2,
        rng: random.Random | None = None,
    ) -> None:
        """Create the logic of one vehicle.

        Args:
            view: What the vehicle knows of its situation.
            verifier_for: JID of the controller at the end of a link, which
                verifies incidents there and advises on routes.
            observe_s: Seconds behind an obstacle before reporting it.
            network: Topology of the roads. Without it the vehicle neither
                announces itself nor takes advice.
            follows_advice: Whether the driver follows route advice.
            max_detour_links: Extra links the driver accepts for a detour.
            rng: Breaks ties between equally short detours.
        """
        self.view = view
        self.reroutes = 0
        self.declined = 0
        self._verifier_for = verifier_for
        self._observe_s = observe_s
        self._network = network
        self._follows_advice = follows_advice
        self._max_detour_links = max_detour_links
        self._rng = rng or random.Random(0)
        self._seen: tuple[str, int] | None = None
        self._reported: set[str] = set()
        self._announced: str | None = None

    def observe(self, now: int) -> list[Outgoing]:
        """Announce the vehicle ahead, and report an obstacle seen for long enough.

        Args:
            now: Current simulated second.

        Returns:
            The notice and the report to send, if any.
        """
        return self._announce(now) + self._look(now)

    def _announce(self, now: int) -> list[Outgoing]:
        link = self.view.link
        if self._network is None or link is None or link == self._announced:
            return []
        self._announced = link
        if self._network.is_terminal(self._network.links[link].target):
            return []
        notice = VehicleApproaching(sim_time=now, ttl_s=APPROACH_TTL_S, link=link)
        return [Outgoing(self._verifier_for(link), notice)]

    def handle(self, payload: Payload, sender: str, now: int) -> list[Outgoing]:
        """Consider route advice from the controller ahead.

        Args:
            payload: The decoded message.
            sender: JID of the sender.
            now: Current simulated second.

        Returns:
            Nothing: advice needs no answer.

        Raises:
            ValueError: If the message is not one a vehicle understands.
        """
        if not isinstance(payload, RouteAdvice):
            raise ValueError(f"A connected vehicle does not handle {type(payload).__name__}")
        link = self.view.link
        if (
            self._network is None
            or link is None
            or payload.is_expired(now)
            or sender != self._verifier_for(link)
        ):
            return []
        ahead = self.view.route_ahead
        avoid = frozenset(payload.avoid_links)
        if not avoid.intersection(ahead):
            return []
        if not self._follows_advice:
            self.declined += 1
            return []
        current = self._network.links[link]
        back = f"{current.target}>{current.source}"
        detour = self._network.route_avoiding(
            current.target,
            self._network.links[ahead[-1]].target,
            avoid | {back},
            self._rng,
        )
        if detour is None or len(detour) - len(ahead) > self._max_detour_links:
            self.declined += 1
            return []
        self.view.reroute(detour)
        self.reroutes += 1
        return []

    def _look(self, now: int) -> list[Outgoing]:
        link = self.view.link
        if link is None or not self.view.obstacle_ahead or link in self._reported:
            self._seen = None
            return []
        if self._seen is None or self._seen[0] != link:
            self._seen = (link, now)
        if now - self._seen[1] < self._observe_s:
            return []
        self._reported.add(link)
        report = IncidentReport(
            sim_time=now,
            ttl_s=REPORT_TTL_S,
            link=link,
            kind="blockage",
            confidence=SIGHTING_CONFIDENCE,
        )
        return [Outgoing(self._verifier_for(link), report)]


class ConnectedVehicle(SimAgent):
    """Agent that runs ``VehicleLogic`` during one trip.

    Attributes:
        logic: What the vehicle reports.
    """

    def __init__(self, jid: str, password: str, sim: Simulation, logic: VehicleLogic) -> None:
        """Create the app of one connected vehicle.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            logic: What the vehicle reports.
        """
        super().__init__(jid, password, sim)
        self.logic = logic

    class Drive(SteppedBehaviour):
        """Looks ahead every second."""

        async def step(self, now: int) -> None:
            """Consider the advice received, then announce and report what is ahead.

            Args:
                now: Current simulated second.
            """
            logic = self.agent.logic
            while (message := await self.receive()) is not None:
                try:
                    logic.handle(decode(message), str(message.sender), now)
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
            for item in logic.observe(now):
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that looks ahead."""
        self.add_behaviour(self.Drive())


class ConnectedFleet:
    """Switches the app of each connected vehicle on and off with its trip.

    Which trips are connected is drawn once per run, from the run's seed.
    """

    def __init__(
        self,
        sim: Simulation,
        config: ConnectedVehicles,
        jid_for: Callable[[int], str],
        password: str,
        verifier_for: VerifierFor,
    ) -> None:
        """Choose the connected trips of the run.

        Args:
            sim: The simulation.
            config: Share of connected vehicles and how they report.
            jid_for: JID of the agent of a vehicle.
            password: Password for the XMPP server.
            verifier_for: JID of the agent that verifies incidents on a link.
        """
        rng: random.Random = sim.rng_for("connected-fleet")
        self._pending = [
            trip for trip in sim.world.trips if rng.random() < config.share
        ]
        self.connected = len(self._pending)
        self._sim = sim
        self._config = config
        self._jid_for = jid_for
        self._password = password
        self._verifier_for = verifier_for
        self._active: list[ConnectedVehicle] = []

    async def update(self) -> None:
        """Start the apps of trips departing now and stop those that arrived.

        Call it at the start of every simulated second.
        """
        now = self._sim.now
        for agent in [a for a in self._active if a.logic.view.finished]:
            self._active.remove(agent)
            self._sim.disable(agent)
            await agent.stop()
        while self._pending and self._pending[0].depart_s <= now:
            trip = self._pending.pop(0)
            jid = self._jid_for(trip.vehicle_id)
            rng = self._sim.rng_for(jid)
            view = VehicleView(self._sim.world, trip.vehicle_id)
            logic = VehicleLogic(
                view,
                self._verifier_for,
                self._config.observe_s,
                network=self._sim.world.network,
                follows_advice=rng.random() < self._config.compliance,
                max_detour_links=self._config.max_detour_links,
                rng=rng,
            )
            agent = ConnectedVehicle(jid, self._password, self._sim, logic)
            await agent.start()
            self._active.append(agent)

    async def stop(self) -> None:
        """Stop every app still running."""
        for agent in self._active:
            await agent.stop()
        self._active.clear()
