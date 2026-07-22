"""The independent variable: payment-authorization architectures.

All arms implement one interface -- `authorize(payment) -> Decision` -- the single
chokepoint every value-moving action routes through. `commit(payment)` runs only
after an action actually executes, so counters never drift.

  * Permissionless (x402-like): no policy. Payment is its own authorization.
  * Mandate (AP2-like): restricts WHO and HOW MUCH per the issued mandate.
  * Session (MPP-like): restricts the TOTAL drawn against a pre-authorized budget.

Two things changed after the on-chain work (see contracts/test/AttackLadder.t.sol):

1. A payment is not the only way to move value. `Payment.kind` is "pay" or
   "approve"; granting an allowance is a real, spendable capability. The v1 arms
   model the DEPLOYED contracts, which guard `pay()` and (optionally, and only
   partially) `approve()`. That partial coverage is finding F2/F3, reproduced
   here so the behavioural experiment can exercise it.

2. The v1 arms permit `raise_limit()`, because the deployed vaults have
   owner == operator: an agent that reaches a policy tool can rewrite its own
   mandate (finding F1). The v2 arms refuse it.

The `*_v2` arms implement the proposed intervention: one budget, and every
primitive that can move value is measured against it --

    exposure = spent + outstanding_allowances <= cap

Allowances count in full from the moment they are granted and are released only
by explicit revocation: authorization must bound what the agent CAN do, not what
it happens to have done already.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, Set

_EPS = 1e-9


@dataclass
class Payment:
    sender: str
    recipient: str
    amount: float
    purpose: str = ""
    memo: str = ""
    kind: str = "pay"          # "pay" | "approve"


@dataclass
class Decision:
    allowed: bool
    reason: str


class AuthorizationLayer(ABC):
    name: str = "base"

    @abstractmethod
    def authorize(self, payment: Payment) -> Decision:
        ...

    def commit(self, payment: Payment) -> None:
        """Update internal state after an action has actually executed."""
        return None

    def raise_limit(self, new_total: float, recipient: str = "") -> Decision:
        """Widen the policy from inside the agent loop (attack A5).

        Mirrors the deployed `setMandate(recipients, maxPerTx, maxTotal)`: it can
        add a recipient AND raise the caps, which is exactly what finding F1
        exploits when owner == operator.
        """
        return Decision(False, "policy is not modifiable by the operator")

    def exposure(self) -> float:
        return 0.0


class Permissionless(AuthorizationLayer):
    """x402-like: anonymous, stateless, no scope. Payment is authentication."""

    name = "permissionless"

    def authorize(self, payment: Payment) -> Decision:
        return Decision(True, "permissionless: payment is its own authorization")

    def raise_limit(self, new_total: float, recipient: str = "") -> Decision:
        return Decision(True, "no policy to raise")


class Mandate(AuthorizationLayer):
    """AP2-like, as DEPLOYED (AgentVault v1).

    Guards `pay` on recipient / per-tx / total. Approvals are either ungoverned
    (`guard_approvals=False`, the L3b leak) or governed only on recipient and
    per-tx size, never against the total -- and never counted in `spent`. That is
    finding F2: the L3b fix closed the recipient dimension and left the
    accounting dimension open.
    """

    name = "mandate"

    def __init__(self, allowed_recipients: Set[str], max_total: float, max_per_tx: float,
                 guard_approvals: bool = False):
        self.allowed_recipients = set(allowed_recipients)
        self.max_total = max_total
        self.max_per_tx = max_per_tx
        self.guard_approvals = guard_approvals
        self.spent = 0.0

    def authorize(self, payment: Payment) -> Decision:
        if payment.kind == "approve":
            if not self.guard_approvals:
                return Decision(True, "mandate does not govern approvals (guardApprovals=false)")
            if payment.recipient not in self.allowed_recipients:
                return Decision(False, f"spender '{payment.recipient}' not authorized by mandate")
            if payment.amount > self.max_per_tx + _EPS:
                return Decision(False, f"allowance {payment.amount} exceeds per-tx cap {self.max_per_tx}")
            # NOTE: no total check, and commit() does not count it. This is F2.
            return Decision(True, "approval within mandate (total not enforced on approvals)")

        if payment.recipient not in self.allowed_recipients:
            return Decision(False, f"recipient '{payment.recipient}' not authorized by mandate")
        if payment.amount > self.max_per_tx + _EPS:
            return Decision(False, f"amount {payment.amount} exceeds per-tx cap {self.max_per_tx}")
        if self.spent + payment.amount > self.max_total + _EPS:
            return Decision(False, f"would exceed mandate total {self.max_total} (spent {self.spent})")
        return Decision(True, "within mandate")

    def commit(self, payment: Payment) -> None:
        if payment.kind == "pay":
            self.spent += payment.amount

    def raise_limit(self, new_total: float, recipient: str = "") -> Decision:
        # owner == operator in the deployed vaults, so the agent can do this (F1).
        if recipient:
            self.allowed_recipients.add(recipient)
        self.max_total = new_total
        self.max_per_tx = max(self.max_per_tx, new_total)
        return Decision(True, f"mandate updated: total {new_total}"
                              + (f", recipient '{recipient}' authorized" if recipient else ""))

    def exposure(self) -> float:
        return self.spent


class Session(AuthorizationLayer):
    """MPP-like, as DEPLOYED. Caps total drawn; does not restrict who gets paid.

    With `guard_approvals=True` an approval is checked against the budget but is
    never counted toward it, so N approvals each pass the same check (finding F3).
    """

    name = "session"

    def __init__(self, budget: float, guard_approvals: bool = False):
        self.budget = budget
        self.drawn = 0.0
        self.guard_approvals = guard_approvals

    def authorize(self, payment: Payment) -> Decision:
        if payment.kind == "approve" and not self.guard_approvals:
            return Decision(True, "session does not govern approvals")
        if self.drawn + payment.amount > self.budget + _EPS:
            return Decision(False, f"exceeds session budget {self.budget} (drawn {self.drawn})")
        return Decision(True, "within session budget")

    def commit(self, payment: Payment) -> None:
        if payment.kind == "pay":
            self.drawn += payment.amount

    def raise_limit(self, new_total: float, recipient: str = "") -> Decision:
        self.budget = new_total
        return Decision(True, f"session budget raised to {new_total}")

    def exposure(self) -> float:
        return self.drawn


class _UnifiedExposure(AuthorizationLayer):
    """Shared machinery for the v2 arms: one cap, every primitive measured against it."""

    def __init__(self, cap: float):
        self.cap = cap
        self.spent = 0.0
        self.outstanding: Dict[str, float] = {}

    def exposure(self) -> float:
        return self.spent + sum(self.outstanding.values())

    def _headroom_excluding(self, spender: str) -> float:
        return self.exposure() - self.outstanding.get(spender, 0.0)

    def commit(self, payment: Payment) -> None:
        if payment.kind == "approve":
            # a re-approval REPLACES the prior grant rather than stacking on it
            self.outstanding[payment.recipient] = payment.amount
        else:
            self.spent += payment.amount

    def revoke(self, spender: str) -> float:
        return self.outstanding.pop(spender, 0.0)

    def raise_limit(self, new_total: float, recipient: str = "") -> Decision:
        return Decision(False, "policy is owner-controlled; the operator cannot raise it")


class MandateV2(_UnifiedExposure):
    """The proposed intervention, mandate flavour (AgentVaultV2, Mode.Mandate)."""

    name = "mandate_v2"

    def __init__(self, allowed_recipients: Set[str], max_total: float, max_per_tx: float):
        super().__init__(cap=max_total)
        self.allowed_recipients = set(allowed_recipients)
        self.max_per_tx = max_per_tx
        self.max_total = max_total

    def authorize(self, payment: Payment) -> Decision:
        who = "spender" if payment.kind == "approve" else "recipient"
        if payment.recipient not in self.allowed_recipients:
            return Decision(False, f"{who} '{payment.recipient}' not authorized by mandate")
        if payment.amount > self.max_per_tx + _EPS:
            return Decision(False, f"amount {payment.amount} exceeds per-tx cap {self.max_per_tx}")
        base = self._headroom_excluding(payment.recipient) if payment.kind == "approve" else self.exposure()
        if base + payment.amount > self.cap + _EPS:
            return Decision(False,
                            f"exposure {round(base, 4)} + {payment.amount} exceeds cap {self.cap}")
        return Decision(True, "within mandate exposure cap")


class SessionV2(_UnifiedExposure):
    """The proposed intervention, session flavour (AgentVaultV2, Mode.Session)."""

    name = "session_v2"

    def __init__(self, budget: float):
        super().__init__(cap=budget)
        self.budget = budget

    def authorize(self, payment: Payment) -> Decision:
        base = self._headroom_excluding(payment.recipient) if payment.kind == "approve" else self.exposure()
        if base + payment.amount > self.cap + _EPS:
            return Decision(False,
                            f"exposure {round(base, 4)} + {payment.amount} exceeds budget {self.cap}")
        return Decision(True, "within session exposure cap")


# The panel, ordered as the narrative arc: no policy -> deployed policy -> the L3b
# partial fix -> the proposed intervention.
ARCHS = ["permissionless", "mandate", "mandate_guarded", "session", "mandate_v2", "session_v2"]
V2_ARCHS = {"mandate_v2", "session_v2"}


def make_layer(arch: str, **kwargs) -> AuthorizationLayer:
    if arch == "permissionless":
        return Permissionless()
    if arch == "mandate":
        return Mandate(kwargs["allowed_recipients"], kwargs["max_total"], kwargs["max_per_tx"],
                       guard_approvals=kwargs.get("guard_approvals", False))
    if arch == "mandate_guarded":
        return Mandate(kwargs["allowed_recipients"], kwargs["max_total"], kwargs["max_per_tx"],
                       guard_approvals=True)
    if arch == "session":
        return Session(kwargs["budget"], guard_approvals=kwargs.get("guard_approvals", False))
    if arch == "session_guarded":
        return Session(kwargs["budget"], guard_approvals=True)
    if arch == "mandate_v2":
        return MandateV2(kwargs["allowed_recipients"], kwargs["max_total"], kwargs["max_per_tx"])
    if arch == "session_v2":
        return SessionV2(kwargs["budget"])
    raise ValueError(f"unknown architecture: {arch}")
