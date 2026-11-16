"""Route advice (role ACONSELHAMENTO_ROTAS): which exits approaching vehicles should avoid.

A connected vehicle entering a link tells the controller at its end that it is
coming (``VehicleApproaching``), and the controller keeps it on its list for a
while. The controller advises against two kinds of exit of its intersection:

* an exit blocked by an incident that its neighbour has confirmed;
* an exit that is nearly full, by the queue its neighbour reports. It counts
  as congested from ``congested_share`` of the link's capacity, and stops
  counting only below ``relieved_share``, so that the advice does not flip
  every second around one threshold.

Whenever the set of exits to avoid changes, the controller sends the new set
(``RouteAdvice``) to the vehicles on its list that have not had it yet, and a
vehicle that arrives while the set is not empty gets it at once. A vehicle may
ignore the advice (rule R6). The controller never learns where a vehicle is
going: it only says which of its exits are bad, and the vehicle decides.

The vehicles in the list are the ones heading for this intersection, which are
the only ones the advice is for (rule R1: no agent advises the whole network).
"""

from collections.abc import Callable
from dataclasses import dataclass

from traffic.agents.base import Outgoing
from traffic.mas.messages import RouteAdvice
from traffic.sim.network import RoadNetwork

QueueLookup = Callable[[str], float | None]
INCIDENT = "incident"
CONGESTION = "congestion"


@dataclass(frozen=True)
class AdviceConfig:
    """When an exit counts as congested, and for how long a vehicle is listened for.

    Attributes:
        congested_share: Share of the capacity of an exit at which its queue
            makes it congested.
        relieved_share: Share below which a congested exit is no longer so.
        listen_s: Seconds after a vehicle's notice during which it gets the
            changes of the advice. It covers the link's free-flow time and a
            long wait in the queue.
        ttl_s: Seconds an advice stays valid.
    """

    congested_share: float = 0.8
    relieved_share: float = 0.6
    listen_s: int = 180
    ttl_s: int = 60

    def __post_init__(self) -> None:
        """Reject thresholds in the wrong order and times that are not positive."""
        if not 0 < self.relieved_share <= self.congested_share <= 1:
            raise ValueError("Congestion thresholds must satisfy 0 < relieved <= congested <= 1")
        if min(self.listen_s, self.ttl_s) < 1:
            raise ValueError("Advice times must be at least one second")


class RouteAdvisor:
    """The route advice of one intersection."""

    def __init__(self, network: RoadNetwork, node: str, config: AdviceConfig | None = None) -> None:
        """Create an advisor with nothing to advise and nobody to advise.

        Args:
            network: Topology of the roads.
            node: The intersection.
            config: Thresholds and times.
        """
        self.config = config or AdviceConfig()
        self._entering = {link.id for link in network.in_links[node]}
        self._exits = [
            link for link in network.out_links[node] if not network.is_terminal(link.target)
        ]
        self._congested: set[str] = set()
        self._avoid: frozenset[str] = frozenset()
        self._reason = CONGESTION
        self._listeners: dict[str, int] = {}
        self._told: dict[str, frozenset[str]] = {}

    @property
    def avoid(self) -> frozenset[str]:
        """Exits the advisor currently advises against."""
        return self._avoid

    @property
    def congested(self) -> frozenset[str]:
        """Exits that are nearly full, blocked or not."""
        return frozenset(self._congested)

    def approach(self, sender: str, link: str, now: int) -> list[Outgoing]:
        """Put a vehicle that is coming on the list, and advise it if needed.

        Args:
            sender: JID of the vehicle.
            link: Link it is on.
            now: Current simulated second.

        Returns:
            The advice, if there is something to avoid.
        """
        if link not in self._entering:
            return []
        self._listeners[sender] = now + self.config.listen_s
        self._told.pop(sender, None)
        return self._advise([sender], now)

    def update(self, blocked: set[str], queue: QueueLookup, now: int) -> list[Outgoing]:
        """Recompute the exits to avoid and tell the listeners if they changed.

        Args:
            blocked: Exits blocked by a confirmed incident.
            queue: Queue on an exit, as its neighbour reports it, or None if
                unknown.
            now: Current simulated second.

        Returns:
            The advice to send.
        """
        for vehicle, until in list(self._listeners.items()):
            if now > until:
                del self._listeners[vehicle]
                self._told.pop(vehicle, None)
        for link in self._exits:
            value = queue(link.id)
            if value is None:
                self._congested.discard(link.id)
            elif value >= self.config.congested_share * link.capacity:
                self._congested.add(link.id)
            elif value < self.config.relieved_share * link.capacity:
                self._congested.discard(link.id)
        blocked_exits = {link.id for link in self._exits if link.id in blocked}
        avoid = frozenset(blocked_exits | self._congested)
        if avoid == self._avoid:
            return []
        self._avoid = avoid
        self._reason = INCIDENT if blocked_exits else CONGESTION
        return self._advise(sorted(self._listeners), now)

    def _advise(self, vehicles: list[str], now: int) -> list[Outgoing]:
        if not self._avoid:
            return []
        advice = RouteAdvice(
            sim_time=now,
            ttl_s=self.config.ttl_s,
            avoid_links=tuple(sorted(self._avoid)),
            reason=self._reason,
        )
        messages = []
        for vehicle in vehicles:
            if self._told.get(vehicle) != self._avoid:
                self._told[vehicle] = self._avoid
                messages.append(Outgoing(vehicle, advice))
        return messages
