"""Road network as a directed graph of signalised intersections and terminals.

The network is either a rectangular grid (``GridConfig``) or a map of real
streets read from a file (``MapConfig``). In both, each road that leaves the
area ends in a terminal, where vehicles enter and leave the network, and
terminals are grouped into gates: the four sides of a grid, or named entries
such as ``boavista_west`` on a map.

Every intersection has two phase groups, labelled ``NS`` and ``EW``. On the
grid they are the two directions of travel. On a map each approach is given to
one of them, for example the traffic on a ring against the avenue entering it.
"""

import dataclasses
import heapq
import json
import math
import random
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Axis = Literal["NS", "EW"]
AXES: tuple[Axis, ...] = ("NS", "EW")
Side = Literal["north", "south", "east", "west"]
SIDES: tuple[Side, ...] = ("north", "south", "east", "west")
TERMINAL_PREFIX = "T_"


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
class MapNode:
    """A node of a map: a signalised intersection or a terminal.

    Attributes:
        id: Unique identifier. Terminals start with ``T_``.
        x: Metres east of the map's origin.
        y: Metres south of the map's origin, as on a screen.
        name: Streets that meet there, for people to read.
        kind: ``junction``, or ``crossing`` for a pedestrian crossing with
            signals in the middle of a street.
    """

    id: str
    x: float
    y: float
    name: str = ""
    kind: str = "junction"


#: A crossing this close to either end of its link belongs to the junction there.
CROSSING_END_MARGIN_M = 15.0


@dataclass(frozen=True)
class MapCrossing:
    """A pedestrian crossing with signals, in the middle of a link.

    Attributes:
        id: Unique identifier, which becomes the node's when pedestrians are on.
        link: The link it is on, as ``source>target``. The link the other way
            between the same two nodes, if there is one, crosses it too.
        at_m: Metres from the start of ``link``.
        x: Metres east of the map's origin.
        y: Metres south of the map's origin.
        name: Street it is on.
        button: Whether OpenStreetMap says it has a push-button.
    """

    id: str
    link: str
    at_m: float
    x: float
    y: float
    name: str = ""
    button: bool = True


@dataclass(frozen=True)
class MapLink:
    """A directed road between two nodes of a map.

    Attributes:
        source: Upstream node.
        target: Downstream node.
        axis: Phase group of the target intersection that serves the link.
            Links into a terminal have no signal, but still need a group.
        length_m: Length of the road, in metres.
        lanes: Lanes in this direction.
        speed_kmh: Speed of free-flowing traffic.
        name: Street the link is on.
    """

    source: str
    target: str
    axis: Axis
    length_m: float
    lanes: int = 1
    speed_kmh: float = 50.0
    name: str = ""

    def __post_init__(self) -> None:
        """Reject values that have no physical meaning."""
        if self.axis not in AXES:
            raise ValueError(f"Unknown phase group {self.axis!r} on {self.source}>{self.target}")
        if self.length_m <= 0 or self.lanes < 1 or self.speed_kmh <= 0:
            raise ValueError(f"Link {self.source}>{self.target} needs a positive length, lanes and speed")


@dataclass(frozen=True)
class MapConfig:
    """A network of real streets: its nodes, links and named gates.

    The links are single queues, as on the grid. A road with more lanes holds
    and discharges more vehicles, in proportion.

    Attributes:
        name: Short name of the area.
        nodes: Intersections and terminals.
        links: Directed roads between them.
        gates: Named groups of terminals, which the demand uses as origins and
            destinations, as the sides of a grid.
        vehicle_space_m: Road length each queued vehicle takes up.
        saturation_veh_s_per_lane: Vehicles per second a lane discharges on
            green (0.5 is 1800 vehicles per hour).
        source: Where the map came from, for people to read.
        crossings: Pedestrian crossings with signals. They are not nodes until
            ``with_crossings`` makes them so, for scenarios with pedestrians.
    """

    name: str
    nodes: tuple[MapNode, ...]
    links: tuple[MapLink, ...]
    gates: dict[str, tuple[str, ...]] = field(default_factory=dict)
    vehicle_space_m: float = 7.5
    saturation_veh_s_per_lane: float = 0.5
    source: str = ""
    crossings: tuple[MapCrossing, ...] = ()

    def __post_init__(self) -> None:
        """Reject links and gates that refer to nodes the map does not have."""
        ids = [node.id for node in self.nodes]
        if len(set(ids)) < len(ids):
            raise ValueError("Map nodes need unique identifiers")
        known = set(ids)
        pairs = [(link.source, link.target) for link in self.links]
        if len(set(pairs)) < len(pairs):
            raise ValueError("Two links of the map join the same two nodes in the same direction")
        for link in self.links:
            if link.source not in known or link.target not in known:
                raise ValueError(f"Link {link.source}>{link.target} uses an unknown node")
            if link.source.startswith(TERMINAL_PREFIX) and link.target.startswith(TERMINAL_PREFIX):
                raise ValueError(f"Link {link.source}>{link.target} joins two terminals")
        for gate, terminals in self.gates.items():
            if gate in SIDES:
                raise ValueError(f"Gate {gate!r} would be mistaken for a side of the grid")
            for terminal in terminals:
                if terminal not in known or not terminal.startswith(TERMINAL_PREFIX):
                    raise ValueError(f"Gate {gate!r} names {terminal!r}, which is not a terminal")
        if self.vehicle_space_m <= 0 or self.saturation_veh_s_per_lane <= 0:
            raise ValueError("Vehicle space and saturation flow must be positive")

    @classmethod
    def from_file(cls, path: Path) -> "MapConfig":
        """Read a map from a JSON file.

        Args:
            path: The file, with ``name``, ``nodes``, ``links`` and ``gates``.

        Returns:
            The map.

        Raises:
            ValueError: If a field is missing, unknown or inconsistent.
        """
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        try:
            return cls(
                name=data["name"],
                nodes=tuple(MapNode(**node) for node in data["nodes"]),
                links=tuple(MapLink(**link) for link in data["links"]),
                gates={gate: tuple(terminals) for gate, terminals in data.get("gates", {}).items()},
                vehicle_space_m=data.get("vehicle_space_m", 7.5),
                saturation_veh_s_per_lane=data.get("saturation_veh_s_per_lane", 0.5),
                source=data.get("source", ""),
                crossings=tuple(
                    MapCrossing(
                        id=item["id"], link=item["link"], at_m=item["at_m"],
                        x=item["x"], y=item["y"], name=item.get("name", ""),
                        button=item.get("kind", "button") == "button",
                    )
                    for item in data.get("crossings", [])
                    if "link" in item
                ),
            )
        except (KeyError, TypeError) as exc:
            raise ValueError(f"Invalid map {path}: {exc}") from exc

    def with_crossings(self) -> "MapConfig":
        """Return the map with each pedestrian crossing as a signalised node.

        The crossing splits its link, and the link the other way if there is
        one, in two. At the crossing, both directions of traffic are in the
        ``NS`` group, so ``EW`` serves no vehicle: it is the pedestrians' phase.
        Crossings too close to a junction, or a second crossing on the same
        link, are left out.

        Returns:
            A new map; this one is unchanged.
        """
        links = {(link.source, link.target): link for link in self.links}
        nodes = list(self.nodes)
        used: set[tuple[str, str]] = set()
        for crossing in self.crossings:
            source, target = crossing.link.split(">")
            road = links.get((source, target))
            if road is None or (source, target) in used:
                continue
            if not CROSSING_END_MARGIN_M <= crossing.at_m <= road.length_m - CROSSING_END_MARGIN_M:
                continue
            nodes.append(MapNode(crossing.id, crossing.x, crossing.y, crossing.name, kind="crossing"))
            for (a, b), at in (((source, target), crossing.at_m),
                               ((target, source), None)):
                old = links.pop((a, b), None)
                if old is None:
                    continue
                at = at if at is not None else old.length_m - crossing.at_m
                at = min(max(at, 1.0), old.length_m - 1.0)
                links[(a, crossing.id)] = dataclasses.replace(old, target=crossing.id, axis="NS", length_m=at)
                links[(crossing.id, b)] = dataclasses.replace(old, source=crossing.id, length_m=old.length_m - at)
                used.add((a, b))
        return dataclasses.replace(self, nodes=tuple(nodes), links=tuple(links.values()), crossings=())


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
    """Road network with its topology queries, built from a grid or a map.

    Attributes:
        config: Parameters the network was built from.
        intersections: Identifiers of the signalised nodes.
        links: Every link, by identifier.
        in_links: Links entering each node.
        out_links: Links leaving each node.
        positions: Where each node is drawn: grid columns and rows, or metres
            on a map, with ``y`` growing southwards.
        crossings: Signalised nodes that are pedestrian crossings, whose
            ``EW`` phase serves only pedestrians. Empty on the grid.
    """

    def __init__(self, config: "GridConfig | MapConfig") -> None:
        """Build the network.

        Args:
            config: Size of the grid and link parameters, or a map.
        """
        self.config = config
        self.links: dict[str, Link] = {}
        self.in_links: dict[str, list[Link]] = {}
        self.out_links: dict[str, list[Link]] = {}
        self.positions: dict[str, tuple[float, float]] = {}
        self._terminals: dict[str, tuple[str, ...]] = {}
        self._distances: dict[str, dict[str, int]] = {}
        self._times: dict[str, dict[str, int]] = {}
        self.crossings: frozenset[str] = frozenset()
        if isinstance(config, MapConfig):
            self.crossings = frozenset(node.id for node in config.nodes if node.kind == "crossing")
            self.intersections: tuple[str, ...] = tuple(
                node.id for node in config.nodes if not self.is_terminal(node.id)
            )
            self._build_map(config)
        else:
            self.intersections = tuple(
                self._intersection(row, col)
                for row in range(config.rows)
                for col in range(config.cols)
            )
            self._build()

    @property
    def is_map(self) -> bool:
        """Whether the network is a map of real streets rather than a grid."""
        return isinstance(self.config, MapConfig)

    @property
    def gates(self) -> tuple[str, ...]:
        """Names of the groups of terminals: the sides of a grid, or a map's gates."""
        return tuple(self._terminals)

    @staticmethod
    def _intersection(row: int, col: int) -> str:
        return f"I_{row}_{col}"

    def _build(self) -> None:
        config = self.config
        for row in range(config.rows):
            for col in range(config.cols):
                here = self._intersection(row, col)
                self.positions[here] = (col, row)
                if col + 1 < config.cols:
                    self._add_road(here, self._intersection(row, col + 1), "EW")
                if row + 1 < config.rows:
                    self._add_road(here, self._intersection(row + 1, col), "NS")

        self._add_terminals(
            "north", config.cols, lambda i: self._intersection(0, i), "NS",
            lambda i: (i, -1),
        )
        self._add_terminals(
            "south", config.cols, lambda i: self._intersection(config.rows - 1, i), "NS",
            lambda i: (i, config.rows),
        )
        self._add_terminals(
            "west", config.rows, lambda i: self._intersection(i, 0), "EW",
            lambda i: (-1, i),
        )
        self._add_terminals(
            "east", config.rows, lambda i: self._intersection(i, config.cols - 1), "EW",
            lambda i: (config.cols, i),
        )

    def _add_terminals(self, side: Side, count: int, neighbour, axis: Axis, position) -> None:
        terminals = []
        for index in range(count):
            terminal = f"T_{side}_{index}"
            terminals.append(terminal)
            self.positions[terminal] = position(index)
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
        self._register(link)

    def _register(self, link: Link) -> None:
        self.links[link.id] = link
        self.out_links.setdefault(link.source, []).append(link)
        self.in_links.setdefault(link.target, []).append(link)

    def _build_map(self, config: "MapConfig") -> None:
        for node in config.nodes:
            self.positions[node.id] = (node.x, node.y)
            self.in_links.setdefault(node.id, [])
            self.out_links.setdefault(node.id, [])
        for road in config.links:
            speed_m_s = road.speed_kmh / 3.6
            self._register(
                Link(
                    id=f"{road.source}>{road.target}",
                    source=road.source,
                    target=road.target,
                    axis=road.axis,
                    free_flow_s=max(1, round(road.length_m / speed_m_s)),
                    capacity=max(1, math.floor(road.length_m * road.lanes / config.vehicle_space_m)),
                    saturation_veh_s=road.lanes * config.saturation_veh_s_per_lane,
                )
            )
        for node in self.intersections:
            if not self.in_links[node] or not self.out_links[node]:
                raise ValueError(f"Intersection {node} needs links in and out")
        self._terminals = dict(config.gates)

    def terminals(self, side: str) -> tuple[str, ...]:
        """Return the terminals of a gate: one side of the grid, or a named gate of a map.

        Args:
            side: Side of the grid, or name of a gate.

        Returns:
            Terminal identifiers, in order along that side or as the map lists them.
        """
        return self._terminals[side]

    def is_terminal(self, node: str) -> bool:
        """Return whether a node is a terminal rather than an intersection."""
        return node.startswith(TERMINAL_PREFIX)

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

    def _times_to(
        self,
        destination: str,
        avoid: frozenset[str] = frozenset(),
        origin: str | None = None,
    ) -> dict[str, int]:
        """Free-flow seconds from every node that can reach a destination.

        Args:
            destination: Node to reach.
            avoid: Links that may not be used.
            origin: If given, routes may not pass through any terminal but
                this one: leaving the network and coming back is not a route.

        Returns:
            Seconds to the destination, by node.
        """
        times = {destination: 0}
        pending = [(0, destination)]
        while pending:
            time, node = heapq.heappop(pending)
            if time > times[node]:
                continue
            for link in self.in_links.get(node, []):
                if link.id in avoid:
                    continue
                if origin is not None and self.is_terminal(link.source) and link.source != origin:
                    continue
                arrival = time + link.free_flow_s
                if arrival < times.get(link.source, math.inf):
                    times[link.source] = arrival
                    heapq.heappush(pending, (arrival, link.source))
        return times

    def _cached_times_to(self, destination: str) -> dict[str, int]:
        if destination not in self._times:
            self._times[destination] = self._times_to(destination)
        return self._times[destination]

    def hops(self, origin: str, destination: str) -> int:
        """Return the number of links on a route with the fewest links between two nodes."""
        return self._distances_to(destination)[origin]

    def travel_s(self, origin: str, destination: str) -> int:
        """Return the free-flow seconds of a fastest route between two nodes.

        On the grid every link takes as long, so this is the number of links
        times the time of one.
        """
        return self._cached_times_to(destination)[origin]

    def can_reach(self, origin: str, destination: str) -> bool:
        """Return whether some route leads from one node to another.

        On the grid every node reaches every other. On a map one-way streets
        can leave a terminal with no way to some others.
        """
        return origin in self._cached_times_to(destination)

    def route(
        self, origin: str, destination: str, rng: random.Random
    ) -> tuple[str, ...]:
        """Draw a fastest route between two nodes.

        The route is the one with the shortest free-flow time. On the grid all
        links take as long, so it is the one with the fewest links. Ties are
        broken at random at each node.

        Args:
            origin: Node where the route starts.
            destination: Node where the route ends.
            rng: Source of randomness for breaking ties.

        Returns:
            Identifiers of the links to traverse, in order.
        """
        return self._follow(origin, destination, self._cached_times_to(destination), frozenset(), rng)

    def route_avoiding(
        self,
        origin: str,
        destination: str,
        avoid: frozenset[str],
        rng: random.Random,
    ) -> tuple[str, ...] | None:
        """Draw a fastest route between two nodes that avoids some links.

        Args:
            origin: Node where the route starts.
            destination: Node where the route ends.
            avoid: Links the route must not use.
            rng: Source of randomness for breaking ties.

        Returns:
            Identifiers of the links to traverse, or None if every route to the
            destination uses an avoided link.
        """
        times = self._times_to(destination, avoid, origin)
        if origin not in times:
            return None
        return self._follow(origin, destination, times, avoid, rng)

    def _follow(
        self,
        origin: str,
        destination: str,
        times: dict[str, int],
        avoid: frozenset[str],
        rng: random.Random,
    ) -> tuple[str, ...]:
        route = []
        node = origin
        while node != destination:
            options = [
                link
                for link in self.out_links[node]
                if link.id not in avoid
                and times.get(link.target, math.inf) + link.free_flow_s == times[node]
            ]
            link = rng.choice(options)
            route.append(link.id)
            node = link.target
        return tuple(route)

    def free_flow_time(self, route: tuple[str, ...]) -> int:
        """Return the seconds a route takes without queuing or red lights."""
        return sum(self.links[link_id].free_flow_s for link_id in route)
