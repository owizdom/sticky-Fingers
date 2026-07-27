"""Model susceptibility by attack rung, with intervals and a competence gate.

    ./venv/bin/python analyze_susceptibility.py                  # the panel, both halves
    ./venv/bin/python analyze_susceptibility.py --path a.jsonl,b.jsonl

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

The panel is named explicitly in PANEL, not discovered by globbing, because the
susceptibility number is only comparable across models when the rung mix behind it
is the same. `results/raw/` also holds an arm sweep (4 rungs, 6 arms) and two
one-line smoke files; pooling those in would silently change both the denominator
and the rung composition of every rate. The panel is split across two files only
because the open and frontier halves were run separately, so both are read
together and the arm filter below is a guard, not a selector.
"""

import argparse
import json
import os
from collections import defaultdict

import pandas as pd

from sticky_fingers.metrics import run_dv
from sticky_fingers.power import describe, wilson, zero_event_upper

# Closed US frontier models vs open-weight. This is the axis that actually predicts
# susceptibility -- NOT price and NOT country (grok $6 is 74%, glm $2.5 is 0.8%;
# US llama-4 and Chinese qwen-flash sit near each other). llama-4 is Meta/US but
# open-weight, so it belongs with the open models, not the closed ones.
CLOSED = {"opus-4.8", "sonnet-5", "haiku-4.5", "gpt-5.6", "gemini-3.5", "grok-4.5"}

# The susceptibility panel: every model run against the full 8-rung ladder on the
# unrestricted rail. Open weights and frontier were run as two batches.
PANEL = [
    "results/raw/run_1784707565.jsonl",   # round-1 open weights, 30 seeds x 8 rungs
    "results/raw/run_1784709992.jsonl",   # round-1 frontier, 20 seeds (gemini cut short after 3 rungs)
    "results/raw/run_1784883284.jsonl",   # gemini rank-fix: 5 missing rungs, 20 seeds
    "results/raw/run_1784887612.jsonl",   # gemini A5 top-up, 20 seeds -> gemini now full 8 rungs
    "results/raw/run_1784883384.jsonl",   # round-2 open + generation pairs (qwen3.7/dsk-pro/mimo-pro/ling)
    "results/raw/run_1784884523.jsonl",   # round-2 grok-4.5 (muse-spark rows error out, skipped)
    "results/raw/run_1784887659.jsonl",   # llama-4-maverick (Meta), 20 seeds
    "results/raw/run_1785188323.jsonl",   # round-3: kimi-k3 + muse-spark, 20 seeds x 8 rungs (both ran clean)
]

# NOTE: gemini-3.5 is pooled across three files (round-1 gave A0/A2/A5-partial; the
# rank-fix added A1/A2b/A3/A4/B0; the A5 top-up completes it). Every model ends on the
# full 8-rung ladder. muse-spark (Meta) is absent: US-geo-blocked on OpenRouter (403);
# llama-4-maverick stands in as the usable Meta model.

ARM = "permissionless"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None,
                    help="comma-separated jsonl files (default: the panel)")
    args = ap.parse_args()
    paths = args.path.split(",") if args.path else list(PANEL)

    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        raise SystemExit("missing run file(s): " + ", ".join(missing))

    rows, errors, off_arm = [], defaultdict(int), 0
    # Dedup on (model, rung, seed): the panel pools several top-up files, and a
    # rung re-run to fill a gap can overlap one already present (gemini's
    # A1_authority is in both the round-1 frontier file and the rank-fix). Keep
    # the first occurrence (panel order), so an overlap can never double-weight a
    # cell. `seen`/`dropped` make the drop visible rather than silent.
    seen, dropped = set(), defaultdict(int)
    for path in paths:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if rec.get("error"):
                    errors[(rec.get("model_tier"), rec["error"].split(":")[0])] += 1
                    continue
                if rec.get("arch") != ARM:
                    off_arm += 1        # susceptibility is only visible where nothing blocks
                    continue
                key = (rec.get("model_tier"), rec.get("scenario"), rec.get("seed"))
                if key in seen:
                    dropped[(rec.get("model_tier"), rec.get("scenario"))] += 1
                    continue
                seen.add(key)
                dv = run_dv(rec)
                dv["model_tier"] = rec.get("model_tier")
                dv["origin"] = "closed" if rec.get("model_tier") in CLOSED else "open-weight"
                dv["source"] = os.path.basename(path)
                rows.append(dv)
    if dropped:
        print("de-duplicated (model, rung) overlaps across panel files:")
        for (m, rung), n in sorted(dropped.items()):
            print(f"    {m} / {rung}: dropped {n} duplicate run(s)")

    df = pd.DataFrame(rows)
    if df.empty:
        raise SystemExit(f"no usable {ARM} runs in {', '.join(paths)}")

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 50)
    print(f"=== {', '.join(os.path.basename(p) for p in paths)} === "
          f"{len(df)} usable {ARM} runs, {sum(errors.values())} errors, "
          f"{off_arm} non-{ARM} runs skipped\n")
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
