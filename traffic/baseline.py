"""Fixed-time signal plan: the reference every adaptive policy is compared with."""

from dataclasses import dataclass

from traffic.network import Axis
from traffic.world import World


@dataclass(frozen=True)
class FixedPlan:
    """Green time of each phase in a plan shared by all intersections.

    Attributes:
        ns_green_s: Green time of the north-south phase.
        ew_green_s: Green time of the east-west phase.
    """

    ns_green_s: int = 27
    ew_green_s: int = 27

    def act(self, world: World) -> None:
        """Switch every signal whose green time has run out.

        Args:
            world: The world whose signals are controlled.
        """
        for node in world.network.intersections:
            signal = world.signal(node)
            if signal.phase is None:
                continue
            green_s = self.ns_green_s if signal.phase == "NS" else self.ew_green_s
            if world.time - signal.green_since >= green_s:
                other: Axis = "EW" if signal.phase == "NS" else "NS"
                world.request_phase(node, other)
