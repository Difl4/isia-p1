"""Response units, and the conventional way of handling incidents.

The conventional response stands for what a city does without the multi-agent
system: someone phones the incident in after ``report_after_s`` seconds, and a
central dispatcher sends the nearest free unit. It is a reference for the
experiments, not part of the system, which detects and assigns incidents without
a dispatcher (rule R1).

Units travel at free-flow speed along a shortest route, as if traffic made way
for them. A unit stuck in the queue it is meant to clear would make every
incident a deadlock, which says more about the model than about the response.
"""

from dataclasses import dataclass

from traffic.sim.network import RoadNetwork
from traffic.sim.world import Incident, World


@dataclass(frozen=True)
class UnitConfig:
    """A response unit, such as a tow truck.

    Attributes:
        name: Unique name.
        depot: Node where the unit waits at the start.
        capability: Kind of work it does; only ``tow`` exists for now.
    """

    name: str
    depot: str
    capability: str = "tow"


@dataclass(frozen=True)
class ConventionalResponse:
    """How long incidents take to reach a dispatcher without the system.

    Attributes:
        report_after_s: Seconds between an incident and the phone call that
            reports it.
    """

    report_after_s: int = 600

    def __post_init__(self) -> None:
        """Reject a negative delay."""
        if self.report_after_s < 0:
            raise ValueError("The report delay cannot be negative")


def travel_time_s(network: RoadNetwork, origin: str, link_id: str) -> int:
    """Seconds a unit takes from a node to the blockage at the end of a link.

    Args:
        network: The road network.
        origin: Node where the unit is.
        link_id: The blocked link.

    Returns:
        Free-flow time along a shortest route to the start of the link, plus the
        link itself.
    """
    link = network.links[link_id]
    return (network.hops(origin, link.source) + 1) * link.free_flow_s


@dataclass
class _Job:
    incident: Incident
    unit: str
    done_at: int


class CentralDispatch:
    """The conventional response: phone reports and a central dispatcher.

    Create one per run, because it keeps track of the units.
    """

    def __init__(
        self,
        network: RoadNetwork,
        incidents: tuple[Incident, ...],
        units: tuple[UnitConfig, ...],
        config: ConventionalResponse,
    ) -> None:
        """Prepare the dispatcher with every unit free at its depot.

        Args:
            network: The road network.
            incidents: Incidents of the scenario, reported after the delay.
            units: The response units.
            config: How long reports take.

        Raises:
            ValueError: If there are incidents but no units, or a depot does
                not exist.
        """
        if incidents and not units:
            raise ValueError("Incidents need at least one response unit")
        for unit in units:
            if unit.depot not in network.in_links:
                raise ValueError(f"Unknown depot {unit.depot!r} for {unit.name}")
        self._network = network
        self._reports = sorted(incidents, key=lambda i: i.start_s + config.report_after_s)
        self._report_after_s = config.report_after_s
        self._position = {unit.name: unit.depot for unit in units}
        self._free = [unit.name for unit in units]
        self._waiting: list[Incident] = []
        self._jobs: list[_Job] = []

    def act(self, world: World) -> None:
        """Take the reports due, dispatch free units and finish the work done.

        Args:
            world: The simulated city.
        """
        now = world.time
        for job in [job for job in self._jobs if job.done_at <= now]:
            self._jobs.remove(job)
            world.clear_incident(job.incident.link)
            self._position[job.unit] = self._network.links[job.incident.link].target
            self._free.append(job.unit)
        while self._reports and self._reports[0].start_s + self._report_after_s <= now:
            self._waiting.append(self._reports.pop(0))
        while self._waiting and self._free:
            incident = self._waiting.pop(0)
            unit = min(
                self._free,
                key=lambda name: (
                    travel_time_s(self._network, self._position[name], incident.link),
                    name,
                ),
            )
            self._free.remove(unit)
            travel_s = travel_time_s(self._network, self._position[unit], incident.link)
            self._jobs.append(_Job(incident, unit, now + travel_s + incident.work_s))
