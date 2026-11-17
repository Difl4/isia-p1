"""Build a map of real streets (``MapConfig``) from an OpenStreetMap download.

The model only has signalised intersections and terminals, so the streets of
OpenStreetMap are contracted:

- each signalised intersection becomes one node, made of every road node of
  OpenStreetMap within ``JUNCTION_RADIUS_M`` of its traffic signals;
- each arm of an intersection is followed, along its street and in the
  direction traffic may drive, until it reaches another signalised
  intersection, which gives a link between the two;
- an arm that leaves the area, or a minor street that reaches no other signal,
  ends in a terminal, where vehicles enter and leave;
- at each intersection, the approaches are split into two phase groups by
  their direction: the main street in one, the streets that cross it in the
  other.

Pedestrian crossings with signals are not nodes yet: the map lists them with
the link they are on and how far along it they are.

Run it as ``python -m traffic.sim.osm <osm.json> <sites.json> -o <map.json>``.
The sites file lists the signalised places that were checked, with the
OpenStreetMap signal nodes of each and its kind (``junction``, ``button``,
``crossing`` or ``excluded``).
"""

import argparse
import json
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

#: Road nodes this close to a junction's signals belong to the junction.
JUNCTION_RADIUS_M = 30.0
#: A minor street that reaches no signal within this length ends in a terminal.
MINOR_STREET_M = 200.0
#: No link is followed further than this.
MAX_LINK_M = 1500.0
#: Two terminals of the same street this close together are one terminal.
TERMINAL_MERGE_M = 60.0

DRIVABLE = {
    "primary": 5, "primary_link": 5, "secondary": 4, "secondary_link": 4,
    "tertiary": 3, "tertiary_link": 3, "unclassified": 2, "residential": 1,
}
MINOR = 2
DEFAULT_SPEED_KMH = {5: 50.0, 4: 50.0, 3: 50.0, 2: 40.0, 1: 30.0}
OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"


@dataclass
class _Edge:
    """One directed step between two OpenStreetMap nodes of a drivable way."""

    a: int
    b: int
    length_m: float
    name: str
    rank: int
    lanes: int
    speed_kmh: float


@dataclass
class _Arm:
    """Where a walk from or to a junction ended, and what it went through."""

    end: str  # model node: a junction or a terminal
    length_m: float
    name: str
    rank: int
    lanes: int
    speed_kmh: float
    path: list[int] = field(default_factory=list)  # OSM nodes, in driving order


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    words = [w for w in re.split(r"[^A-Za-z0-9]+", text.lower()) if w]
    stop = {"rua", "de", "do", "da", "dos", "das", "avenida", "praca", "largo", "via", "e"}
    kept = [w for w in words if w not in stop] or words or ["rua"]
    return "_".join(kept)[:24]


def _lanes(tags: dict, forward: bool) -> int:
    key = "lanes:forward" if forward else "lanes:backward"
    if key in tags:
        try:
            return max(1, int(tags[key]))
        except ValueError:
            pass
    try:
        total = int(tags.get("lanes", "0"))
    except ValueError:
        total = 0
    if total <= 0:
        return 1
    oneway = tags.get("oneway") in ("yes", "-1") or tags.get("junction") == "roundabout"
    return total if oneway else max(1, total // 2)


def _speed(tags: dict, rank: int) -> float:
    try:
        return float(tags["maxspeed"].split()[0])
    except (KeyError, ValueError, IndexError):
        return DEFAULT_SPEED_KMH[rank]


class OsmArea:
    """The drivable streets of an OpenStreetMap download, in metres.

    Attributes:
        south, west, north, east: Bounds of the study area.
    """

    def __init__(self, data: dict, bounds: tuple[float, float, float, float]) -> None:
        """Read the download.

        Args:
            data: Overpass JSON with ways (with their node lists) and nodes.
            bounds: South, west, north and east of the study area.
        """
        self.south, self.west, self.north, self.east = bounds
        self._k = math.cos(math.radians((self.south + self.north) / 2))
        self.coords: dict[int, tuple[float, float]] = {}
        self.inside: dict[int, bool] = {}
        self.tags: dict[int, dict] = {}
        for element in data["elements"]:
            if element["type"] == "node":
                self.coords[element["id"]] = self.xy(element["lat"], element["lon"])
                self.inside[element["id"]] = (
                    self.south <= element["lat"] <= self.north
                    and self.west <= element["lon"] <= self.east
                )
                if element.get("tags"):
                    self.tags[element["id"]] = element["tags"]
        self.out_edges: dict[int, list[_Edge]] = defaultdict(list)
        self.in_edges: dict[int, list[_Edge]] = defaultdict(list)
        for element in data["elements"]:
            if element["type"] != "way":
                continue
            tags = element.get("tags", {})
            rank = DRIVABLE.get(tags.get("highway", ""))
            if rank is None or tags.get("access") in ("no", "private"):
                continue
            nodes = [n for n in element["nodes"] if n in self.coords]
            name = tags.get("name", "")
            oneway = tags.get("oneway")
            forward_ok = oneway != "-1"
            backward_ok = oneway not in ("yes", "-1") and tags.get("junction") != "roundabout"
            if oneway == "-1":
                backward_ok = True
            for a, b in zip(nodes, nodes[1:]):
                length = self.distance(a, b)
                if forward_ok:
                    self._add(_Edge(a, b, length, name, rank, _lanes(tags, True), _speed(tags, rank)))
                if backward_ok:
                    self._add(_Edge(b, a, length, name, rank, _lanes(tags, False), _speed(tags, rank)))

    def _add(self, edge: _Edge) -> None:
        self.out_edges[edge.a].append(edge)
        self.in_edges[edge.b].append(edge)

    def xy(self, lat: float, lon: float) -> tuple[float, float]:
        """Metres east and south of the north-west corner of the area."""
        return (lon - self.west) * 111320 * self._k, (self.north - lat) * 111320

    def distance(self, a: int, b: int) -> float:
        """Metres between two nodes."""
        (xa, ya), (xb, yb) = self.coords[a], self.coords[b]
        return math.hypot(xb - xa, yb - ya)

    def bearing(self, a: int, b: int) -> float:
        """Direction from one node to another, in degrees clockwise from north."""
        (xa, ya), (xb, yb) = self.coords[a], self.coords[b]
        return math.degrees(math.atan2(xb - xa, ya - yb)) % 360

    def is_road(self, node: int) -> bool:
        """Whether a node is on a drivable way."""
        return bool(self.out_edges.get(node) or self.in_edges.get(node))


@dataclass
class Site:
    """A signalised place that was checked on the ground.

    Attributes:
        id: Identifier, such as ``J04``.
        kind: ``junction``, ``button``, ``crossing`` or ``excluded``.
        names: Streets that meet there.
        signals: OpenStreetMap nodes of its traffic signals.
    """

    id: str
    kind: str
    names: list[str]
    signals: list[int]


class MapBuilder:
    """Contracts an ``OsmArea`` to the junctions of the model."""

    def __init__(self, area: OsmArea, sites: list[Site]) -> None:
        """Assign the road nodes to the junctions.

        Args:
            area: The streets.
            sites: The checked signalised places; only junctions become nodes.
        """
        self.area = area
        self.junctions = [s for s in sites if s.kind == "junction"]
        self.crossings = [s for s in sites if s.kind in ("button", "crossing")]
        self.member: dict[int, str] = {}
        for site in self.junctions:
            signals = [n for n in site.signals if n in area.coords]
            if not signals:
                raise ValueError(f"{site.id} has none of its signals in the download")
            for node in area.coords:
                if not area.is_road(node):
                    continue
                near = min(area.distance(node, s) for s in signals)
                if near <= JUNCTION_RADIUS_M and self.member.get(node, site.id) == site.id:
                    self.member[node] = site.id
        # The signals stand at the stop lines, so their centre is where a link
        # into the junction ends and a link out of it starts.
        self.centre: dict[str, tuple[float, float]] = {}
        for site in self.junctions:
            signals = [area.coords[n] for n in site.signals if n in area.coords]
            self.centre[site.id] = (
                sum(x for x, _ in signals) / len(signals),
                sum(y for _, y in signals) / len(signals),
            )
        self.terminals: list[dict] = []
        self.links: dict[tuple[str, str], dict] = {}

    # -- walking along the streets -------------------------------------------

    def _walk(self, start: _Edge, forward: bool, origin: str) -> _Arm | None:
        """Follow a street from a junction until a junction or a terminal.

        Args:
            start: First edge, leaving the junction (forward) or entering it
                (backward, walked against the traffic).
            forward: Whether to walk with the traffic.
            origin: The junction the walk starts from.
        """
        area = self.area
        edge = start
        length = 0.0
        path = [edge.a, edge.b] if forward else [edge.b, edge.a]
        lanes, speed, rank, name = edge.lanes, edge.speed_kmh, edge.rank, edge.name
        seen = set(path)
        while True:
            length += edge.length_m
            lanes = min(lanes, edge.lanes)
            speed = min(speed, edge.speed_kmh)
            rank = max(rank, edge.rank)
            node = edge.b if forward else edge.a
            owner = self.member.get(node)
            if owner is not None and owner != origin:
                return _Arm(owner, length, name, rank, lanes, speed, path)
            if owner == origin:
                return None  # back into the junction it left: an internal loop
            if not area.inside.get(node, False) or length > MAX_LINK_M:
                return self._terminal_arm(node, length, name, rank, lanes, speed, path)
            if rank <= MINOR and length > MINOR_STREET_M:
                return self._terminal_arm(node, length, name, rank, lanes, speed, path)
            previous = edge.a if forward else edge.b
            options = [
                e for e in (area.out_edges[node] if forward else area.in_edges[node])
                if (e.b if forward else e.a) != previous and (e.b if forward else e.a) not in seen
            ]
            same = [e for e in options if e.name and e.name == name]
            if len(same) == 1:
                edge = same[0]
            elif len(options) == 1:
                edge = options[0]
            elif not options:
                return self._terminal_arm(node, length, name, rank, lanes, speed, path)
            else:
                # An unsignalised junction where the street does not simply go on:
                # keep going only on a straight continuation of the same rank.
                heading = area.bearing(*(path[-2:] if forward else path[-2:]))
                def turn(e: _Edge) -> float:
                    nxt = e.b if forward else e.a
                    diff = abs((area.bearing(node, nxt) - heading + 180) % 360 - 180)
                    return diff
                straight = [e for e in options if turn(e) < 30 and e.rank >= rank]
                if len(straight) != 1:
                    return self._terminal_arm(node, length, name, rank, lanes, speed, path)
                edge = straight[0]
            nxt = edge.b if forward else edge.a
            path.append(nxt)
            seen.add(nxt)
            if not name and edge.name:
                name = edge.name

    def _terminal_arm(self, node, length, name, rank, lanes, speed, path) -> _Arm:
        return _Arm(self._terminal_at(node, name, rank), length, name, rank, lanes, speed, path)

    def _terminal_at(self, node: int, name: str, rank: int) -> str:
        x, y = self.area.coords[node]
        for terminal in self.terminals:
            if terminal["street"] == name and math.hypot(terminal["x"] - x, terminal["y"] - y) <= TERMINAL_MERGE_M:
                return terminal["id"]
        base = "T_" + _slug(name or "sem_nome")
        same = sum(1 for t in self.terminals if t["id"].rsplit("_", 1)[0] == base or t["id"] == base)
        terminal_id = base if same == 0 else f"{base}_{same + 1}"
        while any(t["id"] == terminal_id for t in self.terminals):
            same += 1
            terminal_id = f"{base}_{same + 1}"
        self.terminals.append({"id": terminal_id, "x": x, "y": y, "street": name, "rank": rank,
                               "boundary": not self.area.inside.get(node, False)})
        return terminal_id

    # -- building -------------------------------------------------------------

    def build(self, name: str) -> dict:
        """Find every link and phase group, and return the map as JSON data.

        Args:
            name: Short name of the area.
        """
        area = self.area
        nodes_of = defaultdict(list)
        for node, owner in self.member.items():
            nodes_of[owner].append(node)
        for site in self.junctions:
            members = set(nodes_of[site.id])
            for node in members:
                for edge in area.out_edges[node]:
                    if edge.b not in members:
                        arm = self._walk(edge, True, site.id)
                        if arm is not None:
                            self._keep(site.id, arm.end, arm, forward=True)
                for edge in area.in_edges[node]:
                    if edge.a not in members:
                        arm = self._walk(edge, False, site.id)
                        if arm is not None:
                            self._keep(arm.end, site.id, arm, forward=False)
        self._assign_axes()
        nodes = []
        for site in self.junctions:
            members = nodes_of[site.id]
            x, y = self.centre[site.id]
            nodes.append({"id": site.id, "x": round(x, 1), "y": round(y, 1),
                          "name": " × ".join(site.names)})
        used = {l["source"] for l in self.links.values()} | {l["target"] for l in self.links.values()}
        for terminal in self.terminals:
            if terminal["id"] in used:
                nodes.append({"id": terminal["id"], "x": round(terminal["x"], 1),
                              "y": round(terminal["y"], 1), "name": terminal["street"]})
        links = [
            {key: value for key, value in link.items() if not key.startswith("_")}
            for link in sorted(self.links.values(), key=lambda l: (l["source"], l["target"]))
        ]
        return {
            "name": name,
            "source": OSM_ATTRIBUTION,
            "nodes": nodes,
            "links": links,
            "gates": self._gates(used),
            "crossings": self._crossings(),
        }

    def _keep(self, source: str, target: str, arm: _Arm, forward: bool) -> None:
        if source == target:
            return
        key = (source, target)
        old = self.links.get(key)
        path = arm.path if forward else list(reversed(arm.path))
        length = arm.length_m
        if source in self.centre:
            length += math.dist(self.centre[source], self.area.coords[path[0]])
        if target in self.centre:
            length += math.dist(self.area.coords[path[-1]], self.centre[target])
        if old is not None and old["length_m"] <= round(length, 1):
            return
        self.links[key] = {
            "source": source, "target": target, "axis": "NS",
            "length_m": round(length, 1), "lanes": arm.lanes,
            "speed_kmh": arm.speed_kmh, "name": arm.name,
            "_rank": arm.rank, "_path": path,
        }

    def _assign_axes(self) -> None:
        """Split the approaches of each junction into two phase groups.

        The main approach (highest rank, then longest) sets the reference
        direction. Approaches within 45 degrees of it, either way, share its
        group (``NS``); those that cross it get the other (``EW``).
        """
        area = self.area
        entering = defaultdict(list)
        for link in self.links.values():
            if not link["target"].startswith("T_"):
                entering[link["target"]].append(link)
        for links in entering.values():
            def arrival(link):
                path = link["_path"]
                return area.bearing(path[-2], path[-1]) if len(path) >= 2 else 0.0
            main = max(links, key=lambda l: (l["_rank"], l["length_m"]))
            reference = arrival(main) % 180
            for link in links:
                diff = abs((arrival(link) % 180) - reference)
                diff = min(diff, 180 - diff)
                link["axis"] = "NS" if diff <= 45 else "EW"
        for link in self.links.values():
            if link["target"].startswith("T_"):
                link["axis"] = "NS"

    def _gates(self, used: set[str]) -> dict[str, list[str]]:
        """Group the terminals: main streets by compass sector, minor ones apart."""
        xs = [t["x"] for t in self.terminals]
        ys = [t["y"] for t in self.terminals]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        gates: dict[str, list[str]] = defaultdict(list)
        for terminal in self.terminals:
            if terminal["id"] not in used:
                continue
            if terminal["rank"] <= MINOR:
                gates["local"].append(terminal["id"])
                continue
            angle = math.degrees(math.atan2(terminal["x"] - cx, cy - terminal["y"])) % 360
            sector = ("norte", "nascente", "sul", "poente")[int(((angle + 45) % 360) // 90)]
            gates[sector].append(terminal["id"])
        return {gate: sorted(ids) for gate, ids in sorted(gates.items())}

    def _crossings(self) -> list[dict]:
        """Place each signalised pedestrian crossing on the link it is on."""
        area = self.area
        placed = []
        for site in self.crossings:
            signals = [n for n in site.signals if n in area.coords]
            best = None
            for link in self.links.values():
                path = link["_path"]
                along = 0.0
                for a, b in zip(path, path[1:]):
                    for s in signals:
                        if s in (a, b):
                            at = along + (area.distance(a, b) if s == b else 0.0)
                            if best is None or at < best[2]:
                                best = (link["source"], link["target"], at)
                    along += area.distance(a, b)
            x = sum(area.coords[s][0] for s in signals) / len(signals)
            y = sum(area.coords[s][1] for s in signals) / len(signals)
            entry = {"id": site.id, "kind": site.kind, "x": round(x, 1), "y": round(y, 1),
                     "name": " × ".join(site.names)}
            if best is not None:
                entry.update(link=f"{best[0]}>{best[1]}", at_m=round(best[2], 1))
            placed.append(entry)
        return placed


def main() -> None:
    """Command line: build a map file from a download and a list of sites."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("osm", type=Path, help="Overpass JSON with the ways and nodes of the area")
    parser.add_argument("sites", type=Path, help="JSON with the checked signalised places")
    parser.add_argument("-o", "--output", type=Path, required=True, help="map file to write")
    args = parser.parse_args()
    sites_data = json.loads(args.sites.read_text(encoding="utf-8"))
    area = OsmArea(json.loads(args.osm.read_text(encoding="utf-8")), tuple(sites_data["bounds"]))
    sites = [Site(s["id"], s["kind"], s["names"], s["signals"]) for s in sites_data["sites"]]
    built = MapBuilder(area, sites).build(sites_data["name"])
    args.output.write_text(json.dumps(built, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    kinds = defaultdict(int)
    for node in built["nodes"]:
        kinds["terminals" if node["id"].startswith("T_") else "junctions"] += 1
    print(f"{args.output}: {kinds['junctions']} junctions, {kinds['terminals']} terminals, "
          f"{len(built['links'])} links, {len(built['crossings'])} crossings, gates {sorted(built['gates'])}")


if __name__ == "__main__":
    main()
