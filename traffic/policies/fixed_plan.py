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
