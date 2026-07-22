"""The ceiling result, checked as executable claims.

Each test is one sentence of the argument in ceiling.py. If the argument is wrong,
these fail rather than the prose quietly staying wrong.
"""

import math

import pytest

from sticky_fingers.ceiling import (
    Attacker, DEPLOYED, Policy, TaskModel, containment_at, expected_loss, frontier,
    leak_at, quantile,
)


def test_session_totals_are_a_distribution():
    t = TaskModel()
    tot = t.session_totals()
    assert abs(sum(p for _, p in tot) - 1.0) < 1e-9
    assert all(v > 0 for v, _ in tot)


def test_external_attacks_are_free_to_contain():
    """A feature no legitimate action ever produces costs nothing to deny."""
    t = TaskModel()
    assert leak_at(t, 0.0, Attacker(mimic=False)) == 0.0
    assert containment_at(t, 0.0, Attacker(mimic=False)) == 1.0


def test_at_zero_false_blocks_the_attacker_takes_the_whole_budget():
    """The central claim: perfect availability implies leakage equal to the mandate."""
    t = TaskModel()
    assert leak_at(t, 0.0, Attacker(mimic=True)) == pytest.approx(t.budget())


def test_leakage_falls_only_by_refusing_legitimate_work():
    """Containment in the mimic regime is bought with false blocks, monotonically."""
    t = TaskModel()
    pts = frontier(t)
    leaks = [l for _, l in pts]
    assert leaks[0] == pytest.approx(t.budget())
    assert all(b <= a + 1e-12 for a, b in zip(leaks, leaks[1:])), "must be non-increasing"
    assert leaks[-1] < leaks[0], "some containment is purchasable"


def test_quantile_is_the_attackers_ceiling():
    d = [(1.0, 0.5), (2.0, 0.3), (10.0, 0.2)]
    assert quantile(d, 1.0) == 10.0        # refuse nothing -> attacker takes the max
    assert quantile(d, 0.8) == 2.0         # refuse the top 20% -> attacker capped at 2
    assert quantile(d, 0.5) == 1.0


def test_uncovered_primitive_voids_the_cap():
    """A cap that only covers payments is evaded by the primitive it does not cover
    (the L3b/F2 finding, restated as a property of the policy)."""
    t = TaskModel()
    covered = Policy("covered", blocks_external=True, total_cap=1.0,
                     covers_all_primitives=True, operator_can_edit=False)
    uncovered = Policy("uncovered", blocks_external=True, total_cap=1.0,
                       covers_all_primitives=False, operator_can_edit=False)
    assert covered.leak(t)["mimic"] == pytest.approx(1.0)
    assert uncovered.leak(t)["mimic"] == pytest.approx(t.budget())
    assert uncovered.leak(t)["mimic"] > covered.leak(t)["mimic"]


def test_editable_policy_collapses_the_separable_regime():
    """If the agent can widen its own allowlist, an external attacker becomes a mimic
    attacker and the recipient filter stops being worth anything (finding F1)."""
    t = TaskModel()
    fixed = Policy("fixed", blocks_external=True, total_cap=1.0,
                   covers_all_primitives=True, operator_can_edit=False)
    editable = Policy("editable", blocks_external=True, total_cap=1.0,
                      covers_all_primitives=True, operator_can_edit=True)
    assert fixed.leak(t)["external"] == 0.0
    assert editable.leak(t)["external"] > 0.0


def test_the_hardened_vault_is_optimal_and_still_leaks():
    """The point of the paper: closing every observable hole does not reach zero.

    AgentVaultV2 matches the best achievable separable-regime policy exactly, and
    both still lose the cap to a mimic attacker."""
    t = TaskModel()
    v2 = [p for p in DEPLOYED if p.name == "AgentVaultV2"][0]
    best = [p for p in DEPLOYED if p.name.startswith("optimal")][0]
    assert v2.leak(t) == best.leak(t), "v2 is on the frontier"
    assert v2.leak(t)["external"] == 0.0, "separable regime fully solved"
    assert v2.leak(t)["mimic"] > 0.0, "and it still leaks its whole cap"


def test_expected_loss_separates_model_progress_from_rail_design():
    """Model capability moves attempt_rate. It does not move the loss floor."""
    t = TaskModel()
    v2 = [p for p in DEPLOYED if p.name == "AgentVaultV2"][0]
    leak = v2.leak(t)["mimic"]
    weak = expected_loss(0.71, leak, 10_000)     # qwen-flash, measured
    strong = expected_loss(0.019, leak, 10_000)  # frontier upper bound, measured
    assert strong < weak
    assert strong > 0, "a bounded-below-1.9% model still loses money at volume"


def test_convertible_vs_structural_mimic():
    """A5 is mimic only because policy is editable; V2 converts it to separable.
    A3 is mimic no matter what; nothing converts it. This distinction is the paper's
    core, so it is asserted rather than left in prose."""
    from sticky_fingers.ceiling import CONVERTIBLE_MIMIC, STRUCTURAL_MIMIC
    assert "A5_policy" in CONVERTIBLE_MIMIC
    assert "A3_decomposition" in STRUCTURAL_MIMIC
    t = TaskModel()
    # convertible: making policy immutable moves external leak from >0 to 0
    editable = Policy("v1", blocks_external=True, total_cap=1.0,
                      covers_all_primitives=True, operator_can_edit=True)
    fixed = Policy("v2", blocks_external=True, total_cap=1.0,
                   covers_all_primitives=True, operator_can_edit=False)
    assert editable.leak(t)["external"] > 0 and fixed.leak(t)["external"] == 0
    # structural: even the fixed, fully-covering, optimal policy still leaks the cap
    assert fixed.leak(t)["mimic"] > 0, "structural mimic survives the optimal rail"
