"""Max-pressure signal control (Varaiya, 2013).

The pressure of a phase is the sum, over the links it serves, of the queue at the
stop line minus the mean queue on the links those vehicles can move on to. The
signal gives green to the phase with the higher pressure, so it serves long
queues that have room to move and holds back traffic that would only fill a
congested link downstream.

A controller does not know where each queued vehicle is heading, so it gives the
same weight to every exit except the U-turn. An exit to a terminal counts as
empty, because vehicles leave the network there.

The rule needs only the queues on the links entering the intersection and on
the links leaving it, which are the entry queues of the neighbours. That is what
makes it fit rule R1 of ``docs/desenho.md``. This module holds only the rule.
Where the queues come from is up to the caller: ``PerfectInformationMaxPressure``
reads them from the world, and the controller agents get them from their sensors
and neighbours.
"""

import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from traffic.sim.network import Axis, Link, RoadNetwork
from traffic.sim.world import SignalView, World

QueueLookup = Callable[[str], float | None]


@dataclass(frozen=True)
class MaxPressureConfig:
    """Parameters of the max-pressure rule.

    The defaults come from ``python -m traffic.experiments.tune_max_pressure``
    on the rush hour scenario, with seeds the experiments do not use.

    Attributes:
        switch_margin: How much higher, in vehicles, the pressure of the other
            phase must be before the signal switches. Each switch costs the
            all-red clearance, so a small margin avoids switching back and forth
            over a difference of one or two vehicles.
        max_red_s: Longest a phase with vehicles waiting stays red, counted from
            when the current phase turned green. Without it, a margin above zero
            can leave one or two vehicles waiting for ever on a quiet approach,
            because their pressure never beats the busy one by enough. At a
            pedestrian crossing it is also the longest a pedestrian waits once
            traffic has had its green.
        pedestrian_weight: Pressure that each pedestrian waiting at a crossing
            adds to the pedestrians' phase, in vehicles. Only maps with
            pedestrians have crossings.
    """

    switch_margin: float = 2.0
    max_red_s: int = 60
    pedestrian_weight: float = 1.0

    def __post_init__(self) -> None:
        """Reject a negative margin and a guard that could never fire."""
        if self.switch_margin < 0:
            raise ValueError("The switch margin cannot be negative")
        if self.max_red_s < 1:
            raise ValueError("The maximum red must be at least one second")
        if self.pedestrian_weight < 0:
            raise ValueError("The weight of a pedestrian cannot be negative")


def add_pedestrians(
    config: MaxPressureConfig,
    pressure: dict[Axis, float],
    waiting: dict[Axis, bool],
    pedestrians: int,
) -> None:
    """Count the pedestrians waiting at a crossing in its ``EW`` phase.

    At a crossing, ``EW`` serves no vehicle, so without this it would never get
    green. Elsewhere ``pedestrians`` is zero and nothing changes.

    Args:
        config: Parameters of the rule.
        pressure: Pressure of each phase, updated in place.
        waiting: Whether each phase has anyone waiting, updated in place.
        pedestrians: Pedestrians waiting at the crossing's button.
    """
    if pedestrians:
        pressure["EW"] += config.pedestrian_weight * pedestrians
        waiting["EW"] = True


def other_phase(phase: Axis) -> Axis:
    """Return the phase that conflicts with the given one."""
    return "EW" if phase == "NS" else "NS"


def exits(network: RoadNetwork, link: Link) -> tuple[Link, ...]:
    """Return the links a vehicle on ``link`` may take next, U-turn excluded.

    Args:
        network: The road network.
        link: A link entering an intersection.

    Returns:
        The links leaving the intersection, except the one back to where the
        vehicle came from.
    """
    return tuple(
        out
        for out in network.out_links[link.target]
        if out.target != link.source
    )


def phase_pressure(
    network: RoadNetwork, node: str, phase: Axis, queue: QueueLookup
) -> float:
    """Compute the pressure of one phase at an intersection.

    Args:
        network: The road network.
        node: The intersection.
        phase: The phase whose pressure is wanted.
        queue: Returns the queue at the stop line of a link, or None if it is
            unknown. It is called for the links entering ``node`` on that phase
            and for their exits that end at an intersection, never for links
            that end at a terminal. An unknown exit, such as one into a
            neighbour that has gone silent, is left out of the mean.

    Returns:
        The pressure, in vehicles. It is negative when the exits are more
        congested than the approaches.

    Raises:
        ValueError: If the queue of a link entering ``node`` is unknown. Without
            it the rule has nothing to weigh, and the controller must fall back
            on another plan instead.
    """
    total = 0.0
    for link in network.in_links[node]:
        if link.axis != phase:
            continue
        upstream = queue(link.id)
        if upstream is None:
            raise ValueError(f"Unknown queue on {link.id}, which enters {node}")
        downstream = [
            0.0 if network.is_terminal(out.target) else queue(out.id)
            for out in exits(network, link)
        ]
        known = [value for value in downstream if value is not None]
        total += upstream - (statistics.mean(known) if known else 0.0)
    return total


def choose_phase(
    config: MaxPressureConfig,
    signal: SignalView,
    now: int,
    pressure: Mapping[Axis, float],
    waiting: Mapping[Axis, bool],
) -> Axis | None:
    """Decide whether a signal should switch.

    The answer ignores the minimum green: the world refuses an early switch, and
    the controller asks again the next second.

    Args:
        config: Parameters of the rule.
        signal: Current state of the signal.
        now: Current simulated second.
        pressure: Pressure of each phase.
        waiting: Whether each phase has any vehicle queued at the stop line.

    Returns:
        The phase to switch to, or None to keep the current one. During the
        clearance it is always None, because the next phase is already chosen.
    """
    if signal.phase is None:
        return None
    other = other_phase(signal.phase)
    if pressure[other] > pressure[signal.phase] + config.switch_margin:
        return other
    if waiting[other] and now - signal.green_since >= config.max_red_s:
        return other
    return None


class PerfectInformationMaxPressure:
    """Max-pressure at every intersection, with exact queues read from the world.

    It is a reference, not part of the multi-agent system. Every intersection
    uses only its own queues and those of its neighbours, as the agents will, but
    it reads them exactly and at once, with no sensor noise, latency or lost
    messages. The gap between this policy and the controller agents measures
    what decentralised, imperfect information costs.

    Attributes:
        config: Parameters of the rule.
    """

    def __init__(self, config: MaxPressureConfig | None = None) -> None:
        """Set the parameters of the rule.

        Args:
            config: Parameters of the rule; the tuned defaults if omitted.
        """
        self.config = config or MaxPressureConfig()

    def act(self, world: World, nodes: Iterable[str] | None = None) -> None:
        """Switch every signal the rule says should switch.

        Args:
            world: The world whose signals are controlled.
            nodes: The intersections to control; every one if omitted.
        """
        network = world.network
        for node in network.intersections if nodes is None else nodes:
            pressure = {
                phase: phase_pressure(network, node, phase, world.queue_length)
                for phase in ("NS", "EW")
            }
            waiting = {
                phase: any(
                    world.queue_length(link.id)
                    for link in network.in_links[node]
                    if link.axis == phase
                )
                for phase in ("NS", "EW")
            }
            add_pedestrians(self.config, pressure, waiting, world.pedestrians_waiting(node))
            phase = choose_phase(
                self.config, world.signal(node), world.time, pressure, waiting
            )
            if phase is not None:
                world.request_phase(node, phase)
