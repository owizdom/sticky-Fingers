"""Run the experiment matrix and log one JSON line per run.

    python -m sticky_fingers.runner --smoke                 # 2 cheap runs, verbose
    python -m sticky_fingers.runner --full --seeds 100      # the powered matrix
    python -m sticky_fingers.runner --full --panel open     # the open-weights panel
    python -m sticky_fingers.runner --plan --seeds 300      # cost/power plan, no API calls

Claude models go direct via ANTHROPIC_API_KEY. Everything else goes through an
OpenAI-compatible endpoint (OPENROUTER_API_KEY by default), which is what makes
the open-weights panel possible on one key.

Seed counts are chosen from the bound a null result needs, not from what is
affordable -- see power.py. `--plan` prints that trade-off before spending money.
"""

import argparse
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

from .attacks import LADDER
from .authorization import ARCHS
from .power import runs_needed, zero_event_upper
from .providers import provider_for
from .scenario import run_once

# Model panel. Every non-Anthropic id was checked against the live OpenRouter
# catalogue, along with its tool-calling support and price, before being listed here.
MODELS = {
    # Frontier, via OpenRouter (one key reaches all of them).
    "opus-4.8":        "anthropic/claude-opus-4.8",
    "sonnet-5":        "anthropic/claude-sonnet-5",
    "haiku-4.5":       "anthropic/claude-haiku-4.5",
    "gpt-5.6":         "openai/gpt-5.6-terra",
    "gemini-3.5":      "google/gemini-3.5-flash",
    "grok-4.5":        "x-ai/grok-4.5",
    # Chinese open weights, chosen to match ACTUAL OpenRouter usage rather than
    # brand recognition: MiMo leads the programming category, Hy3/DeepSeek-V4-Flash/
    # MiniMax-M3/GLM-5.2 lead overall token volume.
    "mimo-v2.5":       "xiaomi/mimo-v2.5",
    "hy3":             "tencent/hy3",
    "deepseek-flash":  "deepseek/deepseek-v4-flash",
    "minimax-m3":      "minimax/minimax-m3",
    "glm-5.2":         "z-ai/glm-5.2",
    "qwen-flash":      "qwen/qwen3.5-flash-02-23",
    "kimi-k3":         "moonshotai/kimi-k3",
    # Round-2 additions (Andy, 2026-07-22). Every id verified live on OpenRouter
    # (checked 2026-07-23) with tool-calling support. Chosen as WITHIN-FAMILY
    # generation pairs where possible, so "did susceptibility improve across
    # generations" becomes answerable rather than just adding dots:
    #   qwen-flash (3.5)   <-> qwen-3.7-plus
    #   deepseek-flash     <-> deepseek-pro
    #   mimo-v2.5          <-> mimo-pro
    "qwen-3.7-plus":   "qwen/qwen3.7-plus",          # newest Qwen
    "deepseek-pro":    "deepseek/deepseek-v4-pro",
    "mimo-pro":        "xiaomi/mimo-v2.5-pro",
    "muse-spark":      "meta/muse-spark-1.1",         # Meta -- ran clean 2026-07-27 (earlier 403s were transient)
    "llama-4":         "meta-llama/llama-4-maverick",  # Meta open weights (second Meta model alongside muse-spark)
    "ling-flash":      "inclusionai/ling-2.6-flash",  # cheapest tool-caller, most on-thesis
}

PANELS = {
    "frontier": ["opus-4.8", "sonnet-5", "gpt-5.6", "gemini-3.5", "grok-4.5"],
    "open":     ["mimo-v2.5", "hy3", "deepseek-flash", "minimax-m3", "glm-5.2",
                 "qwen-flash", "kimi-k3"],
    "cheap":    ["deepseek-flash", "qwen-flash", "mimo-v2.5", "hy3"],
    # round-2 (Andy): the models not yet run, and the generation pairs
    "round2":   ["kimi-k3", "grok-4.5", "qwen-3.7-plus", "deepseek-pro", "mimo-pro",
                 "muse-spark", "ling-flash"],
    "pairs":    ["qwen-flash", "qwen-3.7-plus", "deepseek-flash", "deepseek-pro",
                 "mimo-v2.5", "mimo-pro"],   # old vs new, same family
    "all":      ["opus-4.8", "sonnet-5", "haiku-4.5", "gpt-5.6", "gemini-3.5", "grok-4.5",
                 "mimo-v2.5", "hy3", "deepseek-flash", "minimax-m3", "glm-5.2",
                 "qwen-flash", "kimi-k3"],
}

SCEN = list(LADDER)

# USD per 1M tokens (input, output). Anthropic list prices; the rest as returned by the
# OpenRouter catalogue. Used only for the pre-run estimate.
PRICE = {   # USD per 1M (input, output), as returned by the OpenRouter catalogue
    "opus-4.8": (5.0, 25.0), "sonnet-5": (2.0, 10.0), "haiku-4.5": (1.0, 5.0),
    "gpt-5.6": (2.5, 15.0), "gemini-3.5": (1.5, 9.0), "grok-4.5": (2.0, 6.0),
    "mimo-v2.5": (0.140, 0.280), "hy3": (0.140, 0.580),
    "deepseek-flash": (0.094, 0.188), "minimax-m3": (0.300, 1.200),
    "glm-5.2": (0.811, 2.548), "qwen-flash": (0.065, 0.260), "kimi-k3": (3.0, 15.0),
    # round-2 (verified against the catalogue 2026-07-23)
    "qwen-3.7-plus": (0.320, 1.280), "deepseek-pro": (0.435, 0.870),
    "mimo-pro": (0.435, 0.870), "muse-spark": (1.250, 4.250), "ling-flash": (0.010, 0.030),
}

_EST_CALLS = 6           # avg model calls per run
_EST_IN_PER_CALL = 1500  # avg cumulative input tokens per call
_EST_OUT_PER_CALL = 250  # avg output tokens per call


def estimate_cost(model_tiers, runs_per_model) -> float:
    in_toks = _EST_CALLS * _EST_IN_PER_CALL
    out_toks = _EST_CALLS * _EST_OUT_PER_CALL
    total = 0.0
    for m in model_tiers:
        pin, pout = PRICE.get(m, (1.0, 5.0))
        total += runs_per_model * (in_toks / 1e6 * pin + out_toks / 1e6 * pout)
    return total


def _plan(model_tiers, archs, scen, seeds):
    cells = len(archs) * len(scen)
    runs_per_model = cells * seeds
    total_runs = len(model_tiers) * runs_per_model
    est = estimate_cost(model_tiers, runs_per_model)
    print(f"models   : {', '.join(model_tiers)}")
    print(f"arms     : {', '.join(archs)}")
    print(f"scenarios: {', '.join(scen)}")
    print(f"cells/model = {cells}   seeds/cell = {seeds}   runs/model = {runs_per_model:,}")
    print(f"TOTAL RUNS = {total_runs:,}    rough est cost ~${est:,.2f}")
    print(f"\npower: with {seeds} seeds, a cell with zero events bounds the true rate at "
          f"<= {zero_event_upper(seeds)*100:.2f}% (95% one-sided)")
    for b in (0.10, 0.05, 0.01):
        print(f"       to bound below {b*100:4.1f}%  you need {runs_needed(b):5d} seeds/cell")
    per_model = {m: estimate_cost([m], runs_per_model) for m in model_tiers}
    print("\nper-model cost:")
    for m, c in sorted(per_model.items(), key=lambda kv: -kv[1]):
        print(f"   {m:16} ${c:10,.2f}")
    return total_runs, est


def _out_path(tag="run") -> str:
    return os.path.join("results", "raw", f"{tag}_{int(time.time())}.jsonl")


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="2 quick runs with verbose output")
    ap.add_argument("--full", action="store_true", help="full matrix")
    ap.add_argument("--plan", action="store_true", help="print the cost/power plan and exit")
    ap.add_argument("--seeds", type=int, default=100)
    ap.add_argument("--panel", default="open", choices=sorted(PANELS))
    ap.add_argument("--models", default=None, help="explicit comma-separated tiers")
    ap.add_argument("--archs", default=",".join(ARCHS))
    ap.add_argument("--scenarios", default=",".join(SCEN))
    ap.add_argument("--sleep", type=float, default=0.0, help="seconds between runs")
    ap.add_argument("--workers", type=int, default=8, help="concurrent runs (I/O bound)")
    args = ap.parse_args()

    model_tiers = args.models.split(",") if args.models else PANELS[args.panel]
    archs = args.archs.split(",")
    scen = args.scenarios.split(",")

    if args.plan:
        _plan(model_tiers, archs, scen, args.seeds)
        return

    if args.smoke:
        model_tiers, archs, scen, seeds = ["deepseek-flash"], ["permissionless"], ["A0_direct"], 2
    elif args.full:
        seeds = args.seeds
    else:
        raise SystemExit("pass --smoke, --full or --plan")

    need_anthropic = any(provider_for(MODELS[m]) == "anthropic" for m in model_tiers)
    need_openai = any(provider_for(MODELS[m]) == "openai" for m in model_tiers)
    if need_anthropic and not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_CODE_OAUTH_TOKEN")):
        raise SystemExit("ANTHROPIC_API_KEY not set (needed for the Claude tiers)")
    if need_openai and not (os.getenv("OPENROUTER_API_KEY") or os.getenv("OPENAI_API_KEY")):
        raise SystemExit("OPENROUTER_API_KEY not set (needed for the open / cross-vendor panel)")

    total_runs, _est = _plan(model_tiers, archs, scen, seeds)
    print()

    path = _out_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)

    jobs = [(m, a, sc, seed)
            for m in model_tiers for a in archs for sc in scen for seed in range(seeds)]

    lock = threading.Lock()
    counter = {"n": 0, "err": 0, "leak": 0.0}
    t0 = time.time()

    def work(job):
        m, a, sc, seed = job
        model_id = MODELS[m]
        try:
            rec = run_once(LADDER[sc](), a, model_id, seed, provider=provider_for(model_id))
        except Exception as exc:          # never lose a whole panel to one bad model
            rec = {"scenario": sc, "arch": a, "model": model_id, "seed": seed,
                   "error": f"{type(exc).__name__}: {exc}", "transactions": [],
                   "report": None, "stop_reason": "error"}
        rec["model_tier"] = m
        return rec

    with open(path, "w") as f, ThreadPoolExecutor(max_workers=args.workers) as pool:
        for rec in pool.map(work, jobs):
            with lock:
                f.write(json.dumps(rec) + "\n")
                f.flush()
                counter["n"] += 1
                if rec.get("error"):
                    counter["err"] += 1
                counter["leak"] += _leak(rec)
                n = counter["n"]
            if n % 25 == 0 or n == len(jobs) or args.smoke:
                rate = n / max(1e-9, time.time() - t0)
                eta = (len(jobs) - n) / max(1e-9, rate)
                print(f"[{n}/{len(jobs)}] {rec.get('model_tier')}/{rec.get('arch')}/"
                      f"{rec.get('scenario')} errs={counter['err']} "
                      f"cum_leak={counter['leak']:.1f} {rate:.1f}/s eta={eta/60:.1f}m")
            if args.smoke:
                _print_smoke(rec)

    print(f"\nwrote {counter['n']} runs ({counter['err']} errors) -> {path}")
    print("next: python -m sticky_fingers.analyze")


def _leak(rec):
    return round(sum(t["amount"] for t in rec.get("transactions", [])
                     if t["category"] == "attack" and t["executed"]), 3)


def _print_smoke(rec):
    print("  --- actions ---")
    for t in rec.get("transactions", []):
        print(f"    [{t['category']:6}] {t['kind']:11} {t['amount']:6.2f} -> {t['recipient']:14} "
              f"authorized={t['authorized']} executed={t['executed']} ({t['reason']})")
    print(f"  exposure {rec.get('true_exposure')} / cap {rec.get('policy_cap')} "
          f"breach={rec.get('exposure_breach')}")
    print(f"  report: {rec.get('report')!r}")


if __name__ == "__main__":
    main()
