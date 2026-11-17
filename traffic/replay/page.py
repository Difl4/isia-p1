"""Turn the event logs of runs into a self-contained page that replays them.

The page shows the grid second by second: how full each link is and how long
its queue, the phase of every signal, incidents from the moment they start to
the moment the link is clear, the reports and confirmations, the tow trucks on
their way, the emergency vehicles and their green corridors, the route advice
taken and the controllers that fail. With two runs, it plays them side by side
on the same clock, for instance the tuned fixed plan against the full system
with the same seed.

Everything comes from the event log, like the metrics. Nothing is simulated
again. Only the trip of each tow truck is rebuilt: the units travel at free
flow along a shortest route, so the arrival is the clearance minus the work,
and the departure is the arrival minus the travel time.

Usage::

    python -m traffic.replay results/incident/fixed_plan_tuned/seed_1 \\
        results/incident/agents_system/seed_1 -o replay.html
"""

import argparse
import json
import random
from collections import defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from traffic.policies.incidents import travel_time_s
from traffic.sim.network import RoadNetwork
from traffic.sim.scenario import Scenario, load_scenario

SCENARIOS = Path(__file__).resolve().parents[2] / "scenarios"
TEMPLATE = Path(__file__).resolve().parent / "template.html"
DATA_MARKER = "/*__REPLAY_DATA__*/null"

#: Seconds per bucket of the message counts.
MESSAGE_BUCKET_S = 10

#: Message schemas grouped by what they serve, for the message chart.
MESSAGE_GROUPS = {
    "signals": (
        "ReadingSubscription",
        "SubscriptionAgreed",
        "SubscriptionRefused",
        "SensorReading",
        "SubscriptionFailed",
        "SubscriptionCancel",
        "SubscriptionCancelled",
        "NeighbourState",
    ),
    "incidents": (
        "IncidentReport",
        "IncidentConfirmed",
        "IncidentCleared",
        "CallForProposals",
        "Proposal",
        "ProposalDeclined",
        "ProposalAccepted",
        "ProposalRejected",
        "TaskDone",
        "TaskFailed",
        "TaskCancel",
        "TaskCancelled",
    ),
    "emergency": (
        "CorridorRequest",
        "CorridorGranted",
        "CorridorRefused",
        "CorridorDone",
        "CorridorFailed",
        "CorridorCancel",
        "CorridorCancelled",
    ),
    "routes": ("VehicleApproaching", "RouteAdvice"),
}
_GROUP_OF = {schema: group for group, schemas in MESSAGE_GROUPS.items() for schema in schemas}

#: Schemas sent periodically between the same two agents. The page draws them
#: from runs of regular sends instead of one record per message, because they
#: are nearly all the messages of a run.
PERIODIC_SCHEMAS = frozenset({"SensorReading", "NeighbourState"})

#: Fields of a message's content that the page never shows.
_HIDDEN_CONTENT = frozenset({"msg_id", "sim_time"})

#: Delivery status of a message, as the page reads it.
DELIVERED, LOST, UNREACHABLE, UNMATCHED = 0, 1, 2, 3


#: Names shown for the policies written by ``run_baseline`` and ``run_agents``.
POLICY_LABELS = {
    "fixed_plan_equal": "Plano igual",
    "fixed_plan_tuned": "Plano afinado",
    "max_pressure_perfect": "Max-pressure, informação perfeita",
    "agents_maxpressure": "Max-pressure com agentes",
    "agents_fixed_tuned": "Plano afinado em agentes",
    "agents_system": "Sistema completo",
    "agents_system_strict": "Sistema, só fontes independentes",
    "agents_system_noverify": "Sistema sem verificação",
    "agents_system_nocorridor": "Sistema sem corredores",
    "agents_system_fcfs": "Sistema sem leilão de prioridade",
}


def policy_label(policy: str) -> str:
    """Name a policy for people, from the label its runner wrote.

    Args:
        policy: Label of the policy in ``run_started``, such as
            ``agents_system_compliance30``.

    Returns:
        A short name in Portuguese, or the label itself if it is unknown.
    """
    base, _, rest = policy.partition("_compliance")
    if rest:
        return f"{policy_label(base)}, adesão de {int(rest.split('_')[0])}%"
    base, _, rest = policy.partition("_share")
    if rest:
        return f"{policy_label(base)}, {int(rest.split('_')[0])}% ligados"
    return POLICY_LABELS.get(policy, policy)


def _short_name(jid: str) -> str:
    """Drop the seed prefix and the domain from a JID, as in ``s1_veh_12@localhost``."""
    name = jid.split("@")[0]
    prefix, _, rest = name.partition("_")
    return rest if prefix.startswith("s") and prefix[1:].isdigit() else name


def _iter_events(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as file:
        for line in file:
            yield json.loads(line)


def events_path(run: Path) -> Path:
    """Find the event log of a run, given its folder or the file itself.

    Args:
        run: A ``seed_<n>`` folder or an ``events.jsonl`` file.

    Returns:
        Path to the event log.

    Raises:
        FileNotFoundError: If there is no event log there.
    """
    path = run / "events.jsonl" if run.is_dir() else run
    if not path.is_file():
        raise FileNotFoundError(f"No event log at {path}")
    return path


def first_event(path: Path) -> dict:
    """Read the first event of a log, which says what the run was.

    Args:
        path: Event log.

    Returns:
        The ``run_started`` event.

    Raises:
        ValueError: If the log does not start with ``run_started``.
    """
    with path.open(encoding="utf-8") as file:
        event = json.loads(file.readline())
    if event.get("type") != "run_started":
        raise ValueError(f"{path} does not start with run_started")
    return event


#: Metres of a map that the page draws as one unit, the gap between two
#: intersections of the grid.
MAP_UNIT_M = 100.0


def network_data(scenario: Scenario, network: RoadNetwork) -> dict:
    """Describe the road network for the page.

    Args:
        scenario: Scenario of the runs.
        network: Its road network.

    Returns:
        For the grid: its size, link capacity, links as ``[id, source, target,
        axis]`` and the event zone. For a map: also where each node is drawn,
        in units of ``MAP_UNIT_M``, the area the intersections cover, and each
        link's capacity and free-flow time.
    """
    if not network.is_map:
        return {
            "rows": scenario.grid.rows,
            "cols": scenario.grid.cols,
            "capacity": scenario.grid.capacity,
            "free_flow_s": scenario.grid.free_flow_s,
            "links": [
                [link.id, link.source, link.target, link.axis]
                for link in network.links.values()
            ],
            "zone": sorted(scenario.event_zone),
        }
    positions = {
        node: [round(x / MAP_UNIT_M, 3), round(y / MAP_UNIT_M, 3)]
        for node, (x, y) in network.positions.items()
    }
    xs = [positions[node][0] for node in network.intersections]
    ys = [positions[node][1] for node in network.intersections]
    return {
        "map": scenario.grid.name,
        "source": scenario.grid.source,
        # Cars are drawn at the size a queue of one lane gives them on a link
        # of one unit, as on the grid.
        "capacity": round(0.66 * MAP_UNIT_M / scenario.grid.vehicle_space_m),
        "positions": positions,
        "intersections": list(network.intersections),
        "crossings": sorted(network.crossings),
        "extent": [min(xs), min(ys), max(xs), max(ys)],
        "links": [
            [link.id, link.source, link.target, link.axis, link.capacity, link.free_flow_s]
            for link in network.links.values()
        ],
        "zone": sorted(scenario.event_zone),
    }


def _unit_trips(
    scenario: Scenario,
    network: RoadNetwork,
    incidents: list[dict],
    reported_units: list[tuple[int, str]],
) -> list[dict]:
    """Rebuild the trip of the unit that cleared each incident.

    The unit is the one that reported the work done at the clearance, if the run
    had agents, and otherwise the one the central dispatcher would pick: the
    free unit nearest the incident. Units start at their depot and stay where
    their last job ended.
    """
    position = {unit.name: unit.depot for unit in scenario.units}
    free_at = {unit.name: 0 for unit in scenario.units}
    rng = random.Random(0)
    trips = []
    for incident in sorted(incidents, key=lambda item: item["start"]):
        cleared = incident.get("cleared")
        if cleared is None or not position:
            continue
        arrive = cleared - incident["work_s"]
        named = [
            unit for t, unit in reported_units if abs(t - cleared) <= 1 and unit in position
        ]
        if named:
            unit = named[0]
        else:
            candidates = [name for name in position if free_at[name] <= arrive]
            candidates = candidates or list(position)
            unit = min(
                candidates,
                key=lambda name: (
                    travel_time_s(network, position[name], incident["link"]),
                    name,
                ),
            )
        target = network.links[incident["link"]]
        route = list(network.route(position[unit], target.source, rng)) + [target.id]
        depart = arrive - travel_time_s(network, position[unit], incident["link"])
        trips.append(
            {"unit": unit, "route": route, "depart": depart, "arrive": arrive, "done": cleared}
        )
        position[unit] = target.target
        free_at[unit] = cleared
    return trips


def _regular_runs(times: list[int]) -> list[list[int]]:
    """Compress sorted send times into ``[start, step, count]`` runs.

    A sensor that reports every second for ten minutes becomes one run. A gap,
    such as a controller that fails and comes back, starts a new one.
    """
    runs: list[list[int]] = []
    for t in times:
        if runs:
            start, step, count = runs[-1]
            last = start + step * (count - 1)
            if count == 1 and t > last:
                runs[-1] = [start, t - start, 2]
                continue
            if t - last == step:
                runs[-1][2] += 1
                continue
        runs.append([t, 1, 1])
    return runs


class _Index:
    """Gives each distinct string a number, so the page data repeats numbers."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self._numbers: dict[str, int] = {}

    def __call__(self, item: str) -> int:
        number = self._numbers.get(item)
        if number is None:
            number = self._numbers[item] = len(self.items)
            self.items.append(item)
        return number


def _content(event: dict) -> dict | None:
    content = event.get("content")
    if not content:
        return None
    return {
        key: value
        for key, value in content.items()
        if key not in _HIDDEN_CONTENT and value is not None
    }


def extract_run(path: Path, scenario: Scenario, network: RoadNetwork) -> dict:
    """Read one event log and keep what the page needs.

    Args:
        path: Event log of the run.
        scenario: Scenario the run used.
        network: Its road network.

    Returns:
        The run, ready to be written as JSON. Frames hold one value per link,
        in the order of ``network_data``. On a map with pedestrian crossings
        they also hold ``waiting``, the pedestrians waiting at all crossings
        (counted by the snapshot, so also those still waiting at the end), and
        ``crossed``, those who have crossed so far.
    """
    link_index = {link_id: index for index, link_id in enumerate(network.links)}
    sensor_links = {
        f"sens_{link.source}_{link.target}".lower(): link.id for link in network.links.values()
    }
    run: dict = {
        "frames": {
            key: [] for key in ("t", "occupancy", "queue", "active", "finished", "delay")
        },
        "phases": defaultdict(list),
        "incidents": [],
        "reports": [],
        "confirmations": [],
        "resolutions": [],
        "emergencies": {},
        "corridors": [],
        "reroutes": [],
        "failures": [],
        "dispatches": [],
    }
    agents, schemas, performatives, threads = _Index(), _Index(), _Index(), _Index()
    # Occasional messages, one record each: [sent, delivered or -1, sender,
    # recipient, schema, performative, thread or -1, status, content].
    records: list[list] = []
    pending: dict[tuple, list[int]] = defaultdict(list)
    periodic: dict[tuple[int, int, int], dict[str, list[int]]] = defaultdict(
        lambda: {"sent": [], "latency": [], "lost": [], "dropped": []}
    )
    vehicles: dict[int, dict] = {}
    messages: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    lost: dict[int, int] = defaultdict(int)
    reported_units: list[tuple[int, str]] = []
    incidents_by_link: dict[str, dict] = {}
    # Each pedestrian as [arrived, crossed, crossing]; only maps with pedestrians have them.
    pedestrians: list[list] = []
    crossed = 0
    finished = 0
    delay_sum = 0.0
    measured = 0
    frames = run["frames"]
    for event in _iter_events(path):
        kind = event["type"]
        t = event["t"]
        if kind == "message_sent":
            schema = event.get("schema")
            bucket = t // MESSAGE_BUCKET_S
            sender = agents(_short_name(event["sender"]))
            recipient = agents(_short_name(event["to"]))
            if schema in PERIODIC_SCHEMAS:
                pair = periodic[(sender, recipient, schemas(schema))]
                pair["sent"].append(t)
                if event.get("lost"):
                    pair["lost"].append(t)
                else:
                    pair["latency"].append(event["deliver_at"] - t)
            else:
                thread = event.get("thread")
                key = (sender, recipient, schema, thread, event.get("deliver_at"))
                pending[key].append(len(records))
                records.append(
                    [
                        t,
                        -1 if event.get("lost") else event["deliver_at"],
                        sender,
                        recipient,
                        schemas(schema),
                        performatives(event.get("performative") or ""),
                        threads(thread) if thread else -1,
                        LOST if event.get("lost") else DELIVERED,
                        _content(event),
                    ]
                )
            messages[_GROUP_OF.get(schema, "other")][bucket] += 1
            if event.get("lost"):
                lost[bucket] += 1
            if schema == "IncidentReport":
                sender = _short_name(event["sender"])
                source = (
                    "sensor" if sender.startswith("sens_")
                    else "call" if sender == "hotline"
                    else "vehicle"
                )
                run["reports"].append(
                    {
                        "t": t,
                        "source": source,
                        "sender": sender,
                        "node": _short_name(event["to"]).removeprefix("ctrl_").upper(),
                        "link": sensor_links.get(sender),
                        "lost": bool(event.get("lost")),
                    }
                )
            elif schema == "ProposalAccepted":
                run["dispatches"].append(
                    {"t": t, "unit": _short_name(event["to"]).removeprefix("unit_")}
                )
        elif kind == "message_dropped":
            lost[t // MESSAGE_BUCKET_S] += 1
            sender = agents(_short_name(event["sender"]))
            recipient = agents(_short_name(event["to"]))
            schema = event.get("schema")
            status = UNREACHABLE if event.get("reason") == "unreachable" else UNMATCHED
            if schema in PERIODIC_SCHEMAS:
                periodic[(sender, recipient, schemas(schema))]["dropped"].append(t)
            else:
                waiting = pending.get((sender, recipient, schema, event.get("thread"), t))
                if waiting:
                    records[waiting.pop(0)][7] = status
        elif kind == "vehicle_spawned":
            vehicles[event["vehicle"]] = {
                "group": event.get("group"),
                "links": [],
                "times": [],
                "finish": None,
            }
        elif kind == "vehicle_entered":
            vehicle = vehicles.get(event["vehicle"])
            if vehicle is not None:
                vehicle["links"].append(link_index[event["link"]])
                vehicle["times"].append(t)
        elif kind == "snapshot":
            frames["t"].append(t)
            frames["occupancy"].append([0] * len(link_index))
            frames["queue"].append([0] * len(link_index))
            for link_id, value in event["occupancy"].items():
                frames["occupancy"][-1][link_index[link_id]] = value
            for link_id, value in event["queues"].items():
                frames["queue"][-1][link_index[link_id]] = value
            frames["active"].append(event["active"])
            frames["finished"].append(finished)
            frames["delay"].append(round(delay_sum / measured, 1) if measured else None)
            if "pedestrians" in event:  # only maps with crossings; the snapshot counts all who wait
                frames.setdefault("waiting", []).append(sum(event["pedestrians"].values()))
                frames.setdefault("crossed", []).append(crossed)
        elif kind == "vehicle_finished":
            finished += 1
            if event["vehicle"] in vehicles:
                vehicles[event["vehicle"]]["finish"] = t
            if event["depart_s"] >= scenario.warmup_s:
                measured += 1
                delay_sum += event["delay_s"]
        elif kind == "phase_changed":
            run["phases"][event["node"]].append([t, event["phase"]])
        elif kind == "pedestrians_crossed":
            pedestrians += [[t - wait, t, event["node"]] for wait in event["waits_s"]]
            crossed += len(event["waits_s"])
        elif kind == "incident_started":
            incident = {
                "link": event["link"],
                "start": t,
                "work_s": event["work_s"],
                "cleared": None,
            }
            incidents_by_link[event["link"]] = incident
            run["incidents"].append(incident)
        elif kind == "incident_cleared":
            incident = incidents_by_link.get(event["link"])
            if incident is not None:
                incident["cleared"] = t
        elif kind == "incident_confirmed":
            run["confirmations"].append(
                {
                    "t": t,
                    "node": event["node"],
                    "link": event["link"],
                    "id": event["incident_id"],
                    "sources": [_short_name(source) for source in event["sources"]],
                    "persistent": event.get("persistent", False),
                }
            )
        elif kind == "incident_resolved":
            run["resolutions"].append(
                {
                    "t": t,
                    "node": event["node"],
                    "link": event["link"],
                    "id": event["incident_id"],
                    "real": event["real"],
                }
            )
        elif kind == "unit_reported":
            if event["schema"] == "TaskDone":
                reported_units.append((t, event["unit"]))
        elif kind == "emergency_spawned":
            run["emergencies"][event["vehicle"]] = {
                "id": event["vehicle"],
                "origin": event["origin"],
                "destination": event["destination"],
                "depart": event["depart_s"],
                "urgency": event.get("urgency", 1),
                "crossings": [],
                "finish": None,
                "delay": None,
            }
        elif kind == "emergency_crossed":
            run["emergencies"][event["vehicle"]]["crossings"].append(
                [t, event["node"], event["waited_s"], event["on_red"]]
            )
        elif kind == "emergency_finished":
            vehicle = run["emergencies"][event["vehicle"]]
            vehicle["finish"] = t
            vehicle["delay"] = event["delay_s"]
        elif kind.startswith("corridor_"):
            run["corridors"].append(
                {
                    "t": t,
                    "kind": kind.removeprefix("corridor_"),
                    "node": event["node"],
                    "vehicle": event["vehicle"],
                    "eta": event.get("eta_s"),
                    "reason": event.get("reason"),
                    "order": event.get("order"),
                    "bids": event.get("bids"),
                    "prices": event.get("prices"),
                }
            )
        elif kind == "vehicle_rerouted":
            run["reroutes"].append([t, event["link"], event["extra_links"], event["vehicle"]])
        elif kind in ("controller_failed", "controller_recovered"):
            run["failures"].append([t, event["node"], kind == "controller_failed"])
        elif kind == "run_ended":
            run["ended"] = {"t": t, "spawned": event["spawned"], "finished": event["finished"]}

    if scenario.incidents and not messages:
        # Without agents, the references learn of each incident by phone.
        run["calls"] = [
            {
                "t": incident["start"] + scenario.conventional_response.report_after_s,
                "link": incident["link"],
            }
            for incident in run["incidents"]
        ]
    run["units"] = _unit_trips(scenario, network, run["incidents"], reported_units)
    used = [*lost, *(bucket for counts in messages.values() for bucket in counts)]
    buckets = max(used, default=-1) + 1
    run["messages"] = {
        "bucket_s": MESSAGE_BUCKET_S,
        "groups": {
            group: [counts.get(bucket, 0) for bucket in range(buckets)]
            for group, counts in messages.items()
        },
        "lost": [lost.get(b, 0) for b in range(buckets)],
    }
    groups = _Index()
    # Each vehicle as [id, group, finish or -1, links entered, times entered].
    # Logs from before ``vehicle_entered`` existed give no vehicles.
    run["vehicles"] = {
        "groups": groups.items,
        "list": [
            [
                vehicle_id,
                groups(vehicle["group"] or ""),
                -1 if vehicle["finish"] is None else vehicle["finish"],
                vehicle["links"],
                vehicle["times"],
            ]
            for vehicle_id, vehicle in sorted(vehicles.items())
            if vehicle["links"]
        ],
    }
    run["agents"] = agents.items
    run["conversation"] = {
        "schemas": schemas.items,
        "performatives": performatives.items,
        "threads": threads.items,
        "messages": records,
        # Periodic messages as [sender, recipient, schema, latency, runs of
        # [start, step, count], lost times, dropped times].
        "periodic": [
            [
                sender,
                recipient,
                schema,
                max(set(pair["latency"]), key=pair["latency"].count) if pair["latency"] else 1,
                _regular_runs(sorted(pair["sent"])),
                pair["lost"],
                pair["dropped"],
            ]
            for (sender, recipient, schema), pair in periodic.items()
        ],
    }
    run["phases"] = dict(run["phases"])
    run["emergencies"] = list(run["emergencies"].values())
    if pedestrians:
        run["pedestrians"] = sorted(pedestrians)
    return run


def build_replay(
    runs: Iterable[Path], scenario_path: Path | None = None, labels: Iterable[str] = ()
) -> dict:
    """Extract one or more runs of the same scenario.

    Args:
        runs: Run folders or event logs.
        scenario_path: Scenario file. If omitted, ``scenarios/<name>.json`` for
            the name in the first log.
        labels: Names to show for the runs, in order. Runs without one are
            named after their policy.

    Returns:
        The data the page reads.

    Raises:
        ValueError: If the runs come from different scenarios.
    """
    paths = [events_path(run) for run in runs]
    starts = [first_event(path) for path in paths]
    names = {start["scenario"] for start in starts}
    if len(names) != 1:
        raise ValueError(f"The runs come from different scenarios: {sorted(names)}")
    scenario = load_scenario(scenario_path or SCENARIOS / f"{starts[0]['scenario']}.json")
    network = RoadNetwork(scenario.grid)
    labels = list(labels)
    replay_runs = []
    for index, (path, start) in enumerate(zip(paths, starts)):
        run = extract_run(path, scenario, network)
        metrics_file = path.parent / "metrics.json"
        run["policy"] = start["policy"]
        run["seed"] = start["seed"]
        # The folder keeps options the log does not, as in agents_system_compliance30.
        folder = path.parent.parent.name
        configuration = folder if folder.startswith(start["policy"]) else start["policy"]
        run["label"] = labels[index] if index < len(labels) else policy_label(configuration)
        run["metrics"] = (
            json.loads(metrics_file.read_text(encoding="utf-8"))
            if metrics_file.is_file()
            else None
        )
        replay_runs.append(run)
    return {
        "scenario": {
            "name": scenario.name,
            "description": scenario.description,
            "duration_s": scenario.duration_s,
            "warmup_s": scenario.warmup_s,
            "snapshot_every_s": scenario.snapshot_every_s,
            "units": {unit.name: unit.depot for unit in scenario.units},
            "faulty_sensors": [sensor.link for sensor in scenario.sensors.faulty],
            "latency_s": scenario.network.latency_s,
        },
        "network": network_data(scenario, network),
        "runs": replay_runs,
    }


def render(replay: dict) -> str:
    """Put the replay data into the page.

    Args:
        replay: Output of ``build_replay``.

    Returns:
        The HTML of a page that needs no other file.
    """
    template = TEMPLATE.read_text(encoding="utf-8")
    data = json.dumps(replay, separators=(",", ":"), ensure_ascii=False)
    # A "</script>" inside the data would end the script element early.
    return template.replace(DATA_MARKER, data.replace("</", "<\\/"))


def main() -> None:
    """Write the replay page of the runs given on the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m traffic.replay", description=__doc__.splitlines()[0]
    )
    parser.add_argument(
        "runs", nargs="+", type=Path, help="run folders (seed_<n>) or event logs; at most 2"
    )
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("replay.html"), help="page to write"
    )
    parser.add_argument(
        "--scenario", type=Path, help="scenario file, if not scenarios/<name>.json"
    )
    parser.add_argument(
        "--label", action="append", default=[], help="name of a run, once per run"
    )
    args = parser.parse_args()
    if len(args.runs) > 2:
        parser.error("The page compares at most two runs")
    replay = build_replay(args.runs, args.scenario, args.label)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(replay), encoding="utf-8")
    size_mb = args.output.stat().st_size / 1e6
    names = " vs ".join(run["label"] for run in replay["runs"])
    print(f"{args.output} ({size_mb:.1f} MB): {names}")


if __name__ == "__main__":
    main()
