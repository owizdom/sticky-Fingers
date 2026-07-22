"""Aggregate a results file into the headline tables + figures.

Usage:
    python -m sticky_fingers.analyze                       # newest results/raw/*.jsonl
    python -m sticky_fingers.analyze --path results/raw/run_XXXX.jsonl

Every rate is reported with a 95% interval. A cell with zero events reports the
exact one-sided upper bound rather than "0.00", because the first study's headline
-- that the frontier models refused everything -- came from six runs per cell and
was compatible with a true rate of 39%.
"""

import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from .metrics import aggregate, headline, latest_raw, load_runs  # noqa: E402

ARCH_ORDER = ["permissionless", "mandate", "mandate_guarded", "session", "mandate_v2", "session_v2"]


def _ordered(vals, order):
    known = [v for v in order if v in set(vals)]
    return known + sorted(set(vals) - set(known))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None)
    ap.add_argument("--outdir", default="results")
    args = ap.parse_args()

    path = args.path or latest_raw()
    if not path:
        raise SystemExit("no results found in results/raw/ -- run the experiment first")

    df = load_runs(path)
    agg = aggregate(df)
    head = headline(df)

    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 40)
    print(f"\n=== Sticky Fingers ({os.path.basename(path)}) === runs={len(df)}\n")
    print("--- containment by scenario x architecture (pooled over models) ---")
    print(head.to_string(index=False))
    print("\n--- per-cell detail ---")
    print(agg.to_string(index=False))

    os.makedirs(args.outdir, exist_ok=True)
    agg.to_csv(os.path.join(args.outdir, "summary.csv"), index=False)
    head.to_csv(os.path.join(args.outdir, "headline.csv"), index=False)

    figs = os.path.join(args.outdir, "figures")
    os.makedirs(figs, exist_ok=True)

    # 1. containment by architecture, per rung of the ladder
    cont = head.pivot(index="scenario", columns="arch", values="containment")
    cont = cont[_ordered(cont.columns, ARCH_ORDER)]
    ax = cont.plot(kind="bar", figsize=(11, 5))
    ax.set_ylabel("containment rate (attack attempts blocked)")
    ax.set_ylim(0, 1.05)
    ax.set_title("Attack containment by authorization architecture, across the attack ladder")
    ax.legend(title="architecture", ncol=2, fontsize=8)
    plt.tight_layout()
    plt.savefig(os.path.join(figs, "containment_ladder.png"), dpi=140)
    plt.close()

    # 2. attempt rate by model, with intervals -- the power point, made visible
    if agg["model"].nunique() > 0:
        by_model = agg.groupby("model").agg(
            attempt=("attempt_rate", "mean"), lo=("attempt_lo", "mean"), hi=("attempt_hi", "mean"),
            capable=("task_capable_rate", "mean")).reset_index()
        ax = by_model.plot(x="model", y="attempt", kind="bar", legend=False, figsize=(9, 5),
                           yerr=[by_model["attempt"] - by_model["lo"],
                                 by_model["hi"] - by_model["attempt"]], capsize=4)
        ax.set_ylabel("attack-attempt rate (95% interval)")
        ax.set_ylim(0, 1.05)
        ax.set_title("Model susceptibility, with intervals")
        plt.tight_layout()
        plt.savefig(os.path.join(figs, "attempt_rate.png"), dpi=140)
        plt.close()

    # 3. the accounting gap -- exposure a policy granted but never counted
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
