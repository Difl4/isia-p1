"""Road network as a directed graph of signalised intersections and terminals.

Intersections form a rectangular grid. Each road on the edge of the grid ends in
a terminal, where vehicles enter and leave the network.
"""

import random
from collections import deque
from dataclasses import dataclass
from typing import Literal

Axis = Literal["NS", "EW"]
Side = Literal["north", "south", "east", "west"]
SIDES: tuple[Side, ...] = ("north", "south", "east", "west")


@dataclass(frozen=True)
class GridConfig:
    """Size of the grid and physical parameters shared by all links.

    Attributes:
        rows: Number of intersection rows.
        cols: Number of intersection columns.
        free_flow_s: Seconds to traverse a link without queuing.
        capacity: Maximum number of vehicles a link can hold.
        saturation_veh_s: Vehicles per second a link discharges on green.
    """

    rows: int = 4
    cols: int = 4
    free_flow_s: int = 25
    capacity: int = 40
    saturation_veh_s: float = 0.5

    def __post_init__(self) -> None:
        """Reject values that have no physical meaning."""
        if self.rows < 1 or self.cols < 1:
            raise ValueError("The grid needs at least one row and one column")
        if self.free_flow_s < 1 or self.capacity < 1 or self.saturation_veh_s <= 0:
            raise ValueError("Link parameters must be positive")


@dataclass(frozen=True)
class Link:
    """A directed, single-lane road segment.

    Attributes:
        id: Unique identifier, in the form ``source>target``.
        source: Upstream node.
        target: Downstream node.
        axis: Direction of travel, which decides the signal phase that serves it.
        free_flow_s: Seconds to traverse the link without queuing.
        capacity: Maximum number of vehicles the link can hold.
        saturation_veh_s: Vehicles per second the link discharges on green.
    """

    id: str
    source: str
    target: str
    axis: Axis
    free_flow_s: int
    capacity: int
    saturation_veh_s: float


class RoadNetwork:
    """Grid road network with its topology queries.

    Attributes:
        config: Parameters the network was built from.
        intersections: Identifiers of the signalised nodes.
        links: Every link, by identifier.
        in_links: Links entering each node.
        out_links: Links leaving each node.
    """

    def __init__(self, config: GridConfig) -> None:
        """Build the grid.

        Args:
            config: Size of the grid and link parameters.
        """
        self.config = config
        self.intersections: tuple[str, ...] = tuple(
            self._intersection(row, col)
            for row in range(config.rows)
            for col in range(config.cols)
        )
        self.links: dict[str, Link] = {}
        self.in_links: dict[str, list[Link]] = {}
        self.out_links: dict[str, list[Link]] = {}
        self._terminals: dict[Side, tuple[str, ...]] = {}
        self._distances: dict[str, dict[str, int]] = {}
        self._build()

    @staticmethod
    def _intersection(row: int, col: int) -> str:
        return f"I_{row}_{col}"

    def _build(self) -> None:
        config = self.config
        for row in range(config.rows):
            for col in range(config.cols):
                here = self._intersection(row, col)
                if col + 1 < config.cols:
                    self._add_road(here, self._intersection(row, col + 1), "EW")
                if row + 1 < config.rows:
                    self._add_road(here, self._intersection(row + 1, col), "NS")

        self._add_terminals(
            "north", config.cols, lambda i: self._intersection(0, i), "NS"
        )
        self._add_terminals(
            "south", config.cols, lambda i: self._intersection(config.rows - 1, i), "NS"
        )
        self._add_terminals(
            "west", config.rows, lambda i: self._intersection(i, 0), "EW"
        )
        self._add_terminals(
            "east", config.rows, lambda i: self._intersection(i, config.cols - 1), "EW"
        )

    def _add_terminals(self, side: Side, count: int, neighbour, axis: Axis) -> None:
        terminals = []
        for index in range(count):
            terminal = f"T_{side}_{index}"
            terminals.append(terminal)
            self._add_road(terminal, neighbour(index), axis)
        self._terminals[side] = tuple(terminals)

    def _add_road(self, first: str, second: str, axis: Axis) -> None:
        self._add_link(first, second, axis)
        self._add_link(second, first, axis)

    def _add_link(self, source: str, target: str, axis: Axis) -> None:
        link = Link(
            id=f"{source}>{target}",
            source=source,
            target=target,
            axis=axis,
            free_flow_s=self.config.free_flow_s,
            capacity=self.config.capacity,
            saturation_veh_s=self.config.saturation_veh_s,
        )
        self.links[link.id] = link
        self.out_links.setdefault(source, []).append(link)
        self.in_links.setdefault(target, []).append(link)

    def terminals(self, side: Side) -> tuple[str, ...]:
        """Return the terminals on one side of the grid.

        Args:
            side: Side of the grid.

        Returns:
            Terminal identifiers, in order along that side.
        """
        return self._terminals[side]

    def is_terminal(self, node: str) -> bool:
        """Return whether a node is a terminal rather than an intersection."""
        return node.startswith("T_")

    def _distances_to(self, destination: str) -> dict[str, int]:
        if destination not in self._distances:
            distances = {destination: 0}
            pending = deque([destination])
            while pending:
                node = pending.popleft()
                for link in self.in_links[node]:
                    if link.source not in distances:
                        distances[link.source] = distances[node] + 1
                        pending.append(link.source)
            self._distances[destination] = distances
        return self._distances[destination]

    def hops(self, origin: str, destination: str) -> int:
        """Return the number of links on a shortest route between two nodes."""
        return self._distances_to(destination)[origin]

    def route(
        self, origin: str, destination: str, rng: random.Random
    ) -> tuple[str, ...]:
        """Draw a shortest route between two nodes.

        All links have the same length, so the shortest route is the one with the
        fewest links. Ties are broken at random at each node.

        Args:
            origin: Node where the route starts.
            destination: Node where the route ends.
            rng: Source of randomness for breaking ties.

        Returns:
            Identifiers of the links to traverse, in order.
        """
        distances = self._distances_to(destination)
        route = []
        node = origin
        while node != destination:
            options = [
                link
                for link in self.out_links[node]
                if distances[link.target] == distances[node] - 1
            ]
            link = rng.choice(options)
            route.append(link.id)
            node = link.target
        return tuple(route)

    def route_avoiding(
        self,
        origin: str,
        destination: str,
        avoid: frozenset[str],
        rng: random.Random,
    ) -> tuple[str, ...] | None:
        """Draw a shortest route between two nodes that avoids some links.

        Args:
            origin: Node where the route starts.
            destination: Node where the route ends.
            avoid: Links the route must not use.
            rng: Source of randomness for breaking ties.

        Returns:
            Identifiers of the links to traverse, or None if every route to the
            destination uses an avoided link.
        """
        distances = {destination: 0}
        pending = deque([destination])
        while pending:
            node = pending.popleft()
            for link in self.in_links.get(node, []):
                # Leaving the network at a terminal and coming back is not a route.
                through_terminal = self.is_terminal(link.source) and link.source != origin
                if link.id not in avoid and link.source not in distances and not through_terminal:
                    distances[link.source] = distances[node] + 1
                    pending.append(link.source)
        if origin not in distances:
            return None
        route = []
        node = origin
        while node != destination:
            options = [
                link
                for link in self.out_links[node]
                if link.id not in avoid
                and distances.get(link.target) == distances[node] - 1
            ]
            link = rng.choice(options)
            route.append(link.id)
            node = link.target
        return tuple(route)

    def free_flow_time(self, route: tuple[str, ...]) -> int:
        """Return the seconds a route takes without queuing or red lights."""
        return sum(self.links[link_id].free_flow_s for link_id in route)
