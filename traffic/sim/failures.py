"""Controller failures: when the agent of an intersection is down, and what then.

A failure takes the controller agent out of the run: it no longer decides, and
messages sent to it are lost. The signal itself does not go dark. Its cabinet,
the equipment at the roadside, runs the scenario's ``tuned`` fixed plan until
the controller is back, as real signal controllers fall back to a stored plan
when they lose their coordination. The cabinet is part of the environment, like
the world: it follows a timer and talks to no one.

The references have no agents, but the same failure applies to them: during it,
the intersection follows the ``tuned`` plan instead of the reference policy. So
every policy faces the same failure, and with ``fixed_plan_tuned`` the failure
changes nothing.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from traffic.policies.fixed_plan import FixedPlan
from traffic.sim.world import World

FALLBACK_PLAN = "tuned"

EventSink = Callable[[dict], None]


@dataclass(frozen=True)
class ControllerFailure:
    """The controller of one intersection going down for a while.

    Attributes:
        node: The intersection.
        start_s: Second at which the controller fails.
        end_s: Second at which a new controller starts, with nothing it knew
            before, or None if it never comes back.
    """

    node: str
    start_s: int
    end_s: int | None = None

    def __post_init__(self) -> None:
        """Reject a failure that ends before it starts."""
        if self.start_s < 0:
            raise ValueError("A controller failure needs a start time")
        if self.end_s is not None and self.end_s <= self.start_s:
            raise ValueError("A controller failure must end after it starts")

    def is_down(self, second: int) -> bool:
        """Return whether the controller is down at a given second."""
        return self.start_s <= second and (self.end_s is None or second < self.end_s)


def failed_nodes(failures: Iterable[ControllerFailure], second: int) -> frozenset[str]:
    """Return the intersections whose controller is down at a given second."""
    return frozenset(f.node for f in failures if f.is_down(second))


def transitions(
    failures: Iterable[ControllerFailure], second: int
) -> list[tuple[str, str]]:
    """Return the controllers that fail or come back at a given second.

    Args:
        failures: The failures of the scenario.
        second: Current simulated second.

    Returns:
        Pairs of event type, ``controller_failed`` or ``controller_recovered``,
        and intersection, in the order of the failures.
    """
    events = []
    for failure in failures:
        if failure.start_s == second:
            events.append(("controller_failed", failure.node))
        if failure.end_s == second:
            events.append(("controller_recovered", failure.node))
    return events


class SignalCabinet:
    """The roadside equipment that keeps the signals going while controllers are down.

    Attributes:
        failures: The failures of the scenario.
        plan: The plan each signal follows while its controller is down.
    """

    def __init__(self, failures: tuple[ControllerFailure, ...], plan: FixedPlan) -> None:
        """Create the cabinets of a run.

        Args:
            failures: The failures of the scenario.
            plan: The plan each signal follows while its controller is down.
        """
        self.failures = failures
        self.plan = plan

    def act(self, world: World) -> None:
        """Switch each signal without a controller whose green time has run out.

        Args:
            world: The world whose signals are kept going.
        """
        self.plan.act(world, failed_nodes(self.failures, world.time))


class NodePolicy(Protocol):
    """Signal control that can be told which intersections to control."""

    def act(self, world: World, nodes: Iterable[str] | None = None) -> None:
        """Change the signals of the given intersections, or of every one."""


class WithFailures:
    """A reference policy whose intersections fall back on a fixed plan when they fail.

    Attributes:
        policy: The reference policy.
        cabinet: Runs the signals whose controller is down.
    """

    def __init__(
        self,
        policy: NodePolicy,
        failures: tuple[ControllerFailure, ...],
        plan: FixedPlan,
        sink: EventSink | None = None,
    ) -> None:
        """Wrap a reference policy.

        Args:
            policy: The reference policy.
            failures: The failures of the scenario.
            plan: The plan each signal follows while its controller is down.
            sink: Receives the failures and recoveries, if given.
        """
        self.policy = policy
        self.cabinet = SignalCabinet(failures, plan)
        self._sink = sink

    def act(self, world: World) -> None:
        """Let the policy control the working intersections and the cabinets the rest.

        Args:
            world: The world whose signals are controlled.
        """
        if self._sink is not None:
            for kind, node in transitions(self.cabinet.failures, world.time):
                self._sink({"t": world.time, "type": kind, "node": node})
        # The cabinets act first, as they do before the agents decide.
        self.cabinet.act(world)
        down = failed_nodes(self.cabinet.failures, world.time)
        self.policy.act(
            world, [node for node in world.network.intersections if node not in down]
        )
