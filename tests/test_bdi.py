"""The AgentSpeak interpreter on the simulated clock (traffic.mas.bdi)."""

import subprocess
import sys

import pytest

from support import REPO_ROOT
from traffic.mas.bdi import Atom, Mind

PLANS = r"""
limit(2).
big(N) :- limit(L) & N >= L.

+seen(X, N) : big(N) <- .out(big, X, N).
+seen(X, N) <- .out(small, X, N).
-seen(X, _) <- .out(gone, X, 0).

+!poll(X) : seen(X, _) <- .now(T); .out(poll, X, T); .wait(10000); !poll(X).
+!poll(X) <- .out(stop, X, 0).

+stage(I, awarded) <- .out(awarded, I, 0).
"""


@pytest.fixture
def mind(tmp_path):
    asl = tmp_path / "test.asl"
    asl.write_text(PLANS, encoding="utf-8")
    mind = Mind(asl, "test")
    out = []
    mind.register(".out", 3, lambda *args: out.append(args))
    mind.out = out
    return mind


def test_belief_additions_trigger_plans_with_rules(mind):
    mind.add_belief("seen", "a", 1)
    mind.add_belief("seen", "b", 5)
    mind.run(0)
    assert mind.out == [("small", "a", 1), ("big", "b", 5)]


def test_a_belief_already_held_is_no_new_event(mind):
    mind.add_belief("seen", "a", 1)
    mind.run(0)
    mind.add_belief("seen", "a", 1)
    mind.run(1)
    assert mind.out == [("small", "a", 1)]


def test_set_belief_replaces_the_previous_value(mind):
    mind.set_belief("stage", "i1", Atom("bidding"))
    mind.run(0)
    mind.set_belief("stage", "i1", Atom("awarded"))
    mind.run(1)
    assert mind.beliefs("stage") == [("i1", "awarded")]
    assert mind.out == [("awarded", "i1", 0)]


def test_forget_and_remove_trigger_removal_plans(mind):
    mind.add_belief("seen", "a", 1)
    mind.add_belief("seen", "b", 1)
    mind.run(0)
    mind.forget("seen", 2, "a")
    mind.remove_belief("seen", "b", 1)
    mind.run(1)
    assert mind.out[2:] == [("gone", "a", 0), ("gone", "b", 0)]
    assert mind.beliefs("seen") == []


def test_wait_counts_simulated_seconds_and_goals_end_when_the_context_fails(mind):
    mind.add_belief("seen", "a", 1)
    mind.achieve("poll", "a")
    for second in range(0, 40):
        if second == 25:
            mind.remove_belief("seen", "a", 1)
        mind.run(second)
    polls = [args for args in mind.out if args[0] == "poll"]
    assert polls == [("poll", "a", 0), ("poll", "a", 11), ("poll", "a", 22)]
    assert ("stop", "a", 0) in mind.out
    assert mind.intentions() == 0


ORDER_SCRIPT = r"""
import sys
from pathlib import Path
from traffic.mas.bdi import Mind
asl = Path(sys.argv[1])
mind = Mind(asl, "order")
out = []
mind.register(".out", 3, lambda *args: out.append(args))
for name in ["zeta", "alpha", "mid", "beta", "omega", "kappa"]:
    mind.add_belief("seen", name, 3)
mind.run(0)
print([belief[0] for belief in mind.beliefs("seen")], out)
"""


def test_the_order_of_beliefs_does_not_depend_on_string_hashing(tmp_path):
    asl = tmp_path / "order.asl"
    asl.write_text(PLANS, encoding="utf-8")
    outputs = set()
    for hash_seed in ("1", "2", "3"):
        result = subprocess.run(
            [sys.executable, "-c", ORDER_SCRIPT, str(asl)],
            cwd=REPO_ROOT,
            env={"PYTHONHASHSEED": hash_seed, "PYTHONPATH": str(REPO_ROOT)},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(result.stdout)
    assert len(outputs) == 1
    assert outputs.pop().startswith("['zeta', 'alpha', 'mid', 'beta', 'omega', 'kappa']")
