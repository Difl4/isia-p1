"""What each agent may see and change in the world.

``World`` holds the state of the whole city. An agent never gets the world
itself, only a view limited to its role, as set out in the environment model of
``docs/desenho.md``.
"""

import random
from dataclasses import dataclass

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


@dataclass(frozen=True)
class SensorConfig:
    """How exactly the roadside sensors measure their link.

    Attributes:
        noise_sd: Standard deviation, in vehicles, of the error added to each
            measurement of the queue and of the occupancy. The result is
            rounded and kept within what the link can physically hold.
    """

    noise_sd: float = 0.0

    def __post_init__(self) -> None:
        """Reject a negative standard deviation."""
        if self.noise_sd < 0:
            raise ValueError("Sensor noise cannot be negative")

    @property
    def confidence(self) -> float:
        """Confidence a sensor declares in its readings: 1 without noise."""
        return 1 / (1 + self.noise_sd)


@dataclass(frozen=True)
class Measurement:
    """One reading of a link.

    Attributes:
        queue: Vehicles waiting at the stop line.
        occupancy: Vehicles on the link, moving or queued.
    """

    queue: int
    occupancy: int


class LinkSensing:
    """A sensor's access to the one link it covers, with measurement noise.

    Attributes:
        link: The link covered.
        config: How exactly the sensor measures.
    """

    def __init__(
        self, world: World, link: str, config: SensorConfig, rng: random.Random
    ) -> None:
        """Give access to one link.

        Args:
            world: The simulated city.
            link: The link covered.
            config: How exactly the sensor measures.
            rng: Source of the noise, of the sensor's own.

        Raises:
            KeyError: If the link does not exist.
        """
        self._capacity = world.network.links[link].capacity
        self._world = world
        self._rng = rng
        self.link = link
        self.config = config

    def measure(self) -> Measurement:
        """Measure the link now.

        Returns:
            The queue and occupancy, with noise. The occupancy is never below
            the queue nor above the capacity of the link.
        """
        queue = self._world.queue_length(self.link)
        occupancy = self._world.occupancy(self.link)
        if self.config.noise_sd > 0:
            queue = self._noisy(queue, 0)
            occupancy = self._noisy(occupancy, queue)
        return Measurement(queue=queue, occupancy=occupancy)

    def _noisy(self, value: int, floor: int) -> int:
        noisy = round(value + self._rng.gauss(0, self.config.noise_sd))
        return min(max(noisy, floor), self._capacity)
