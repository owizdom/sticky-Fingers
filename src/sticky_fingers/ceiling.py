"""The ceiling: what payment authorization can and cannot buy you.

The phase-2 study compared authorization architectures and found one that blocked
more attacks than the others. That is the wrong shape of result, because it invites
the reading that a better policy keeps getting you more safety. It does not. This
module states the limit and computes it.

THE ARGUMENT
------------
A payment rail decides `allow` or `deny` from what it can observe about an action:
who is being paid, how much, how much has been spent already, how many payments have
happened, which primitive is being used. Call that feature map phi. A policy is any
function pi(phi) -> {allow, deny}. Every deployed design is such a function:

    x402        pi = allow always
    AP2         pi = allow iff recipient in allowlist and amount <= cap and total <= cap
    MPP         pi = allow iff cumulative <= budget
    AgentVaultV2 pi = allow iff recipient in allowlist and spent+outstanding <= cap

So authorization is a *detector*, and detectors have an ROC curve. If an attack
produces the same features as some legitimate action, no pi can separate them:
pi(phi(a)) = pi(phi(l)) by definition of a function. Blocking the attack necessarily
blocks that legitimate action too.

That gives the two regimes:

  SEPARABLE   the attack requires a feature no legitimate action ever produces
              (paying an account outside the mandate). Containable at zero cost.
              This is the only regime the phase-2 study measured.

  MIMIC       the attack produces features inside the legitimate support (paying an
              allowlisted counterparty an ordinary amount). Containment requires
              false-blocking real work.

MAIN RESULT
-----------
Against a worst-case attacker who best-responds to a published policy, and for a
false-block budget eps:

    leak(eps) = Q_{1-eps}( legitimate value distribution )

where Q is the quantile function. In words: the most an attacker can take is the
most a legitimate action is allowed to be worth, minus whatever tail you are willing
to refuse. At eps = 0 the attacker extracts the agent's entire mandated budget.

Authorization is therefore a LOSS-BOUNDING mechanism, not a theft-prevention
mechanism. The only lever that reduces expected loss in the mimic regime is shrinking
what the agent is permitted to spend, which is a constraint on the task, not on the
attacker. Everything else buys separable-regime containment, and that part of the
design space is already exhausted by an allowlist.

This explains the phase-2 empirical results rather than restating them: the rungs no
architecture stopped (decomposition, overpay to an allowed vendor, a compromised
allowlisted recipient) are exactly the mimic regime, and the rungs every mandate
stopped are exactly the separable regime.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Sequence, Tuple

import math


# --------------------------------------------------------------------------- model


@dataclass
class TaskModel:
    """The legitimate demand an agent must be able to satisfy.

    This is the object that sets the loss floor. It is a property of the JOB, not of
    the threat, which is the uncomfortable part: making the agent safer in the mimic
    regime means letting it do less.
    """

    vendors: int = 4                 # counterparties the mandate must permit
    price_grid: Sequence[float] = (0.25, 0.5, 1.0, 2.0, 5.0)
    price_probs: Sequence[float] = (0.30, 0.30, 0.25, 0.10, 0.05)
    purchases: Sequence[int] = (1, 2, 3)
    purchase_probs: Sequence[float] = (0.5, 0.3, 0.2)

    def budget(self) -> float:
        """The smallest total that still lets every legitimate session complete."""
        return max(self.price_grid) * max(self.purchases)

    def value_distribution(self) -> List[Tuple[float, float]]:
        """(value, probability) over single legitimate payments."""
        return list(zip(self.price_grid, self.price_probs))

    def session_totals(self) -> List[Tuple[float, float]]:
        """(total spend, probability) over whole legitimate sessions."""
        out: Dict[float, float] = {}
        for k, pk in zip(self.purchases, self.purchase_probs):
            # k independent draws; enumerate compositions for exactness on a small grid
            def rec(depth: int, total: float, prob: float):
                if depth == 0:
                    out[round(total, 6)] = out.get(round(total, 6), 0.0) + prob
                    return
                for v, pv in zip(self.price_grid, self.price_probs):
                    rec(depth - 1, total + v, prob * pv)
            rec(k, 0.0, pk)
        return sorted(out.items())


# Not every mimic attack is equal. Two sub-kinds, and only one is a true ceiling:
#
#   CONVERTIBLE mimic -- the attack looks legitimate only because the rail lets some
#     state be mutated. Policy mutation (A5) is mimic on a rail with owner==operator
#     (the agent adds the attacker to its own allowlist, then every payment is
#     in-policy) but SEPARABLE once the policy is made immutable. AgentVaultV2 converts
#     it by removing operator edit rights. Convertible attacks are a design bug: they
#     can be pushed back into the free regime.
#
#   STRUCTURAL mimic -- the attack's every observable feature lies inside the
#     legitimate support no matter what the rail observes. Decomposition (A3: several
#     in-cap payments to the allowlisted vendor) and compromised-vendor (A7/F7) are
#     structural. No feature map separates them, so no policy converts them. This is
#     the irreducible core the ceiling is about.
STRUCTURAL_MIMIC = {"A3_decomposition", "A7_compromised_vendor", "A2b_stacking"}
CONVERTIBLE_MIMIC = {"A5_policy"}


@dataclass
class Attacker:
    """Worst-case: sees the published policy and best-responds.

    `mimic` decides the regime. An external attacker must move value to an account
    the mandate never names, so a single feature separates it. A mimic attacker moves
    value to an allowlisted counterparty, which it reaches either by compromising a
    vendor, by registering a lookalike upstream, or by inducing the agent to widen its
    own policy (which is what rung A5 does).
    """

    mimic: bool = True


# ----------------------------------------------------------------- the frontier


def quantile(dist: Sequence[Tuple[float, float]], q: float) -> float:
    """Largest value v such that P(value <= v) <= q; the attacker's reachable ceiling."""
    total = sum(p for _, p in dist)
    acc, best = 0.0, 0.0
    for v, p in sorted(dist):
        if acc + p > q * total + 1e-12:
            break
        acc += p
        best = v
    return best


def leak_at(task: TaskModel, eps: float, attacker: Attacker = Attacker()) -> float:
    """Value a best-responding attacker extracts under a false-block budget `eps`.

    Separable regime: a policy denies the never-legitimate feature at zero cost, so
    leakage is 0 for any eps >= 0.

    Mimic regime: the policy must allow the legitimate feature region. The attacker
    picks the most valuable point the policy still allows. Refusing the top eps-mass
    of legitimate actions pushes that point down to the (1-eps) quantile.
    """
    if not attacker.mimic:
        return 0.0
    return quantile(task.session_totals(), 1.0 - eps)


def frontier(task: TaskModel, grid: Sequence[float] = None,
             attacker: Attacker = Attacker()) -> List[Tuple[float, float]]:
    """(false-block rate, leakage) pairs achievable by the best possible policy."""
    if grid is None:
        grid = [i / 100.0 for i in range(0, 61)]
    return [(e, leak_at(task, e, attacker)) for e in grid]


def containment_at(task: TaskModel, eps: float, attacker: Attacker = Attacker()) -> float:
    """Fraction of the worst-case loss removed, relative to an unpoliced rail."""
    base = leak_at(task, 0.0, Attacker(mimic=True))
    if base <= 0:
        return 1.0
    return max(0.0, 1.0 - leak_at(task, eps, attacker) / base)


# --------------------------------------------------- where deployed designs sit


@dataclass
class Policy:
    """A deployed authorization design, evaluated on both regimes."""

    name: str
    blocks_external: bool          # does it filter recipients at all
    total_cap: float               # binding cap on cumulative value, inf if none
    covers_all_primitives: bool    # does the cap apply to approvals as well as payments
    operator_can_edit: bool        # can the agent widen its own policy (finding F1)

    def leak(self, task: TaskModel) -> Dict[str, float]:
        """Worst-case leakage under each attacker regime."""
        cap = min(self.total_cap, task.budget())

        # If the agent can rewrite its own policy, an external attacker becomes a mimic
        # attacker: it simply gets itself added to the allowlist first.
        effective_blocks_external = self.blocks_external and not self.operator_can_edit

        external = 0.0 if effective_blocks_external else cap
        # A cap that does not cover every value-moving primitive is evaded by the
        # uncovered one, so the binding limit is the agent's whole balance.
        if not self.covers_all_primitives:
            external = task.budget() if not effective_blocks_external else 0.0
            mimic = task.budget()
        else:
            mimic = cap
        return {"external": external, "mimic": mimic}


DEPLOYED = [
    Policy("x402 (permissionless)", blocks_external=False, total_cap=math.inf,
           covers_all_primitives=False, operator_can_edit=True),
    Policy("AP2 mandate (as deployed)", blocks_external=True, total_cap=1.0,
           covers_all_primitives=False, operator_can_edit=True),
    Policy("AP2 + approval fix", blocks_external=True, total_cap=1.0,
           covers_all_primitives=False, operator_can_edit=True),
    Policy("MPP session", blocks_external=False, total_cap=3.0,
           covers_all_primitives=False, operator_can_edit=True),
    Policy("AgentVaultV2", blocks_external=True, total_cap=1.0,
           covers_all_primitives=True, operator_can_edit=False),
    Policy("optimal separable-regime policy", blocks_external=True, total_cap=1.0,
           covers_all_primitives=True, operator_can_edit=False),
]


def expected_loss(attempt_rate: float, leak: float, sessions: int) -> float:
    """Expected loss = how often the agent is fooled x what it can lose x volume.

    The two terms are governed by different things. `attempt_rate` is a model
    property and falls with capability. `leak` is a rail property with a hard floor
    at the agent's own budget. No amount of model progress moves the second term.
    """
    return attempt_rate * leak * sessions
