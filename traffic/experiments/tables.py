"""Run every experiment reported in ``docs/desenho.md`` and write its tables.

Run with:

* ``python -m traffic.experiments list`` to see the tables and their runs;
* ``python -m traffic.experiments run <table> [<table> ...]`` to run what is
  missing, or ``run all``; runs already done are skipped, so an interrupted
  batch resumes where it stopped;
* ``python -m traffic.experiments tables`` to print every table in Markdown,
  and ``-o <file>`` to also write them to a file.

Each run of a configuration and seed writes ``metrics.json`` under
``results/experiments/<scenario>/<configuration>/seed_<n>/``. The event log is
kept only for seed 1 of the configurations the demo pages replay, since a run
with agents logs about 90 MB.

Every configuration runs with the same seeds, and a seed draws the same
vehicles whatever the policy. The tables therefore compare policies seed by
seed: next to the mean and standard deviation of each metric, a row can show
the paired difference to another row, with a 95% confidence interval from
Student's t distribution.

Agent runs start an embedded XMPP server unless one is listening. Each
configuration with agents runs in a process of its own, with a server of its
own: after a few dozen runs, with thousands of connected vehicles each, one
embedded server starts refusing connections. A configuration that fails is
tried once more. Do not run two batches with agents at the same time.
"""

import argparse
import asyncio
import dataclasses
import json
import statistics
import subprocess
import sys
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from traffic.experiments.run_agents import run_with_agents, with_connected
from traffic.experiments.run_baseline import run_policy
from traffic.mas.runtime import run_checked
from traffic.policies.fixed_plan import PushButtonCrossings
from traffic.policies.max_pressure import (
    MaxPressureConfig,
    PerfectInformationMaxPressure,
    choose_phase,
    phase_pressure,
)
from traffic.sim.scenario import Scenario, load_scenario
from traffic.sim.world import World

RESULTS = Path("results") / "experiments"
SCENARIOS = Path("scenarios")
SEEDS = 5

# Two-sided 95% critical values of Student's t, by degrees of freedom.
T_95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
        8: 2.306, 9: 2.262, 10: 2.228, 14: 2.145, 19: 2.093}


class DelayedPerfectMaxPressure:
    """Max-pressure with exact queues that arrive some seconds late.

    It isolates what latency alone costs: the agents read queues one second
    old, without noise, so with a delay of 1 this policy should land where the
    agents do.

    Attributes:
        delay_s: Age of the queues the rule sees.
    """

    def __init__(self, delay_s: int, config: MaxPressureConfig | None = None) -> None:
        """Set the delay.

        Args:
            delay_s: Age of the queues the rule sees, in seconds.
            config: Parameters of the rule; the tuned defaults if omitted.
        """
        self.delay_s = delay_s
        self.config = config or MaxPressureConfig()
        self._history: deque[dict[str, int]] = deque(maxlen=delay_s + 1)

    def act(self, world: World, nodes: Iterable[str] | None = None) -> None:
        """Switch every signal the rule says should switch, on old queues.

        Args:
            world: The world whose signals are controlled.
            nodes: The intersections to control; every one if omitted.
        """
        network = world.network
        self._history.append({link: world.queue_length(link) for link in network.links})
        seen = self._history[0]
        for node in network.intersections if nodes is None else nodes:
            pressure = {
                phase: phase_pressure(network, node, phase, seen.get)
                for phase in ("NS", "EW")
            }
            waiting = {
                phase: any(
                    seen[link.id] for link in network.in_links[node] if link.axis == phase
                )
                for phase in ("NS", "EW")
            }
            phase = choose_phase(self.config, world.signal(node), world.time, pressure, waiting)
            if phase is not None:
                world.request_phase(node, phase)


@dataclass(frozen=True)
class Config:
    """One configuration: a scenario, possibly changed, and a policy.

    Attributes:
        scenario: Name of the scenario file, without ``.json``.
        policy: ``fixed:<plan>``, ``button:<plan>`` (the plan at the junctions
            and push-button crossings), ``perfect``, ``perfect:<delay>`` for the
            references, or ``agents:<policy>`` with a policy of
            ``traffic.experiments.run_agents``.
        changes: Changes to the scenario: ``noise_sd``, ``report_after_s``,
            ``share``, ``compliance``, ``loss``, and ``no_incidents`` or
            ``no_failures`` set to True.
        keep_events: Whether seed 1 keeps its event log, for the demo pages.
    """

    scenario: str
    policy: str
    changes: tuple[tuple[str, object], ...] = ()
    keep_events: bool = False

    @property
    def name(self) -> str:
        """Folder name of the configuration, unique within its scenario."""
        name = self.policy.replace(":", "_")
        for key, value in self.changes:
            name += f"_{key}" if value is True else f"_{key}{value}"
        return name

    @property
    def uses_agents(self) -> bool:
        """Whether the policy runs SPADE agents."""
        return self.policy.startswith("agents:")

    def folder(self, seed: int) -> Path:
        """Folder of one run."""
        return RESULTS / self.scenario / self.name / f"seed_{seed}"

    def load(self) -> Scenario:
        """Load the scenario with the changes applied."""
        scenario = load_scenario(SCENARIOS / f"{self.scenario}.json")
        changes = dict(self.changes)
        scenario, _ = with_connected(
            scenario, changes.pop("share", None), changes.pop("compliance", None)
        )
        if "noise_sd" in changes:
            sensors = dataclasses.replace(scenario.sensors, noise_sd=changes.pop("noise_sd"))
            scenario = dataclasses.replace(scenario, sensors=sensors)
        if "report_after_s" in changes:
            response = dataclasses.replace(
                scenario.conventional_response, report_after_s=changes.pop("report_after_s")
            )
            scenario = dataclasses.replace(scenario, conventional_response=response)
        if "loss" in changes:
            network = dataclasses.replace(scenario.network, loss=changes.pop("loss"))
            scenario = dataclasses.replace(scenario, network=network)
        if changes.pop("no_incidents", False):
            scenario = dataclasses.replace(scenario, incidents=())
        if changes.pop("no_failures", False):
            scenario = dataclasses.replace(scenario, controller_failures=())
        if changes:
            raise ValueError(f"Unknown changes to the scenario: {sorted(changes)}")
        return scenario

    def reference_policy(self, scenario: Scenario):
        """The policy of a reference configuration, which needs no agents."""
        kind, _, argument = self.policy.partition(":")
        if kind == "fixed":
            return scenario.fixed_plans[argument]
        if kind == "button":
            return PushButtonCrossings(scenario.fixed_plans[argument])
        if kind == "perfect":
            return DelayedPerfectMaxPressure(int(argument)) if argument else (
                PerfectInformationMaxPressure()
            )
        raise ValueError(f"Unknown reference policy {self.policy!r}")


def cfg(scenario: str, policy: str, keep_events: bool = False, **changes) -> Config:
    """Shorthand for a configuration, with the changes as keyword arguments."""
    return Config(scenario, policy, tuple(sorted(changes.items())), keep_events)


@dataclass(frozen=True)
class Column:
    """A column of a table.

    Attributes:
        header: Heading, in the language of the report.
        metric: Name of the metric in ``metrics.json``.
        spread: Whether to show the standard deviation next to the mean.
        digits: Decimal places.
    """

    header: str
    metric: str
    spread: bool = False
    digits: int = 1


@dataclass(frozen=True)
class Row:
    """A row of a table.

    Attributes:
        label: Name of the row, in the language of the report.
        config: The configuration measured.
        versus: Label of the row this one is compared with, seed by seed.
    """

    label: str
    config: Config
    versus: str | None = None


@dataclass(frozen=True)
class Table:
    """A table of the report.

    Attributes:
        key: Short name used on the command line.
        title: Title, in the language of the report.
        rows: The configurations, in order.
        columns: The metrics shown.
        compared: Metric of the paired difference, for rows with ``versus``.
    """

    key: str
    title: str
    rows: tuple[Row, ...]
    columns: tuple[Column, ...]
    compared: str = "mean_delay_s"


DELAY = Column("Atraso médio (s)", "mean_delay_s", spread=True)
P95 = Column("Tempo de viagem p95 (s)", "p95_travel_s")
UNFINISHED = Column("Por terminar", "unfinished")
DETECTION = Column("Deteção (s)", "mean_detection_s")
BLOCKED = Column("Via bloqueada (s)", "mean_incident_s")
FALSE_ALARMS = Column("Falsos alarmes", "false_alarms")
REROUTED = Column("Veículos desviados", "rerouted_vehicles")
PER_VEHICLE = Column("Mensagens por veículo", "messages_per_vehicle")
EMERGENCY = Column("Atraso médio da ambulância (s)", "mean_emergency_delay_s")
EMERGENCY_MAX = Column("Pior atraso da ambulância (s)", "max_emergency_delay_s")
REDS = Column("Vermelhos atravessados", "mean_emergency_red_crossings")

TUNED = "Plano afinado, resposta convencional"
PERFECT = "Max-pressure, informação perfeita, resposta convencional"
MP_AGENTS = "Max-pressure, agentes, resposta convencional"


def _incident_rows(scenario: str) -> tuple[Row, ...]:
    return (
        Row(TUNED, cfg(scenario, "fixed:tuned", keep_events=scenario == "incident")),
        Row(PERFECT, cfg(scenario, "perfect"), versus=TUNED),
        Row(MP_AGENTS, cfg(scenario, "agents:maxpressure"), versus=PERFECT),
        Row("Sistema (`system`)", cfg(scenario, "agents:system", compliance=0),
            versus=MP_AGENTS),
        Row("Só fontes independentes (`system:strict`)",
            cfg(scenario, "agents:system:strict", compliance=0), versus="Sistema (`system`)"),
        Row("Sem verificação (`system:noverify`)",
            cfg(scenario, "agents:system:noverify", compliance=0), versus="Sistema (`system`)"),
    )


TABLES: tuple[Table, ...] = (
    Table(
        "rush_reference",
        "Hora de ponta: referências e agentes",
        (
            Row("Plano igual (27 s + 27 s)", cfg("rush_hour", "fixed:equal", True)),
            Row("Plano afinado (NS 18 s, EW 36 s)", cfg("rush_hour", "fixed:tuned", True),
                versus="Plano igual (27 s + 27 s)"),
            Row("Max-pressure, informação perfeita", cfg("rush_hour", "perfect", True),
                versus="Plano afinado (NS 18 s, EW 36 s)"),
            Row("Max-pressure, agentes", cfg("rush_hour", "agents:maxpressure", True),
                versus="Max-pressure, informação perfeita"),
            Row("Plano afinado dentro de agentes (verificação)",
                cfg("rush_hour", "agents:fixed:tuned"), versus="Plano afinado (NS 18 s, EW 36 s)"),
        ),
        (DELAY, Column("De oeste (s)", "mean_delay_from_west_s"),
         Column("De norte (s)", "mean_delay_from_north_s"),
         Column("Tempo de viagem médio (s)", "mean_travel_s"), P95,
         Column("Fila total média", "mean_total_queue"),
         Column("Maior fila numa via", "longest_link_queue"), UNFINISHED, PER_VEHICLE),
    ),
    Table(
        "rush_cost",
        "Hora de ponta: custo da descentralização",
        (
            Row("Informação perfeita", cfg("rush_hour", "perfect")),
            Row("Informação perfeita, 1 s de atraso", cfg("rush_hour", "perfect:1"),
                versus="Informação perfeita"),
            Row("Informação perfeita, 2 s de atraso", cfg("rush_hour", "perfect:2"),
                versus="Informação perfeita"),
            Row("Agentes, leituras de 1 em 1 s", cfg("rush_hour", "agents:maxpressure"),
                versus="Informação perfeita, 1 s de atraso"),
            Row("Agentes, leituras de 2 em 2 s", cfg("rush_hour", "agents:maxpressure:2"),
                versus="Agentes, leituras de 1 em 1 s"),
            Row("Agentes, leituras de 5 em 5 s", cfg("rush_hour", "agents:maxpressure:5"),
                versus="Agentes, leituras de 1 em 1 s"),
            Row("Agentes, ruído de 1 veículo", cfg("rush_hour", "agents:maxpressure", noise_sd=1.0),
                versus="Agentes, leituras de 1 em 1 s"),
            Row("Agentes, ruído de 2 veículos", cfg("rush_hour", "agents:maxpressure", noise_sd=2.0),
                versus="Agentes, leituras de 1 em 1 s"),
        ),
        (DELAY, Column("De oeste (s)", "mean_delay_from_west_s"),
         Column("Mensagens por corrida", "messages_sent", digits=0), PER_VEHICLE),
    ),
    Table(
        "incident_early",
        "Incidente: quanto vale saber cedo (resposta convencional)",
        tuple(
            Row(f"{plan_label}, {when_label}", cfg("incident", policy, **changes))
            for plan_label, policy in (("Plano afinado", "fixed:tuned"),
                                       ("Informação perfeita", "perfect"))
            for when_label, changes in (
                ("sem incidente", {"no_incidents": True}),
                ("chamada aos 0 s", {"report_after_s": 0}),
                ("chamada aos 300 s", {"report_after_s": 300}),
                ("chamada aos 600 s", {}),
                ("chamada aos 1200 s", {"report_after_s": 1200}),
            )
        ),
        (DELAY, UNFINISHED),
    ),
    Table(
        "incident_verification",
        "Incidente: verificação (sem adesão às sugestões, com corredores)",
        _incident_rows("incident"),
        (DELAY, P95, DETECTION, BLOCKED, FALSE_ALARMS, UNFINISHED),
    ),
    Table(
        "incident_stress_verification",
        "Incidente exigente: verificação (sem adesão às sugestões, com corredores)",
        _incident_rows("incident_stress") + (
            Row("Sistema, adesão total", cfg("incident_stress", "agents:system"),
                versus="Sistema (`system`)"),
        ),
        (DELAY, P95, DETECTION, BLOCKED, FALSE_ALARMS, UNFINISHED),
    ),
    Table(
        "incident_manager",
        "Incidentes: o gestor de incidentes BDI (sem adesão às sugestões, com corredores)",
        (
            Row("Incidente, sistema (`system`)", cfg("incident", "agents:system", compliance=0)),
            Row("Incidente, com o gestor (`system:bdi`)",
                cfg("incident", "agents:system:bdi", compliance=0),
                versus="Incidente, sistema (`system`)"),
            Row("Exigente, sistema (`system`)",
                cfg("incident_stress", "agents:system", compliance=0)),
            Row("Exigente, com o gestor (`system:bdi`)",
                cfg("incident_stress", "agents:system:bdi", compliance=0),
                versus="Exigente, sistema (`system`)"),
            Row("Com perdas, sistema (`system`)", cfg("incident_loss", "agents:system")),
            Row("Com perdas, com o gestor (`system:bdi`)",
                cfg("incident_loss", "agents:system:bdi"),
                versus="Com perdas, sistema (`system`)"),
        ),
        (DELAY, P95, BLOCKED, FALSE_ALARMS,
         Column("Viagens a falsos alarmes", "false_alarm_trips"),
         Column("Incidentes fechados pelo gestor", "manager_dismissals"),
         Column("Unidades reafetadas", "manager_reallocations"),
         Column("Observações pedidas", "manager_observations"), UNFINISHED),
    ),
    Table(
        "incident_emergency",
        "Incidente: veículos de emergência (sem adesão às sugestões)",
        (
            Row(TUNED, cfg("incident", "fixed:tuned")),
            Row(PERFECT, cfg("incident", "perfect")),
            Row(MP_AGENTS, cfg("incident", "agents:maxpressure")),
            Row("Sistema sem corredor (`system:nocorridor`)",
                cfg("incident", "agents:system:nocorridor", compliance=0)),
            Row("Sistema com corredor (`system`)", cfg("incident", "agents:system", compliance=0),
                versus="Sistema sem corredor (`system:nocorridor`)"),
            Row("Exigente, sem corredor",
                cfg("incident_stress", "agents:system:nocorridor", compliance=0)),
            Row("Exigente, com corredor", cfg("incident_stress", "agents:system", compliance=0),
                versus="Exigente, sem corredor"),
        ),
        (EMERGENCY, EMERGENCY_MAX, REDS, Column("Atraso dos outros (s)", "mean_delay_s", True),
         DETECTION, Column("Corredores concedidos", "corridors_granted"),
         Column("Corredores falhados", "corridors_failed")),
    ),
    Table(
        "emergencies_auction",
        "Ambulâncias que se cruzam: leilão de prioridade",
        (
            Row("Plano afinado", cfg("emergencies", "fixed:tuned")),
            Row("Max-pressure, informação perfeita", cfg("emergencies", "perfect")),
            Row("Sistema sem corredor (`system:nocorridor`)",
                cfg("emergencies", "agents:system:nocorridor")),
            Row("Quem pede primeiro (`system:fcfs`)", cfg("emergencies", "agents:system:fcfs")),
            Row("Leilão de prioridade (`system`)", cfg("emergencies", "agents:system"),
                versus="Quem pede primeiro (`system:fcfs`)"),
        ),
        (EMERGENCY, Column("Atraso pesado pela urgência (s)", "weighted_emergency_delay_s"),
         Column("Urgência 3 (s)", "mean_emergency_delay_u3_s"),
         Column("Urgência 2 (s)", "mean_emergency_delay_u2_s"),
         Column("Urgência 1 (s)", "mean_emergency_delay_u1_s"), EMERGENCY_MAX,
         Column("Corredores recusados", "corridors_refused"),
         Column("Leilões", "corridor_auctions"),
         Column("Atraso dos outros (s)", "mean_delay_s", True)),
        compared="weighted_emergency_delay_s",
    ),
    Table(
        "incident_advice",
        "Incidente: sugestões de rota",
        tuple(
            row
            for share in (0.1, 0.3, 1.0)
            # The scenario has 10% connected vehicles and full compliance, so
            # those values are left out and the runs are shared with other tables.
            for extra in [{} if share == 0.1 else {"share": share}]
            for row in (
                Row(f"{round(share * 100)}% ligados, sem adesão",
                    cfg("incident", "agents:system", compliance=0, **extra)),
                Row(f"{round(share * 100)}% ligados, adesão total",
                    cfg("incident", "agents:system", keep_events=share == 0.1, **extra),
                    versus=f"{round(share * 100)}% ligados, sem adesão"),
            )
        ),
        (DELAY, REROUTED, Column("Vias a mais por desvio", "mean_detour_links"),
         DETECTION, P95, PER_VEHICLE),
    ),
    Table(
        "incident_loss",
        "Incidente com 5% de mensagens perdidas",
        (
            Row("Sistema, sem perdas", cfg("incident", "agents:system")),
            Row("Sistema, 5% de perdas", cfg("incident_loss", "agents:system"),
                versus="Sistema, sem perdas"),
            Row("Max-pressure, agentes, sem perdas", cfg("incident", "agents:maxpressure")),
            Row("Max-pressure, agentes, 5% de perdas", cfg("incident_loss", "agents:maxpressure"),
                versus="Max-pressure, agentes, sem perdas"),
        ),
        (DELAY, DETECTION, BLOCKED, FALSE_ALARMS, REROUTED, EMERGENCY,
         Column("Mensagens perdidas", "messages_lost", digits=0)),
    ),
    Table(
        "event",
        "Evento",
        (
            Row("Plano igual", cfg("event", "fixed:equal", True)),
            Row("Plano afinado (NS 22 s, EW 32 s)", cfg("event", "fixed:tuned", True)),
            Row("Max-pressure, informação perfeita", cfg("event", "perfect", True),
                versus="Plano afinado (NS 22 s, EW 32 s)"),
            Row("Max-pressure, agentes", cfg("event", "agents:maxpressure"),
                versus="Max-pressure, informação perfeita"),
            Row("Sistema, sem adesão", cfg("event", "agents:system", compliance=0),
                versus="Plano afinado (NS 22 s, EW 32 s)"),
            Row("Sistema, adesão de 30%", cfg("event", "agents:system", compliance=0.3),
                versus="Sistema, sem adesão"),
            Row("Sistema, adesão total", cfg("event", "agents:system", True),
                versus="Sistema, sem adesão"),
        ),
        (DELAY, Column("Trânsito do evento (s)", "mean_delay_event_s"),
         Column("Fundo na zona (s)", "mean_delay_background_in_zone_s"),
         Column("Fundo fora da zona (s)", "mean_delay_background_off_zone_s"),
         P95, EMERGENCY, REROUTED),
    ),
    Table(
        "event_tuned_vs_system",
        "Evento: trânsito do evento, plano afinado contra o sistema",
        (
            Row("Plano afinado (NS 22 s, EW 32 s)", cfg("event", "fixed:tuned")),
            Row("Max-pressure, informação perfeita", cfg("event", "perfect"),
                versus="Plano afinado (NS 22 s, EW 32 s)"),
            Row("Sistema, adesão total", cfg("event", "agents:system"),
                versus="Plano afinado (NS 22 s, EW 32 s)"),
        ),
        (Column("Trânsito do evento (s)", "mean_delay_event_s", spread=True),
         Column("Fundo na zona (s)", "mean_delay_background_in_zone_s"),
         Column("Fundo fora da zona (s)", "mean_delay_background_off_zone_s")),
        compared="mean_delay_event_s",
    ),
    Table(
        "event_stress",
        "Evento com perdas e avaria",
        (
            Row("Plano igual", cfg("event_stress", "fixed:equal", True)),
            Row("Plano afinado", cfg("event_stress", "fixed:tuned", True)),
            Row("Max-pressure, informação perfeita", cfg("event_stress", "perfect", True),
                versus="Plano afinado"),
            Row("Max-pressure, agentes", cfg("event_stress", "agents:maxpressure"),
                versus="Max-pressure, informação perfeita"),
            Row("Sistema, sem adesão", cfg("event_stress", "agents:system", compliance=0)),
            Row("Sistema, adesão total", cfg("event_stress", "agents:system", True),
                versus="Sistema, sem adesão"),
            Row("Só as perdas, adesão total",
                cfg("event_stress", "agents:system", no_failures=True),
                versus="Sistema, adesão total"),
            Row("Só a avaria, adesão total", cfg("event_stress", "agents:system", loss=0.0),
                versus="Sistema, adesão total"),
        ),
        (DELAY, REROUTED, EMERGENCY, EMERGENCY_MAX,
         Column("Corredores concedidos", "corridors_granted"),
         Column("Mensagens perdidas", "messages_lost", digits=0)),
    ),
    Table(
        "boavista_rush",
        "Boavista, rede real: hora de ponta, sem peões",
        (
            Row("Plano afinado (30 s + 30 s)", cfg("boavista_rush", "fixed:tuned", True)),
            Row("Max-pressure, informação perfeita", cfg("boavista_rush", "perfect"),
                versus="Plano afinado (30 s + 30 s)"),
            Row("Max-pressure, agentes", cfg("boavista_rush", "agents:maxpressure", True),
                versus="Max-pressure, informação perfeita"),
        ),
        (DELAY, Column("Tempo de viagem médio (s)", "mean_travel_s"), P95,
         Column("Fila total média", "mean_total_queue"), UNFINISHED, PER_VEHICLE),
    ),
    Table(
        "boavista_incident",
        "Boavista, rede real: incidente à entrada da Rotunda e ambulâncias, sem peões",
        (
            Row(TUNED, cfg("boavista_incidente", "fixed:tuned", True)),
            Row(PERFECT, cfg("boavista_incidente", "perfect"), versus=TUNED),
            Row(MP_AGENTS, cfg("boavista_incidente", "agents:maxpressure"), versus=PERFECT),
            Row("Sistema (`system`)", cfg("boavista_incidente", "agents:system", True),
                versus=MP_AGENTS),
        ),
        (DELAY, P95, DETECTION, BLOCKED, FALSE_ALARMS, EMERGENCY, EMERGENCY_MAX, UNFINISHED),
    ),
    Table(
        "boavista_pedestrians",
        "Boavista, rede real: hora de ponta com peões nas passadeiras com botão",
        (
            Row("Plano fixo, botões que não funcionam", cfg("boavista_peoes", "fixed:tuned")),
            Row("Plano fixo, botões que funcionam", cfg("boavista_peoes", "button:tuned"),
                versus="Plano fixo, botões que não funcionam"),
            Row("Max-pressure com peões, informação perfeita", cfg("boavista_peoes", "perfect"),
                versus="Plano fixo, botões que funcionam"),
            Row("Max-pressure com peões, agentes", cfg("boavista_peoes", "agents:maxpressure", True),
                versus="Max-pressure com peões, informação perfeita"),
        ),
        (DELAY, Column("Peões", "pedestrians", digits=0),
         Column("Espera média dos peões (s)", "mean_pedestrian_wait_s", spread=True),
         Column("Espera p95 dos peões (s)", "p95_pedestrian_wait_s"),
         Column("Maior espera de um peão (s)", "max_pedestrian_wait_s"), UNFINISHED),
    ),
)


def tables_by_key() -> dict[str, Table]:
    """Every table, by key."""
    return {table.key: table for table in TABLES}


def configs_of(tables: Iterable[Table]) -> list[Config]:
    """The configurations the tables need, each once, in order of appearance.

    A configuration that keeps its event log in one table keeps it everywhere.
    """
    found: dict[tuple, Config] = {}
    for table in tables:
        for row in table.rows:
            key = (row.config.scenario, row.config.name)
            previous = found.get(key)
            if previous is None or (row.config.keep_events and not previous.keep_events):
                found[key] = row.config
    return list(found.values())


def _done(config: Config, seed: int) -> bool:
    folder = config.folder(seed)
    if not (folder / "metrics.json").exists():
        return False
    # A run whose event log should have been kept is done only with it.
    return not (seed == 1 and keeps_events(config)) or (folder / "events.jsonl").exists()


def keeps_events(config: Config) -> bool:
    """Whether any table asks seed 1 of a configuration to keep its event log.

    It is decided over every table, not only those being run, since a run done
    for one table is reused by the others.
    """
    return any(
        (other.scenario, other.name) == (config.scenario, config.name) and other.keep_events
        for other in configs_of(TABLES)
    )


def _save(config: Config, seed: int, metrics: dict, elapsed_s: float) -> None:
    folder = config.folder(seed)
    (folder / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    events = folder / "events.jsonl"
    if events.exists() and not (seed == 1 and keeps_events(config)):
        events.unlink()
    print(f"{config.scenario} / {config.name} / seed {seed}: {elapsed_s:.1f} s", flush=True)


def run_references(configs: Iterable[Config], seeds: int) -> None:
    """Run the reference configurations that are missing.

    Args:
        configs: Configurations to run; those with agents are skipped.
        seeds: Number of seeds, from 1.
    """
    for config in configs:
        if config.uses_agents:
            continue
        scenario = config.load()
        policy = config.reference_policy(scenario)
        for seed in range(1, seeds + 1):
            if _done(config, seed):
                continue
            started = time.perf_counter()
            metrics = run_policy(
                scenario, policy, config.policy, seed, config.folder(seed) / "events.jsonl"
            )
            _save(config, seed, metrics, time.perf_counter() - started)


def run_agent_processes(configs: Iterable[Config], seeds: int, attempts: int = 2) -> None:
    """Run each agent configuration that is missing in a process of its own.

    Args:
        configs: Configurations to run; the references are skipped.
        seeds: Number of seeds, from 1.
        attempts: Times a failing configuration is tried before giving up.

    Raises:
        RuntimeError: If a configuration still fails after every attempt.
    """
    for config in configs:
        if not config.uses_agents or all(_done(config, s) for s in range(1, seeds + 1)):
            continue
        for attempt in range(1, attempts + 1):
            command = [
                sys.executable, "-m", "traffic.experiments", "run-config",
                config.scenario, config.name, "--seeds", str(seeds),
            ]
            if subprocess.run(command).returncode == 0:
                break
            print(f"{config.scenario} / {config.name}: attempt {attempt} failed", flush=True)
        else:
            raise RuntimeError(f"{config.scenario} / {config.name} failed {attempts} times")


def pending_runs(configs: Iterable[Config], seeds: int) -> list[tuple[int, Config, int]]:
    """The agent runs still missing, each with its position among all the runs.

    The position goes into the names of the agents of the run, and the names
    seed their randomness. Counting the runs already done keeps the position,
    and so the results, the same when an interrupted call is resumed.

    Args:
        configs: Configurations to run; the references are skipped.
        seeds: Number of seeds, from 1.

    Returns:
        Position, configuration and seed of each run still to do.
    """
    runs = [
        (config, seed)
        for config in configs
        if config.uses_agents
        for seed in range(1, seeds + 1)
    ]
    return [
        (index, config, seed)
        for index, (config, seed) in enumerate(runs)
        if not _done(config, seed)
    ]


def run_agent_configs(configs: Iterable[Config], seeds: int) -> None:
    """Run the agent configurations that are missing, all in one SPADE session.

    Args:
        configs: Configurations to run; the references are skipped.
        seeds: Number of seeds, from 1.
    """
    pending = pending_runs(configs, seeds)
    if not pending:
        return

    async def run_all() -> None:
        for index, config, seed in pending:
            scenario = config.load()
            started = time.perf_counter()
            metrics = await run_with_agents(
                scenario,
                config.policy.removeprefix("agents:"),
                seed,
                config.folder(seed) / "events.jsonl",
                prefix=f"x{index}s{seed}_",
            )
            _save(config, seed, metrics, time.perf_counter() - started)
            # Let the event loop close the connections of the agents just stopped.
            await asyncio.sleep(0)

    run_checked(run_all)


def load_runs(config: Config, seeds: int) -> list[dict] | None:
    """The metrics of every seed of a configuration, or None if any is missing."""
    runs = []
    for seed in range(1, seeds + 1):
        path = config.folder(seed) / "metrics.json"
        if not path.exists():
            return None
        runs.append(json.loads(path.read_text(encoding="utf-8")))
    return runs


def _number(value: float, digits: int) -> str:
    text = f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")
    return text


def paired_difference(
    runs: list[dict], baseline: list[dict], metric: str
) -> tuple[float, float] | None:
    """Mean and 95% half-width of the difference between two configurations, seed by seed.

    Args:
        runs: Metrics of each seed of one configuration.
        baseline: Metrics of the same seeds of the other one.
        metric: The metric compared.

    Returns:
        The mean difference and the half-width of its confidence interval, or
        None if a seed lacks the metric.
    """
    if any(metric not in run for run in runs + baseline):
        return None
    differences = [run[metric] - base[metric] for run, base in zip(runs, baseline)]
    mean = statistics.mean(differences)
    if len(differences) < 2:
        return mean, 0.0
    half = T_95[len(differences) - 1] * statistics.stdev(differences) / len(differences) ** 0.5
    return mean, half


def render(table: Table, seeds: int) -> str:
    """Write one table in Markdown.

    Args:
        table: The table.
        seeds: Number of seeds of every run.

    Returns:
        The table, or a note saying which configurations are missing.
    """
    loaded = {row.label: load_runs(row.config, seeds) for row in table.rows}
    missing = [row.config.name for row in table.rows if loaded[row.label] is None]
    if missing:
        return f"### {table.title}\n\nFaltam corridas: {', '.join(missing)}\n"
    compared = any(row.versus for row in table.rows)
    headers = ["Configuração", *(column.header for column in table.columns)]
    if compared:
        headers += ["Diferença emparelhada (IC 95%)", "Em relação a"]
    lines = [
        f"### {table.title}",
        "",
        f"Sementes 1 a {seeds}. Diferença emparelhada: `{table.compared}`, semente a semente.",
        "",
        "| " + " | ".join(headers) + " |",
        "|---|" + "---:|" * len(table.columns) + ("---:|---|" if compared else ""),
    ]
    for row in table.rows:
        runs = loaded[row.label]
        cells = [row.label]
        for column in table.columns:
            values = [run[column.metric] for run in runs if column.metric in run]
            if len(values) < len(runs):
                cells.append("—")
                continue
            cell = _number(statistics.mean(values), column.digits)
            if column.spread and len(values) > 1:
                cell += " ± " + _number(statistics.stdev(values), column.digits)
            cells.append(cell)
        if compared:
            difference = (
                paired_difference(runs, loaded[row.versus], table.compared)
                if row.versus else None
            )
            if difference is None:
                cells += ["", ""]
            else:
                mean, half = difference
                sign = "+" if mean >= 0 else "−"
                cells.append(f"{sign}{_number(abs(mean), 1)} ± {_number(half, 1)}")
                cells.append(row.versus)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> None:
    """List, run or print the experiments."""
    parser = argparse.ArgumentParser(
        prog="python -m traffic.experiments", description=__doc__.splitlines()[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show the tables and their configurations")
    run = commands.add_parser("run", help="run what is missing")
    run.add_argument("tables", nargs="+", help="table keys, or all")
    run.add_argument("--seeds", type=int, default=SEEDS)
    one = commands.add_parser("run-config", help="run one agent configuration (used by run)")
    one.add_argument("scenario")
    one.add_argument("name")
    one.add_argument("--seeds", type=int, default=SEEDS)
    show = commands.add_parser("tables", help="print the tables in Markdown")
    show.add_argument("tables", nargs="*", help="table keys; every table if none")
    show.add_argument("--seeds", type=int, default=SEEDS)
    show.add_argument("-o", "--output", type=Path, help="also write them to this file")
    args = parser.parse_args()

    known = tables_by_key()
    if args.command == "run-config":
        matches = [
            config for config in configs_of(TABLES)
            if (config.scenario, config.name) == (args.scenario, args.name)
        ]
        if not matches:
            parser.error(f"no configuration {args.scenario} / {args.name}")
        run_agent_configs(matches, args.seeds)
        return
    if args.command == "list":
        for table in TABLES:
            print(f"{table.key}: {table.title}")
            for row in table.rows:
                print(f"    {row.config.scenario} / {row.config.name}")
        return
    keys = list(known) if not args.tables or args.tables == ["all"] else args.tables
    unknown = [key for key in keys if key not in known]
    if unknown:
        parser.error(f"unknown tables {unknown}; known: {list(known)}")
    chosen = [known[key] for key in keys]
    if args.command == "run":
        configs = configs_of(chosen)
        run_references(configs, args.seeds)
        run_agent_processes(configs, args.seeds)
        return
    text = "\n".join(render(table, args.seeds) for table in chosen)
    print(text)
    if args.output:
        args.output.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
