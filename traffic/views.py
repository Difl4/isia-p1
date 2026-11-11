"""What each agent may see and change in the world.

``World`` holds the state of the whole city. An agent never gets the world
itself, only a view limited to its role, as set out in the environment model of
``docs/desenho.md``.
"""

from traffic.network import Axis
from traffic.world import SignalView, World


class SignalControl:
    """A controller's access to the signal of its own intersection (rule R4).

    Attributes:
        node: The intersection.
    """

    def __init__(self, world: World, node: str) -> None:
        """Give access to the signal at one intersection.

        Args:
            world: The simulated city.
            node: The intersection.

        Raises:
            KeyError: If the node is not an intersection.
        """
        if node not in world.network.intersections:
            raise KeyError(f"{node!r} is not an intersection")
        self._world = world
        self.node = node

    @property
    def state(self) -> SignalView:
        """Current phase of the signal and when it turned green."""
        return self._world.signal(self.node)

    def request(self, phase: Axis) -> bool:
        """Ask for a phase, subject to the minimum green and the clearance.

        Args:
            phase: Axis that should get green.

        Returns:
            True if the signal is on that phase or moving to it.
        """
        return self._world.request_phase(self.node, phase)
