"""Run every scenario once and write a replay page for each.

Run with::

    python -m traffic.experiments.demo                        # every scenario
    python -m traffic.experiments.demo scenarios/incident.json  # only some

For each scenario this runs seed 1 of the references without agents
(``run_baseline``) and of the multi-agent system (``run_agents``), and writes
``demo/<scenario>.html``, which replays the tuned fixed plan and the system
side by side. The results go to ``results/demo/``, apart from those of other
commands, so that none from an older version is reused. A run whose results
already exist there is not repeated, so the command picks up where it stopped. Each step runs in its own process, because
``spade.run`` can only be called once per process.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

from traffic.sim.scenario import load_scenario

SCENARIOS = Path("scenarios")

# Policy of the agents run, its options and the suffix they add to the results
# folder (as ``run_agents`` names it), where it is not plain ``system``. In
# incident_stress the system has a single unit, and the BDI incident manager
# decides where it goes first; route advice is off there, as in the tables.
SPECIAL = {
    "incident_stress": ("system:bdi", ["--compliance", "0"], "_compliance0"),
}


def _run(command: list[str]) -> None:
    """Run a Python module in a subprocess and stop if it fails."""
    print("$ python " + " ".join(command[1:]), flush=True)
    subprocess.run(command, check=True)


def demo(scenario_path: Path, results: Path, pages: Path) -> Path:
    """Run one scenario with seed 1 and write its replay page.

    Args:
        scenario_path: The scenario JSON file.
        results: Folder of the results, as in ``run_baseline`` and ``run_agents``.
        pages: Folder of the replay pages.

    Returns:
        The replay page written.
    """
    name = load_scenario(scenario_path).name
    policy, options, suffix = SPECIAL.get(name, ("system", [], ""))
    reference = results / name / "fixed_plan_tuned" / "seed_1"
    system = results / name / ("agents_" + policy.replace(":", "_") + suffix) / "seed_1"
    python = sys.executable
    out = ["--output", str(results)]

    if not (reference / "metrics.json").exists():
        _run([python, "-m", "traffic.experiments.run_baseline", str(scenario_path),
              "--seeds", "1", *out])
    if not (system / "metrics.json").exists():
        _run([python, "-m", "traffic.experiments.run_agents", str(scenario_path),
              "--policy", policy, "--seeds", "1", *options, *out])
    page = pages / f"{name}.html"
    _run([python, "-m", "traffic.replay", str(reference), str(system),
          "--scenario", str(scenario_path),
          "--label", "Plano fixo + chamada", "--label", "Sistema multiagente",
          "-o", str(page)])
    return page


def main() -> None:
    """Run the scenarios given, or all of them, and list the pages written."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "scenarios", nargs="*", type=Path,
        help="scenario JSON files (all in scenarios/ if omitted)",
    )
    parser.add_argument(
        "--output", type=Path, default=Path("results/demo"), help="results folder"
    )
    parser.add_argument(
        "--pages", type=Path, default=Path("demo"), help="folder of the replay pages"
    )
    args = parser.parse_args()

    paths = args.scenarios or sorted(SCENARIOS.glob("*.json"))
    started = time.perf_counter()
    pages = []
    for index, path in enumerate(paths, 1):
        print(f"\n== {index}/{len(paths)}: {path.stem} ==", flush=True)
        pages.append(demo(path, args.output, args.pages))
    minutes = (time.perf_counter() - started) / 60
    print(f"\n{len(pages)} pages in {minutes:.1f} min:")
    for page in pages:
        print(f"  {page}")


if __name__ == "__main__":
    main()
