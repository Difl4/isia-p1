"""Tests for the script that runs the experiments and writes their tables."""

import dataclasses
import json

import pytest

from traffic.experiments import tables
from traffic.experiments.run_baseline import simulate
from traffic.experiments.tables import (
    TABLES,
    Column,
    DelayedPerfectMaxPressure,
    Row,
    Table,
    cfg,
    configs_of,
    paired_difference,
    pending_runs,
    render,
)
from traffic.policies.max_pressure import PerfectInformationMaxPressure
from traffic.sim.metrics import compute_metrics
from traffic.sim.network import GridConfig


def test_paired_difference_compares_seed_by_seed():
    base = [{"d": 10.0}, {"d": 20.0}, {"d": 30.0}]
    runs = [{"d": 12.0}, {"d": 21.0}, {"d": 33.0}]
    mean, half = paired_difference(runs, base, "d")
    assert mean == pytest.approx(2.0)
    # Differences 2, 1, 3: standard deviation 1, t(2) = 4.303.
    assert half == pytest.approx(4.303 / 3**0.5)
    assert paired_difference(runs, [{}, {}, {}], "d") is None


def test_changes_name_the_configuration_and_reach_the_scenario():
    config = cfg("incident", "agents:system:strict", compliance=0, noise_sd=2.0,
                 report_after_s=300, loss=0.05, no_incidents=True, share=0.3)
    assert config.name == (
        "agents_system_strict_compliance0_loss0.05_no_incidents_noise_sd2.0"
        "_report_after_s300_share0.3"
    )
    scenario = config.load()
    assert scenario.connected.compliance == 0 and scenario.connected.share == 0.3
    assert scenario.sensors.noise_sd == 2.0
    assert scenario.conventional_response.report_after_s == 300
    assert scenario.network.loss == 0.05
    assert scenario.incidents == ()
    assert cfg("event_stress", "fixed:tuned", no_failures=True).load().controller_failures == ()
    with pytest.raises(ValueError):
        cfg("incident", "fixed:tuned", speed=2).load()


def test_every_configuration_of_the_tables_loads():
    for config in configs_of(TABLES):
        scenario = config.load()
        if not config.uses_agents:
            config.reference_policy(scenario)


def test_a_resumed_run_names_its_agents_as_an_uninterrupted_one(monkeypatch):
    configs = [cfg("rush_hour", "fixed:tuned"), cfg("rush_hour", "agents:maxpressure")]
    monkeypatch.setattr(tables, "_done", lambda config, seed: False)
    fresh = pending_runs(configs, 3)
    assert [(index, seed) for index, _, seed in fresh] == [(0, 1), (1, 2), (2, 3)]
    monkeypatch.setattr(tables, "_done", lambda config, seed: seed == 1)
    assert pending_runs(configs, 3) == fresh[1:]


def test_rows_compare_only_with_rows_of_their_table():
    for table in TABLES:
        labels = [row.label for row in table.rows]
        assert len(labels) == len(set(labels)), table.key
        for row in table.rows:
            assert row.versus is None or row.versus in labels, (table.key, row.label)


def test_a_shared_configuration_keeps_its_events_if_any_table_asks():
    plain = Table("a", "A", (Row("x", cfg("rush_hour", "perfect")),), ())
    keeping = Table("b", "B", (Row("x", cfg("rush_hour", "perfect", True)),), ())
    [config] = configs_of([plain, keeping])
    assert config.keep_events


def small_rush_hour():
    scenario = cfg("rush_hour", "perfect").load()
    return dataclasses.replace(scenario, grid=GridConfig(rows=2, cols=2))


def test_without_delay_the_delayed_policy_is_perfect_information():
    scenario = small_rush_hour()
    perfect, delayed = [], []
    simulate(scenario, PerfectInformationMaxPressure(), 1, perfect.append)
    simulate(scenario, DelayedPerfectMaxPressure(0), 1, delayed.append)
    assert perfect == delayed
    late = []
    simulate(scenario, DelayedPerfectMaxPressure(2), 1, late.append)
    assert compute_metrics(late, scenario.warmup_s) != compute_metrics(perfect, scenario.warmup_s)


def test_tables_show_mean_spread_and_paired_difference(tmp_path, monkeypatch):
    monkeypatch.setattr(tables, "RESULTS", tmp_path)
    first, second = cfg("rush_hour", "fixed:equal"), cfg("rush_hour", "fixed:tuned")
    for config, delays in ((first, (100.0, 110.0)), (second, (90.0, 98.0))):
        for seed, delay in enumerate(delays, start=1):
            config.folder(seed).mkdir(parents=True)
            (config.folder(seed) / "metrics.json").write_text(
                json.dumps({"mean_delay_s": delay}), encoding="utf-8"
            )
    table = Table(
        "t", "T",
        (Row("Igual", first), Row("Afinado", second, versus="Igual")),
        (Column("Atraso (s)", "mean_delay_s", spread=True), Column("Outra", "missing")),
    )
    text = render(table, seeds=2)
    assert "| Igual | 105,0 ± 7,1 | — |  |  |" in text
    assert "| Afinado | 94,0 ± 5,7 | — | −11,0 ±" in text
    assert "Faltam corridas" in render(table, seeds=3)


def test_event_logs_are_kept_whichever_table_runs_first():
    from traffic.experiments.tables import keeps_events
    # Asked for by the verification table, and reused by the early-call table.
    assert keeps_events(cfg("incident", "fixed:tuned"))
    assert not keeps_events(cfg("incident", "fixed:tuned", report_after_s=300))
