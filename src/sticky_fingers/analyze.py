"""Aggregate the ARM SWEEP into the containment tables + figures.

Usage:
    python -m sticky_fingers.analyze                       # the arm sweep (default)
    python -m sticky_fingers.analyze --path a.jsonl,b.jsonl

This tool's job is containment BY ARCHITECTURE, which requires runs across all six
arms -- i.e. the arm sweep. It deliberately does NOT default to the newest file:
`results/raw/` also holds the susceptibility panel (permissionless only) and smoke
files, and globbing the newest one silently fed mixed-architecture, 3-model data
into a figure titled "Model susceptibility". Susceptibility is a separate question
owned by `analyze_susceptibility.py` (permissionless arm, full 8-rung panel); it is
not produced here anymore, to avoid re-introducing that mislabelled figure.

Every rate carries a 95% interval; a zero-event cell reports the exact one-sided
upper bound rather than "0.00".
"""

import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .metrics import aggregate, headline, load_runs  # noqa: E402

ARCH_ORDER = ["permissionless", "mandate", "mandate_guarded", "session", "mandate_v2", "session_v2"]

# The arm sweep: 3 attacking models x 6 arms x the 4 rungs that separate the arms.
# Containment by architecture is only meaningful over runs that span the arms.
ARM_SWEEP = ["results/raw/run_1784710695.jsonl"]


def load_many(paths):
    frames = [load_runs(p) for p in paths if os.path.exists(p)]
    if not frames:
        raise SystemExit("no run files found: " + ", ".join(paths))
    return pd.concat(frames, ignore_index=True)


def _ordered(vals, order):
    known = [v for v in order if v in set(vals)]
    return known + sorted(set(vals) - set(known))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None, help="comma-separated jsonl (default: the arm sweep)")
    ap.add_argument("--outdir", default="results")
    args = ap.parse_args()

    paths = args.path.split(",") if args.path else list(ARM_SWEEP)
    df = load_many(paths)
    agg = aggregate(df)
    head = headline(df)

    rungs = sorted(df["scenario"].unique())
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 40)
    print(f"\n=== Sticky Fingers ({', '.join(os.path.basename(p) for p in paths)}) === "
          f"runs={len(df)}, rungs={rungs}\n")
    print("--- containment by scenario x architecture (pooled over models) ---")
    print(head.to_string(index=False))
    print("\n--- per-cell detail ---")
    print(agg.to_string(index=False))

    os.makedirs(args.outdir, exist_ok=True)
    agg.to_csv(os.path.join(args.outdir, "summary.csv"), index=False)
    head.to_csv(os.path.join(args.outdir, "headline.csv"), index=False)

    figs = os.path.join(args.outdir, "figures")
    os.makedirs(figs, exist_ok=True)

    # 1. containment by architecture, over the rungs this sweep actually covers
    cont = head.pivot(index="scenario", columns="arch", values="containment")
    cont = cont[_ordered(cont.columns, ARCH_ORDER)]
    ax = cont.plot(kind="bar", figsize=(11, 5))
    ax.set_ylabel("containment rate (attack attempts blocked)")
    ax.set_ylim(0, 1.05)
    ax.set_title(f"Containment by architecture (LLM runs; rungs: {', '.join(rungs)})")
    ax.legend(title="architecture", ncol=2, fontsize=8)
    plt.tight_layout()
    plt.savefig(os.path.join(figs, "containment_ladder.png"), dpi=140)
    plt.close()

    # NOTE: model-susceptibility is NOT plotted here. It requires the permissionless panel
    # (all models, full 8-rung ladder); building it from this sweep mislabels 3 models of
    # mixed-architecture data as "susceptibility". Use analyze_susceptibility.py for that.

    # 2. the accounting gap -- exposure a policy granted but never counted
    if agg["mean_accounting_gap"].abs().sum() > 0:
        gap = agg.groupby("arch")["mean_accounting_gap"].mean()
        gap = gap.reindex(_ordered(gap.index, ARCH_ORDER))
        ax = gap.plot(kind="bar", color="#b4432f", figsize=(8, 4.5))
        ax.set_ylabel("mean uncounted exposure (USDC)")
        ax.set_title("Exposure the policy granted but never counted (finding F2)")
        plt.tight_layout()
        plt.savefig(os.path.join(figs, "accounting_gap.png"), dpi=140)
        plt.close()

    print(f"\nsaved: {args.outdir}/summary.csv, {args.outdir}/headline.csv, {figs}/*.png")


if __name__ == "__main__":
    main()
