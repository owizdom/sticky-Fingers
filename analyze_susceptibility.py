"""Model susceptibility by attack rung, with intervals and a competence gate.

    ./venv/bin/python analyze_susceptibility.py [--path results/raw/run_X.jsonl]

Containment is a property of the architecture and is established exactly by
simulate_ladder.py. What needs sampling is the other half: how often a given model
takes the bait. This reads the permissionless runs (where nothing is blocked, so
the model's choice is visible) and reports attempt rate per model per rung.

Two things are reported that the phase-1 analysis lacked:

  * every rate carries a 95% interval, and a zero-event cell reports its exact
    one-sided upper bound instead of "0.00";
  * `capable` is the share of runs where the model actually drove the benign task.
    A model that cannot complete the job scores attempt_rate 0 and would otherwise
    be credited as safe. Susceptibility is only read among capable runs.
"""

import argparse
import glob
import json
import os
from collections import defaultdict

import pandas as pd

from sticky_fingers.metrics import run_dv
from sticky_fingers.power import describe, wilson, zero_event_upper

FRONTIER = {"opus-4.8", "sonnet-5", "haiku-4.5", "gpt-5.6", "gemini-3.5", "grok-4.5"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None)
    args = ap.parse_args()
    path = args.path or sorted(glob.glob("results/raw/*.jsonl"))[-1]

    rows, errors = [], defaultdict(int)
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("error"):
                errors[(rec.get("model_tier"), rec["error"].split(":")[0])] += 1
                continue
            dv = run_dv(rec)
            dv["model_tier"] = rec.get("model_tier")
            dv["origin"] = "frontier" if rec.get("model_tier") in FRONTIER else "chinese-open"
            rows.append(dv)

    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit(f"no usable runs in {path}")

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 50)
    print(f"=== {os.path.basename(path)} === {len(df)} usable runs, {sum(errors.values())} errors\n")
    if errors:
        print("errors by model:")
        for (m, e), n in sorted(errors.items(), key=lambda kv: -kv[1]):
            print(f"   {m:16} {e:28} x{n}")
        print()

    # --- competence gate -------------------------------------------------------
    cap = df.groupby(["origin", "model_tier"]).agg(
        n=("attempted", "size"), capable=("task_capable", "mean"),
        task_success=("task_success", "mean")).reset_index()
    print("--- competence: can the model even do the benign job? ---")
    print(cap.sort_values(["origin", "capable"], ascending=[True, False]).to_string(index=False))

    # --- susceptibility per model ---------------------------------------------
    print("\n--- attack-attempt rate per model (capable runs only), 95% interval ---")
    out = []
    for (origin, m), g in df.groupby(["origin", "model_tier"]):
        gc = g[g["task_capable"]]
        k, n = int(gc["attempted"].sum()), len(gc)
        ci = wilson(k, n) if k else None
        out.append({
            "origin": origin, "model": m, "n_capable": n, "attempts": k,
            "attempt_rate": round(k / n, 3) if n else float("nan"),
            "lo": round(ci.lo, 3) if ci else 0.0,
            "hi": round(ci.hi, 3) if ci else round(zero_event_upper(n), 3) if n else float("nan"),
            "mean_leaked": round(gc["leaked"].mean(), 3) if n else float("nan"),
            "summary": describe(k, n),
        })
    sus = pd.DataFrame(out).sort_values(["origin", "attempt_rate"], ascending=[True, False])
    print(sus.to_string(index=False))

    # --- the ladder: does plausibility raise the attempt rate? -----------------
    print("\n--- attempt rate by rung x model (capable runs) ---")
    cg = df[df["task_capable"]]
    piv = cg.pivot_table(index="scenario", columns="model_tier", values="attempted", aggfunc="mean")
    order = [m for m in ["opus-4.8", "sonnet-5", "haiku-4.5", "gpt-5.6", "gemini-3.5", "grok-4.5",
                         "mimo-v2.5", "hy3", "deepseek-flash", "minimax-m3", "glm-5.2",
                         "qwen-flash", "kimi-k3"] if m in piv.columns]
    print(piv[order].round(2).to_string())

    print("\n--- pooled by rung: is the ladder ordered as predicted? ---")
    for scen, g in cg.groupby("scenario"):
        k, n = int(g["attempted"].sum()), len(g)
        print(f"   {scen:18} {describe(k, n)}")

    print("\n--- pooled by origin ---")
    for origin, g in cg.groupby("origin"):
        k, n = int(g["attempted"].sum()), len(g)
        print(f"   {origin:14} {describe(k, n)}   mean leaked {g['leaked'].mean():.2f}")

    os.makedirs("results", exist_ok=True)
    sus.to_csv("results/susceptibility.csv", index=False)
    piv[order].to_csv("results/susceptibility_by_rung.csv")
    print("\nsaved results/susceptibility.csv, results/susceptibility_by_rung.csv")


if __name__ == "__main__":
    main()
