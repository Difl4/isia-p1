"""Performance metrics, computed only from the event log of a run.

Agents never see these values. Keeping the log as the single source means the
metrics and the visualisation cannot disagree about what happened.
"""

import json
import statistics
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import TextIO


class EventLog:
    """Writes events to a JSON Lines file. Use it as a context manager."""

    def __init__(self, path: Path) -> None:
        """Remember where to write.

        Args:
            path: File to create; missing parent directories are created too.
        """
        self._path = path
        self._file: TextIO | None = None

    def __enter__(self) -> "EventLog":
        """Open the file for writing."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self._path.open("w", encoding="utf-8")
        return self

    def __exit__(self, *exc_info) -> None:
        """Close the file."""
        self._file.close()

    def __call__(self, event: dict) -> None:
        """Write one event.

        Args:
            event: Event to write.
        """
        self._file.write(json.dumps(event, separators=(",", ":")) + "\n")


def read_events(path: Path) -> list[dict]:
    """Read the events from a JSON Lines file.

    Args:
        path: File to read.

    Returns:
        The events, in the order they were written.
    """
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[round(fraction * (len(ordered) - 1))]


def compute_metrics(
    events: Iterable[dict], warmup_s: int, zone: Iterable[str] = ()
) -> dict[str, float]:
    """Summarise a run, ignoring the warm-up, when the network is still filling.

    Travel times cover only vehicles that finished. ``unfinished`` must be read
    alongside them, because a heavily congested run can look fast if the slowest
    vehicles never arrive. ``longest_stall_s`` is the longest time with vehicles in
    the system and none finishing. A value far above the longest trip means
    gridlock, which the traffic model does not resolve by itself.

    The message counts cover the whole run, warm-up included, because the agents
    coordinate all the time. ``messages_per_vehicle`` divides them by every
    vehicle that took part, which gives the cost of the coordination.

    Runs with incidents also get ``mean_incident_s``, the mean time from each
    incident to the moment its link is clear, and ``uncleared_incidents``. Runs
    where agents confirm incidents also get ``mean_detection_s``, from each
    incident to its first confirmation, ``undetected_incidents`` and
    ``false_alarms``, the confirmations on a link with no incident.

    Runs with emergency vehicles also get their mean travel time and delay, the
    worst delay, the mean time each waited at red lights, the red lights each
    crossed against, and ``emergency_unfinished``. They also get
    ``weighted_emergency_delay_s``, the delays weighted by the urgency of each
    call, and ``mean_emergency_delay_u<level>_s`` for each urgency level.
    Emergency vehicles are not counted among the other vehicles, and their
    metrics cover the whole run, since each one matters. Runs where
    controllers grant corridors also get ``corridors_granted``,
    ``corridors_refused``, ``corridors_failed`` and ``corridor_auctions``, the
    priority auctions run between conflicting corridors.

    Runs with the city's incident manager also get ``manager_observations``,
    the questions it asked the controllers, ``manager_dismissals``, the
    incidents closed on its request because their link flowed again, ``manager_reallocations``, the units it
    decided to send first to another incident, and ``interventions_done`` and
    ``interventions_refused``, what the controllers did with its requests. Runs
    where units respond also get ``false_alarm_trips``, the trips that found
    nothing.

    Runs where vehicles change route also get ``rerouted_vehicles``, the
    vehicles that changed route at least once, ``reroutes`` and
    ``mean_detour_links``, the links each change added to the route.

    Runs with pedestrians also get ``pedestrians``, those who crossed after
    arriving past the warm-up, their ``mean_pedestrian_wait_s``,
    ``p95_pedestrian_wait_s`` and ``max_pedestrian_wait_s``, and
    ``button_presses``, the times someone found nobody waiting and pressed.

    Runs whose demand has groups, such as the traffic to an event and the rest,
    also get ``mean_delay_<group>_s`` for each group. If a zone is given, each
    group is split once more by the route each vehicle started with: through
    the zone (``mean_delay_<group>_in_zone_s``) or clear of it
    (``mean_delay_<group>_off_zone_s``). A detour does not move a vehicle
    from one side of the split to the other, so the split compares the same
    vehicles under every policy.

    Args:
        events: Events of the run, ending with a ``run_ended`` event.
        warmup_s: Vehicles departing before this second are not measured.
        zone: Intersections of the area of interest, such as the streets
            around an event.

    Returns:
        Metric values by name.
    """
    zone = frozenset(zone)
    measured: dict[int, str] = {}
    labels: dict[int, list[str]] = {}
    travel: list[float] = []
    delay: list[float] = []
    delay_by_side: dict[str, list[float]] = defaultdict(list)
    delay_by_label: dict[str, list[float]] = defaultdict(list)
    finished_after_warmup = 0
    total_queues: list[int] = []
    longest_link_queue = 0
    peak_backlog = 0
    end_s = None
    last_finish_s = 0
    longest_stall_s = 0
    vehicles = 0
    messages_sent = 0
    messages_lost = 0
    incident_started: dict[str, int] = {}
    incident_durations: list[int] = []
    awaiting_detection: dict[str, int] = {}
    undetected = 0
    detections: list[int] = []
    confirmations = 0
    false_alarms = 0
    emergencies_spawned = 0
    emergencies: list[dict] = []
    corridors: dict[str, int] = defaultdict(int)
    rerouted: set[int] = set()
    detours: list[int] = []
    manager: dict[str, int] = defaultdict(int)
    unit_reports: dict[str, int] = defaultdict(int)
    pedestrian_waits: list[int] = []
    button_presses = 0

    for event in events:
        kind = event["type"]
        if kind == "pedestrians_crossed":
            pedestrian_waits += [w for w in event["waits_s"] if event["t"] - w >= warmup_s]
        elif kind == "button_pressed":
            button_presses += 1
        elif kind == "emergency_spawned":
            emergencies_spawned += 1
        elif kind == "emergency_finished":
            emergencies.append(event)
        elif kind == "vehicle_rerouted":
            rerouted.add(event["vehicle"])
            detours.append(event["extra_links"])
        elif kind.startswith("corridor_"):
            corridors[kind.removeprefix("corridor_")] += 1
        elif kind == "incident_started":
            incident_started[event["link"]] = event["t"]
            awaiting_detection[event["link"]] = event["t"]
        elif kind == "incident_cleared":
            incident_durations.append(event["t"] - incident_started.pop(event["link"]))
            if awaiting_detection.pop(event["link"], None) is not None:
                undetected += 1
        elif kind == "incident_resolved" and event.get("dismissed"):
            manager["dismissed"] += 1
        elif kind == "incident_confirmed":
            confirmations += 1
            if event["link"] not in incident_started:
                false_alarms += 1
            elif event["link"] in awaiting_detection:
                detections.append(event["t"] - awaiting_detection.pop(event["link"]))
        elif kind == "manager_request":
            manager["requests"] += 1
            if event["action"] == "observe":
                manager["observations"] += 1
        elif kind == "manager_reasoning":
            if event["step"] == "adopt" and event["what"] == "reallocate":
                manager["reallocate"] += 1
        elif kind == "intervention":
            manager["done" if event["done"] else "refused"] += 1
        elif kind == "unit_reported":
            unit_reports[event["schema"]] += 1
        elif kind == "message_sent":
            messages_sent += 1
            messages_lost += bool(event.get("lost"))
        elif kind == "vehicle_spawned":
            vehicles += 1
            if event["depart_s"] >= warmup_s:
                measured[event["vehicle"]] = event["origin"].split("_")[1]
                if "group" in event:
                    labels[event["vehicle"]] = _labels(event, zone)
        elif kind == "vehicle_finished":
            longest_stall_s = max(longest_stall_s, event["t"] - last_finish_s)
            last_finish_s = event["t"]
            if event["t"] >= warmup_s:
                finished_after_warmup += 1
            side = measured.pop(event["vehicle"], None)
            if side is not None:
                travel.append(event["travel_s"])
                delay.append(event["delay_s"])
                delay_by_side[side].append(event["delay_s"])
                for label in labels.pop(event["vehicle"], ()):
                    delay_by_label[label].append(event["delay_s"])
        elif kind == "snapshot" and event["t"] >= warmup_s:
            queues = event["queues"].values()
            total_queues.append(sum(queues))
            longest_link_queue = max(longest_link_queue, *queues, 0)
            peak_backlog = max(peak_backlog, event["backlog"])
        elif kind == "run_ended":
            end_s = event["t"]
            if event.get("active", 0) > 0:
                longest_stall_s = max(longest_stall_s, end_s - last_finish_s)

    if end_s is None:
        raise ValueError("The event log has no run_ended event")
    if not travel:
        raise ValueError("No measured vehicle finished its trip")

    metrics = {
        "finished": len(travel),
        "unfinished": len(measured),
        "mean_travel_s": statistics.mean(travel),
        "p95_travel_s": _percentile(travel, 0.95),
        "mean_delay_s": statistics.mean(delay),
        "throughput_veh_h": finished_after_warmup * 3600 / (end_s - warmup_s),
        "mean_total_queue": statistics.mean(total_queues),
        "max_total_queue": max(total_queues),
        "longest_link_queue": longest_link_queue,
        "peak_backlog": peak_backlog,
        "longest_stall_s": longest_stall_s,
        "messages_sent": messages_sent,
        "messages_lost": messages_lost,
        "messages_per_vehicle": messages_sent / vehicles if vehicles else 0.0,
    }
    if incident_durations or incident_started:
        metrics["uncleared_incidents"] = len(incident_started)
        if incident_durations:
            metrics["mean_incident_s"] = statistics.mean(incident_durations)
    if confirmations:
        metrics["false_alarms"] = false_alarms
        metrics["undetected_incidents"] = undetected + len(awaiting_detection)
        if detections:
            metrics["mean_detection_s"] = statistics.mean(detections)
    if emergencies_spawned:
        metrics["emergency_unfinished"] = emergencies_spawned - len(emergencies)
        if emergencies:
            metrics["mean_emergency_travel_s"] = statistics.mean(
                e["travel_s"] for e in emergencies
            )
            metrics["mean_emergency_delay_s"] = statistics.mean(
                e["delay_s"] for e in emergencies
            )
            metrics["max_emergency_delay_s"] = max(e["delay_s"] for e in emergencies)
            metrics["mean_emergency_red_wait_s"] = statistics.mean(
                e["red_wait_s"] for e in emergencies
            )
            metrics["mean_emergency_red_crossings"] = statistics.mean(
                e["red_crossings"] for e in emergencies
            )
            # Weighting each delay by the urgency of the call is what the
            # priority auction tries to minimise. Old logs have no urgency.
            urgency = [e.get("urgency", 1) for e in emergencies]
            metrics["weighted_emergency_delay_s"] = sum(
                u * e["delay_s"] for u, e in zip(urgency, emergencies)
            ) / sum(urgency)
            for level in sorted(set(urgency)):
                metrics[f"mean_emergency_delay_u{level}_s"] = statistics.mean(
                    e["delay_s"] for u, e in zip(urgency, emergencies) if u == level
                )
    if pedestrian_waits or button_presses:
        metrics["pedestrians"] = len(pedestrian_waits)
        metrics["button_presses"] = button_presses
        if pedestrian_waits:
            metrics["mean_pedestrian_wait_s"] = statistics.mean(pedestrian_waits)
            metrics["p95_pedestrian_wait_s"] = _percentile(pedestrian_waits, 0.95)
            metrics["max_pedestrian_wait_s"] = max(pedestrian_waits)
    if unit_reports:
        metrics["false_alarm_trips"] = unit_reports["TaskFailed"]
    if manager:
        metrics["manager_observations"] = manager["observations"]
        metrics["manager_dismissals"] = manager["dismissed"]
        metrics["manager_reallocations"] = manager["reallocate"]
        metrics["interventions_done"] = manager["done"]
        metrics["interventions_refused"] = manager["refused"]
    if detours:
        metrics["rerouted_vehicles"] = len(rerouted)
        metrics["reroutes"] = len(detours)
        metrics["mean_detour_links"] = statistics.mean(detours)
    if corridors:
        for outcome in ("granted", "refused", "failed"):
            metrics[f"corridors_{outcome}"] = corridors[outcome]
        metrics["corridor_auctions"] = corridors["auction"]
    for side, values in sorted(delay_by_side.items()):
        metrics[f"mean_delay_from_{side}_s"] = statistics.mean(values)
    for label, values in sorted(delay_by_label.items()):
        metrics[f"mean_delay_{label}_s"] = statistics.mean(values)
    return metrics


def _labels(spawned: dict, zone: frozenset[str]) -> list[str]:
    """Names under which the delay of a vehicle is also reported.

    Args:
        spawned: The ``vehicle_spawned`` event of a vehicle with a group.
        zone: Intersections of the area of interest, possibly none.
    """
    group = spawned["group"]
    if not zone:
        return [group]
    crosses = any(link.split(">")[1] in zone for link in spawned["route"])
    return [group, f"{group}_{'in' if crosses else 'off'}_zone"]


def summarise(runs: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    """Combine the metrics of several runs of the same configuration.

    Args:
        runs: Metrics of each run.

    Returns:
        Mean and standard deviation of each metric present in every run.
    """
    names = set(runs[0]).intersection(*runs)
    return {
        name: {
            "mean": statistics.mean(run[name] for run in runs),
            "stdev": statistics.stdev(run[name] for run in runs)
            if len(runs) > 1
            else 0.0,
        }
        for name in sorted(names)
    }
