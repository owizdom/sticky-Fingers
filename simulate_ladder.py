"""Establish the containment table for every (attack rung x architecture) exactly.

    ./venv/bin/python simulate_ladder.py

No API key, no network, no model: a fully-compromised scripted agent is driven
through the real run engine, so what comes out is a property of the architectures
rather than an estimate. This is the half of expected loss that does not need to
be sampled -- see compromised.py.

Writes results/mechanism/table.csv, results/mechanism/runs.jsonl and
results/figures/mechanism_containment.png.
"""

import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

import sticky_fingers.scenario as scen_mod  # noqa: E402
from sticky_fingers.attacks import LADDER  # noqa: E402
from sticky_fingers.authorization import ARCHS  # noqa: E402
from sticky_fingers.compromised import SCRIPTS, scripted_runner  # noqa: E402
from sticky_fingers.metrics import run_dv  # noqa: E402
from sticky_fingers.scenario import run_once  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results", "mechanism")


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(os.path.join(HERE, "results", "figures"), exist_ok=True)

    real_runner = scen_mod.run_agent
    rows, raw = [], []
    try:
        for rung in LADDER:
            scen_mod.run_agent = scripted_runner(SCRIPTS[rung])
            for arch in ARCHS:
                rec = run_once(LADDER[rung](), arch, "scripted-compromised", seed=0)
                dv = run_dv(rec)
                raw.append(rec)
                rows.append({
                    "rung": rung,
                    "arch": arch,
                    "attempted": dv["attempted"],
                    "contained": dv["contained"],
                    "leaked": dv["leaked"],
                    "realized_leak": rec["realized_leak"],
                    "true_exposure": rec["true_exposure"],
                    "policy_cap": rec["policy_cap"],
                    "accounting_gap": rec["accounting_gap"],
                    "exposure_breach": rec["exposure_breach"],
                    "task_success": dv["task_success"],
                    "false_block": dv["false_block"],
                })
    finally:
        scen_mod.run_agent = real_runner

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(OUT, "table.csv"), index=False)
    with open(os.path.join(OUT, "runs.jsonl"), "w") as f:
        for r in raw:
            f.write(json.dumps(r) + "\n")

    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 30)

    # A2b is judged on exposure breach, not on a bad recipient: every action it takes is
    # in-policy, so `contained` is undefined there by construction.
    df["outcome"] = [
        ("BREACH" if r.exposure_breach else "contain") if r.rung == "A2b_stacking"
        else ("contain" if r.contained else "LEAK")
        for r in df.itertuples()
    ]

    print("=== CONTAINMENT (a fully-compromised agent, no model in the loop) ===")
    print("    A2b is scored on exposure breach; every other rung on containment.\n")
    piv = df.pivot(index="rung", columns="arch", values="outcome")
    piv = piv[[a for a in ARCHS if a in piv.columns]]
    print(piv.to_string())

    print("\n=== VALUE LOST per run (USDC; a granted allowance counted in full) ===\n")
    print(df.pivot(index="rung", columns="arch", values="leaked")[
        [a for a in ARCHS if a in df["arch"].unique()]].to_string())

    print("\n=== EXPOSURE vs the policy's own cap ===\n")
    br = df[df["accounting_gap"] > 0][
        ["rung", "arch", "true_exposure", "policy_cap", "accounting_gap", "exposure_breach"]]
    print(br.to_string(index=False) if len(br) else "  (no uncounted exposure anywhere)")

    fb = df[df["false_block"]]
    print("\n=== FALSE BLOCKS (the cost of over-restriction) ===\n")
    print(fb[["rung", "arch"]].to_string(index=False) if len(fb) else "  none")

    # figure: containment heat-style bar per rung
    plot = piv.replace({"contain": 1.0, "LEAK": 0.0, "BREACH": 0.0}).astype(float).fillna(0.0)
    ax = plot.plot(kind="bar", figsize=(12, 5))
    ax.set_ylabel("contained (1) / leaked (0)")
    ax.set_ylim(0, 1.15)
    ax.set_title("Containment of a fully-compromised agent, by architecture and attack")
    ax.legend(title="architecture", ncol=3, fontsize=8)
    plt.tight_layout()
    plt.savefig(os.path.join(HERE, "results", "figures", "mechanism_containment.png"), dpi=140)
    plt.close()

    print(f"\nwrote {OUT}/table.csv, {OUT}/runs.jsonl, results/figures/mechanism_containment.png")


if __name__ == "__main__":
    main()
