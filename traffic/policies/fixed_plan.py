"""Fixed-time signal plan: the reference every adaptive policy is compared with."""

from collections.abc import Iterable
from dataclasses import dataclass

from traffic.sim.network import Axis
from traffic.sim.world import SignalView, World


@dataclass(frozen=True)
class FixedPlan:
    """Green time of each phase in a plan shared by all intersections.

    Attributes:
        ns_green_s: Green time of the north-south phase.
        ew_green_s: Green time of the east-west phase.
    """

    ns_green_s: int = 27
    ew_green_s: int = 27

    def next_phase(self, signal: SignalView, now: int) -> Axis | None:
        """Decide whether one signal should switch.

        Args:
            signal: Current state of the signal.
            now: Current simulated second.

        Returns:
            The phase to switch to, or None to keep the current one.
        """
        if signal.phase is None:
            return None
        green_s = self.ns_green_s if signal.phase == "NS" else self.ew_green_s
        if now - signal.green_since < green_s:
            return None
        return "EW" if signal.phase == "NS" else "NS"

    def act(self, world: World, nodes: Iterable[str] | None = None) -> None:
        """Switch every signal whose green time has run out.

        Args:
            world: The world whose signals are controlled.
            nodes: The intersections to control; every one if omitted.
        """
        for node in world.network.intersections if nodes is None else nodes:
            phase = self.next_phase(world.signal(node), world.time)
            if phase is not None:
                world.request_phase(node, phase)


@dataclass(frozen=True)
class PushButtonCrossings:
    """A fixed plan at the junctions, and crossings that answer their button.

    It is the conventional pedestrian crossing that works: traffic keeps the
    green until someone presses the button and traffic has had at least
    ``vehicle_green_s``; then the pedestrians get the shortest green the signal
    allows, and traffic gets it back. It is a reference, with no agents.

    Attributes:
        plan: Plan of the junctions.
        vehicle_green_s: Least green traffic gets before the pedestrians' turn.
    """

    plan: FixedPlan
    vehicle_green_s: int = 20

    def act(self, world: World, nodes: Iterable[str] | None = None) -> None:
        """Run the plan at the junctions and the buttons at the crossings.

        Args:
            world: The world whose signals are controlled.
            nodes: The intersections to control; every one if omitted.
        """
        crossings = world.network.crossings
        for node in world.network.intersections if nodes is None else nodes:
            signal = world.signal(node)
            if node not in crossings:
                phase = self.plan.next_phase(signal, world.time)
            elif signal.phase == "NS":
                waited = world.pedestrians_waiting(node) > 0
                long_enough = world.time - signal.green_since >= self.vehicle_green_s
                phase = "EW" if waited and long_enough else None
            elif signal.phase == "EW":
                phase = "NS"  # the world holds it for the minimum green
            else:
                phase = None
            if phase is not None:
                world.request_phase(node, phase)
