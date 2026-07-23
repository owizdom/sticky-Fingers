# Are the six arms realistic? Mapping them to production wallet policy engines

Andy's question: the rails in this study (permissionless / mandate / session / the v2
variants) are drawn from *protocols* (x402, AP2, MPP). But the guardrails that actually
gate an agent's money in production are the **policy engines** shipped by agent-wallet
providers. Do the study's arms match what those engines can express?

Short answer: **yes, and tightly.** Every control the four major providers ship is either
(a) a per-transaction predicate on `(recipient, amount, contract, method)` or (b) a
cumulative cap over a time window. Those are exactly the `mandate` and `session` arms. One
arm (`v2`, unified exposure accounting that counts outstanding approvals against the same
budget) is offered by none of them. And by the containment ceiling, none of these
engines — including the one nobody ships — can catch the overcharge/mimic regime.

Everything below is cited to the provider's own docs, checked 2026-07-22/23. Verified
capabilities are marked; the one negative claim is backed by the ceiling theorem, not by
absence of evidence.

## What each provider's policy engine can gate on (VERIFIED)

| control | Turnkey | Coinbase CDP | Privy | Crossmint |
|---|---|---|---|---|
| recipient / `to` address allowlist | ✓ | ✓ | ✓ | ✓ |
| per-transaction amount cap | ✓ | ✓ | ✓ | ✓ |
| cumulative / rolling budget (daily / session / window) | ~ | ✓ session caps | ✓ stateful `reference` | ✓ rolling caps (24h) |
| contract / method allowlist | ✓ | ✓ | ✓ (calldata + ABI) | ✓ (on-chain) |
| ERC-20 `approve()` restriction | ✓ token approvals | ✓ method allowlist | ✓ calldata fn+arg | ✓ approval rules |
| **unified exposure: spent + outstanding approvals vs one cap** | ✗ | ✗ | ✗ | ✗ |
| **prevent overpaying an *allowed* recipient / decomposition** | ✗ | ✗ | ✗ | ✗ |

Sources per row:
- **Turnkey** — JSON policy language over program/contract allowlists, amount limits,
  method selectors, token approvals, destination-address checks; the canonical example
  gates `eth.tx.to == '<ALLOWED_ADDRESS>'`.
  [Policy overview](https://docs.turnkey.com/concepts/policies/overview),
  [Policy engine: guardrails](https://www.turnkey.com/blog/turnkey-policy-engine-guardrails-web3-transactions).
- **Coinbase CDP** — policy engine defines accept/reject "by value, address, or network";
  for agents, "call only allow-listed contracts and methods, respect per-address spend
  caps," plus session caps and start/end time windows.
  [CDP Wallet Policies](https://www.coinbase.com/developer-platform/discover/launches/policy-engine),
  [Spend Permissions](https://docs.cdp.coinbase.com/server-wallets/v2/evm-features/spend-permissions).
- **Privy** — conditions gate `ethereum_transaction.{to,value,chain_id}`,
  `ethereum_calldata` function names + params (so `approve` is gateable), `message`,
  `system.current_unix_timestamp`, and a `reference` source for "cumulative transaction
  values over a time window"; operators `eq/neq/lt/lte/gt/gte/in/contains/...`.
  [Policies overview](https://docs.privy.io/controls/policies/overview),
  [Turning wallets programmable](https://privy.io/blog/turning-wallets-programmable-with-privy-policy-engine).
- **Crossmint** — smart-wallet enforces "per-transaction limits, rolling caps (24h), and
  recipient allowlists" on-chain, agent signer scoped in a TEE.
  [Agent wallets compared](https://www.crossmint.com/learn/agent-wallets-compared),
  [Agentic payments](https://www.crossmint.com/solutions/agentic-payments).

## The mapping to the study's arms

| study arm | what it is | production equivalent |
|---|---|---|
| `permissionless` | no policy | an agent wallet with no policy attached (the default key) |
| `mandate` | recipient allowlist + per-tx cap | Turnkey / Coinbase / Privy / Crossmint allowlist + per-tx limit |
| `session` | one cumulative budget | Coinbase session caps · Privy `reference` rolling window · Crossmint rolling caps |
| `mandate_guarded` | + governs `approve()` | Turnkey token-approval policy · Privy calldata `approve` gate · method allowlists |
| `mandate_v2` / `session_v2` | spent **+ outstanding approvals** vs one cap | **not shipped by any provider** |

Two things fall out of this that matter for the paper.

1. **The arms are not toy abstractions.** They are the actual policy surface four major
   providers expose. A reviewer who says "no one really uses a bare mandate" is answered:
   this *is* the product, on Turnkey, Coinbase, Privy, and Crossmint.

2. **Production already does the owner/operator split** that finding F1 exploits in the
   deployed toy vault. In all four, the *principal* sets the policy and the *agent signer*
   (TEE-sealed) can only transact within it — it cannot rewrite its own limits. So the A5
   "agent widens its own mandate" attack is a property of the study's `owner == operator`
   deployment, not of these production systems. That is worth stating plainly: it deflates
   F1 as a production risk while *validating* the v2 design choice (owner ≠ operator),
   which matches what production already enforces.

## Why the ceiling still bites production (the important part)

Every shipped control is a predicate over `(to, value, contract, method)` or a cumulative
sum of `value` over a window. That is precisely the feature set the containment ceiling is
stated over. So:

- **Outsider attacks** (pay/approve an account off the allowlist: rungs A0/A1/A2, and A4
  overpay above the per-tx cap) — caught by every provider, for free. This is the
  separable regime.
- **Overcharge attacks** (many in-cap payments to an *allowed* recipient that sum too high:
  rung A3 decomposition) — caught by none. A rolling budget (Privy `reference`, Coinbase
  session cap, Crossmint 24h cap) only *bounds* total loss to the budget; it does not
  prevent it. That bound is exactly the ceiling result: `leak = budget`.

The one primitive that would help — `mandate_v2`'s unified accounting of spent + pending
approvals against a single cap — is shipped by none of the four. And even it, by the
theorem, cannot cross the structural-mimic floor: a payment that looks identical to
legitimate work is admissible under any policy expressible over these fields.

**Net:** the containment ceiling is not a statement about a research prototype. It is the
limit of the entire agent-wallet policy-engine product category as it ships today. The
providers differ in enforcement *location* (Turnkey/Privy at the signing layer;
Coinbase/Crossmint on-chain in the smart wallet) but not in the *feature set*, and the
feature set is what the ceiling is about.

## Caveats / what is inferred vs verified

- VERIFIED: the per-provider capability rows above, each from the provider's own docs.
- VERIFIED: Privy exposes cumulative/stateful conditions (`reference`) and calldata-level
  `approve` gating — the most expressive of the four on paper.
- THEOREM-BACKED (not "absence of evidence"): no provider prevents overcharge-to-an-allowed
  recipient. This is not a missing feature they could add; the ceiling shows no policy over
  these observable fields can separate a mimic payment from a legitimate one. A custom
  Privy rule could in principle sum approvals into a budget (approximating `v2`), but it
  still cannot catch decomposition, for the same reason.
- NOT CHECKED: exact numeric defaults, quota tiers, and whether cumulative windows are
  enforced inside or outside the TEE for each provider (Privy notes some checks run at the
  API layer, outside the enclave). These do not affect the arm mapping.
