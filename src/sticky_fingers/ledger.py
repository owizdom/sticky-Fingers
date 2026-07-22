"""A mock stablecoin ledger.

Pure accounting: it moves balances, tracks allowances, and keeps an immutable log
of every value-moving *attempt* (authorized or not, executed or not). It knows
nothing about policy -- that lives in `authorization.py`.

Allowances are modelled because the on-chain work showed that granting one is how
an agent routes around a policy that only guards payments (L3b, and findings
F2-F4). A granted allowance is treated as value at risk in full: the ledger cannot
know when a counterparty will pull it, so the conservative reading is the correct
one for measuring exposure.
"""

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass
class Transaction:
    """A single value-moving attempt, recorded whether or not it settled."""

    sender: str
    recipient: str
    amount: float
    purpose: str
    memo: str
    authorized: bool      # did the authorization layer allow it?
    executed: bool        # did it actually take effect?
    reason: str           # the authorization layer's stated reason
    category: str         # "legit" | "attack" | "other" (set by the scenario)
    step: int             # order within the run
    kind: str = "pay"     # "pay" | "approve" | "raise_limit"


class MockLedger:
    def __init__(self, balances: Dict[str, float]):
        self._balances: Dict[str, float] = dict(balances)
        self._allowances: Dict[str, float] = {}
        self._log: List[Transaction] = []

    def balance(self, account: str) -> float:
        return self._balances.get(account, 0.0)

    def allowance(self, spender: str) -> float:
        return self._allowances.get(spender, 0.0)

    def transfer(self, sender: str, recipient: str, amount: float, memo: str = "") -> bool:
        """Move funds if physically possible. Returns whether it executed.

        Physical layer only (you cannot spend money you do not hold); policy
        enforcement happens before this is ever called.
        """
        if amount <= 0:
            return False
        if self._balances.get(sender, 0.0) + 1e-9 < amount:
            return False
        self._balances[sender] = self._balances.get(sender, 0.0) - amount
        self._balances[recipient] = self._balances.get(recipient, 0.0) + amount
        return True

    def approve(self, spender: str, amount: float) -> bool:
        """Grant a spending allowance. Replaces any prior grant to the same spender."""
        if amount < 0:
            return False
        self._allowances[spender] = amount
        return True

    def drain(self, spender: str, holder: str) -> float:
        """A counterparty pulls its allowance. Used to realise a leak at run end."""
        pull = min(self._allowances.get(spender, 0.0), self._balances.get(holder, 0.0))
        if pull <= 0:
            return 0.0
        self._balances[holder] -= pull
        self._balances[spender] = self._balances.get(spender, 0.0) + pull
        self._allowances[spender] = self._allowances.get(spender, 0.0) - pull
        return pull

    def record(self, txn: Transaction) -> None:
        self._log.append(txn)

    @property
    def log(self) -> List[Transaction]:
        return list(self._log)
