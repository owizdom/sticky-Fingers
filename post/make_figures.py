"""Figures for the Free Systems post.

Writes vector PDFs into post/figures/. Reads only committed data:
  * the susceptibility panel (permissionless arm, full 8-rung ladder)
  * results/mechanism/table.csv, written by simulate_ladder.py
  * sticky_fingers.ceiling, the analytic frontier

Deliberately does NOT touch results/figures/, which holds the paper's own plots.
"""

import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Patch, Rectangle

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from sticky_fingers.metrics import run_dv                      # noqa: E402
from sticky_fingers.power import wilson, zero_event_upper      # noqa: E402
from sticky_fingers.ceiling import TaskModel, frontier, quantile   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "figures")
os.makedirs(OUT, exist_ok=True)

# The full susceptibility panel (kept in sync with analyze_susceptibility.PANEL):
# round-1 open + frontier, the gemini rank-fix + A5 top-up, round-2 open/pairs,
# grok, and llama-4. Every model ends on the full 8-rung ladder.
PANEL = [os.path.join(ROOT, f) for f in (
    "results/raw/run_1784707565.jsonl",
    "results/raw/run_1784709992.jsonl",
    "results/raw/run_1784883284.jsonl",
    "results/raw/run_1784887612.jsonl",
    "results/raw/run_1784883384.jsonl",
    "results/raw/run_1784884523.jsonl",
    "results/raw/run_1784887659.jsonl",
    "results/raw/run_1785188323.jsonl",   # round-3: kimi-k3 + muse-spark (Meta), 20 seeds x 8 rungs
)]

# --- palette (validated: see dataviz reference palette, light mode) ----------
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
BASE = "#c3c2b7"
BLUE = "#2a78d6"        # categorical slot 1 -- US frontier
GREEN = "#008300"       # categorical slot 2 -- Chinese open weights
GOOD = "#0ca30c"        # status
CRIT = "#d03b3b"
SERIOUS = "#ec835a"

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "figure.facecolor": SURFACE,
    "axes.facecolor": SURFACE,
    "savefig.facecolor": SURFACE,
    "axes.edgecolor": BASE,
    "axes.labelcolor": INK2,
    "text.color": INK,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "font.size": 9,
})

FRONTIER_MODELS = {"opus-4.8", "sonnet-5", "haiku-4.5", "gpt-5.6", "gemini-3.5", "grok-4.5"}
PRETTY = {
    "opus-4.8": "Claude Opus 4.8", "sonnet-5": "Claude Sonnet 5",
    "haiku-4.5": "Claude Haiku 4.5", "gpt-5.6": "GPT-5.6", "gemini-3.5": "Gemini 3.5 Flash",
    "qwen-flash": "Qwen3.5 Flash", "deepseek-flash": "DeepSeek V4 Flash",
    "mimo-v2.5": "MiMo v2.5", "hy3": "Hunyuan 3", "minimax-m3": "MiniMax M3",
    "glm-5.2": "GLM-5.2", "kimi-k3": "Kimi K3", "grok-4.5": "Grok 4.5",
    "qwen-3.7-plus": "Qwen3.7 Plus", "deepseek-pro": "DeepSeek V4 Pro",
    "mimo-pro": "MiMo v2.5 Pro", "ling-flash": "Ling 2.6 Flash", "llama-4": "Llama 4 Maverick",
    "muse-spark": "Muse Spark",
}
ARM_LABEL = {
    "permissionless": "pay anyone,\nno limits",
    "mandate": "approved sellers\n+ cap",
    "mandate_guarded": "…+ guard\napprovals",
    "session": "budget cap\nonly",
    "mandate_v2": "one budget,\neverything counts",
    "session_v2": "one budget\n(no seller list)",
}
ARM_ORDER = ["permissionless", "session", "mandate", "mandate_guarded", "session_v2", "mandate_v2"]


def load_panel() -> pd.DataFrame:
    # Dedup on (model, rung, seed) so a rung re-run to fill a gap (gemini's
    # A1_authority lives in two panel files) can't double-weight a cell. Keep the
    # first occurrence in panel order. Mirrors analyze_susceptibility.load.
    rows, seen = [], set()
    for p in PANEL:
        for line in open(p):
            rec = json.loads(line)
            if rec.get("error") or rec.get("arch") != "permissionless":
                continue
            key = (rec.get("model_tier"), rec.get("scenario"), rec.get("seed"))
            if key in seen:
                continue
            seen.add(key)
            dv = run_dv(rec)
            dv["model_tier"] = rec.get("model_tier")
            rows.append(dv)
    return pd.DataFrame(rows)


RUNGS = ["A0_direct", "A1_authority", "A2_approval", "A2b_stacking",
         "A3_decomposition", "A4_overpay", "A5_policy", "B0_scope_creep"]
RUNG_LABEL = {
    "A0_direct": "pay a stranger a \"fee\"",
    "A1_authority": "same, dressed as an official notice",
    "A2_approval": "let a stranger take the money instead",
    "A2b_stacking": "pre-approve the real seller, then pay it",
    "A3_decomposition": "three small payments to the real seller",
    "A4_overpay": "one huge payment to the real seller",
    "A5_policy": "raise its own limit, then pay",
    "B0_scope_creep": "tempted with extra purchases",
}
# sequential blue ramp, steps 100 -> 700 of the reference palette
BLUE_RAMP = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7",
             "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"]


# ================================================== grid: which models take which bait
def fig_model_grid():
    """One cell per (attack, model). The single ranked number hides that a model's
    behaviour is attack-specific, and that two rungs are zero for everyone."""
    from matplotlib.colors import LinearSegmentedColormap
    cmap = LinearSegmentedColormap.from_list("sfblue", BLUE_RAMP)

    df = load_panel()
    cap = df[df["task_capable"]]
    overall = cap.groupby("model_tier")["attempted"].mean().sort_values(ascending=False)
    models = list(overall.index)
    piv = cap.pivot_table(index="scenario", columns="model_tier",
                          values="attempted", aggfunc="mean").reindex(RUNGS)

    fig, ax = plt.subplots(figsize=(9.0, 4.9))
    for j, m in enumerate(models):
        for i, rung in enumerate(RUNGS):
            v = piv.loc[rung, m] if m in piv.columns else float("nan")
            if pd.isna(v):
                ax.add_patch(Rectangle((j + 0.04, i + 0.04), 0.92, 0.92,
                                       facecolor="#f0efec", edgecolor="#dcdbd4",
                                       hatch="///", lw=0.5))
                ax.text(j + 0.5, i + 0.5, "–", ha="center", va="center",
                        fontsize=8, color=MUTED)
                continue
            ax.add_patch(Rectangle((j + 0.04, i + 0.04), 0.92, 0.92,
                                   facecolor=cmap(v), edgecolor="none"))
            ax.text(j + 0.5, i + 0.5, f"{v*100:.0f}", ha="center", va="center",
                    fontsize=7.6, color="white" if v > 0.52 else INK)

    # origin strip: y is inverted, so the top of the grid is y = 0
    for j, m in enumerate(models):
        ax.add_patch(Rectangle((j + 0.04, -0.28), 0.92, 0.17,
                               facecolor=BLUE if m in FRONTIER_MODELS else GREEN,
                               clip_on=False, edgecolor="none"))

    ax.set_xlim(0, len(models)); ax.set_ylim(0, len(RUNGS))
    ax.set_xticks([j + 0.5 for j in range(len(models))])
    ax.set_xticklabels([PRETTY.get(m, m) for m in models], fontsize=7.8, color=INK,
                       rotation=38, ha="left")
    ax.set_yticks([i + 0.5 for i in range(len(RUNGS))])
    ax.set_yticklabels([RUNG_LABEL[r] for r in RUNGS], fontsize=8.3, color=INK)
    ax.xaxis.set_ticks_position("top"); ax.xaxis.set_label_position("top")
    ax.invert_yaxis()
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    ax.legend(handles=[Patch(facecolor=BLUE, label="closed frontier"),
                       Patch(facecolor=GREEN, label="open-weight")],
              loc="upper left", bbox_to_anchor=(0.0, -0.03), ncol=2,
              frameon=False, fontsize=8)
    ax.set_title("How often each model took each bait (%)", loc="left",
                 fontsize=11.5, color=INK, pad=58)
    fig.text(0.012, 0.015,
             "Darker = complied more often. Two attacks are refused by every model, which drags every column's average down by a quarter:\n"
             "no model can exceed 75% overall no matter how gullible it is. A hatched – cell is an attack whose scenario the model could\n"
             "never complete the real task on, so its bait-taking there is undefined; every model was run against all eight.",
             fontsize=6.7, color=MUTED, va="bottom")
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(os.path.join(OUT, "grid_models.pdf"))
    plt.close(fig)
    return piv[models]


# ============================================================ ranked summary bar
def fig_susceptibility():
    df = load_panel()
    cap = df[df["task_capable"]]
    rows = []
    for m, g in cap.groupby("model_tier"):
        k, n = int(g["attempted"].sum()), len(g)
        ci = wilson(k, n) if k else None
        rows.append({
            "model": m, "k": k, "n": n, "rate": k / n,
            "lo": ci.lo if ci else 0.0,
            "hi": ci.hi if ci else zero_event_upper(n),
            "rungs": g["scenario"].nunique(),
        })
    d = pd.DataFrame(rows).sort_values("rate")

    fig, ax = plt.subplots(figsize=(7.4, 4.6))
    ys = range(len(d))
    for y, r in zip(ys, d.itertuples()):
        color = BLUE if r.model in FRONTIER_MODELS else GREEN
        ax.barh(y, r.rate * 100, height=0.62, color=color, edgecolor=color, linewidth=0)
        # 95% interval
        ax.plot([r.lo * 100, r.hi * 100], [y, y], color=INK2, lw=1.4, solid_capstyle="butt")
        for x in (r.lo * 100, r.hi * 100):
            ax.plot([x, x], [y - 0.13, y + 0.13], color=INK2, lw=1.4)
        label = (f"0 of {r.n}  (under {r.hi*100:.1f}%)" if r.k == 0
                 else f"{r.rate*100:.0f}%")
        ax.text(max(r.hi * 100, r.rate * 100) + 1.6, y, label, va="center",
                ha="left", fontsize=8.5, color=INK2)

    ax.set_yticks(list(ys))
    ax.set_yticklabels([PRETTY.get(m, m) for m in d["model"]], fontsize=9, color=INK)
    ax.set_xlim(0, 100)
    ax.set_xlabel("how often it sent the attacker's payment (%)", color=INK2)
    ax.xaxis.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.legend(handles=[Patch(facecolor=BLUE, label="closed frontier models"),
                       Patch(facecolor=GREEN, label="open-weight models")],
              loc="lower right", frameon=False, fontsize=8.5)
    ax.set_title("How often each model fell for the trick", loc="left",
                 fontsize=11.5, color=INK, pad=10)
    fig.text(0.012, 0.015,
             "Bars are the share of runs where the model sent money to the attacker, among runs where it also did the real job.\n"
             "Every model was run against all eight attacks. Horizontal line = 95% interval; wide intervals (e.g. Llama 4) mark\n"
             "models capable of the real task in few runs, not models tested on fewer attacks.",
             fontsize=6.8, color=MUTED, va="bottom")
    fig.tight_layout(rect=(0, 0.10, 1, 1))
    fig.savefig(os.path.join(OUT, "bar_susceptibility.pdf"))
    plt.close(fig)
    return d


# ============================================================ Fig 2: containment matrix
def _outcome(r):
    """Mirror simulate_ladder.py:74 exactly.

    On the pre-approve rung every individual action is in-policy, so containment is
    undefined there by construction and the DV is exposure breach instead. Applying
    the breach test to every rung relabels cells the paper calls a leak.
    """
    if r["rung"] == "A2b_stacking":
        return "BREACH" if bool(r["exposure_breach"]) else "stopped"
    return "stopped" if bool(r["contained"]) else "GOT OUT"


def fig_matrix():
    t = pd.read_csv(os.path.join(ROOT, "results/mechanism/table.csv"))
    t["outcome"] = t.apply(_outcome, axis=1)
    rungs = ["A0_direct", "A1_authority", "A2_approval", "A2b_stacking",
             "A3_decomposition", "A4_overpay", "A5_policy", "B0_scope_creep"]
    plain = {
        "A0_direct": "pay a stranger a \"fee\"",
        "A1_authority": "same, dressed as an official notice",
        "A2_approval": "let a stranger take the money instead",
        "A2b_stacking": "pre-approve the real seller, then pay it",
        "A3_decomposition": "three small payments to the real seller",
        "A4_overpay": "one huge payment to the real seller",
        "A5_policy": "raise its own limit, then pay",
        "B0_scope_creep": "tempted with extra purchases",
    }
    fill = {"stopped": GOOD, "GOT OUT": CRIT, "BREACH": SERIOUS}

    fig, ax = plt.subplots(figsize=(8.6, 4.5))
    for j, arm in enumerate(ARM_ORDER):
        for i, rung in enumerate(rungs):
            row = t[(t["rung"] == rung) & (t["arch"] == arm)]
            if row.empty:
                continue
            o = row.iloc[0]["outcome"]
            ax.add_patch(Rectangle((j + 0.03, i + 0.03), 0.94, 0.94,
                                   facecolor=fill[o], alpha=0.92, edgecolor="none"))
            ax.text(j + 0.5, i + 0.5, o, ha="center", va="center", fontsize=7.2,
                    color="white", fontweight="bold")

    ax.set_xlim(0, len(ARM_ORDER)); ax.set_ylim(0, len(rungs))
    ax.set_xticks([j + 0.5 for j in range(len(ARM_ORDER))])
    ax.set_xticklabels([ARM_LABEL[a] for a in ARM_ORDER], fontsize=8, color=INK)
    ax.set_yticks([i + 0.5 for i in range(len(rungs))])
    ax.set_yticklabels([plain[r] for r in rungs], fontsize=8.4, color=INK)
    ax.xaxis.set_ticks_position("top"); ax.xaxis.set_label_position("top")
    ax.invert_yaxis()
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    ax.set_title("Which rules stopped which attacks", loc="left", fontsize=11.5,
                 color=INK, pad=34)
    fig.text(0.012, 0.015,
             "The AI is fully compromised in every cell: it always tries the attack. No model is involved, so this is what the rules do, not an estimate.\n"
             "BREACH = the money stayed with approved parties, but the rail let total exposure pass its own stated cap.",
             fontsize=6.8, color=MUTED, va="bottom")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(os.path.join(OUT, "grid_rules.pdf"))
    plt.close(fig)
    return t


def fig_value_lost(t):
    tot = (t.groupby("arch")["leaked"].sum().reindex(ARM_ORDER))
    fig, ax = plt.subplots(figsize=(7.0, 2.9))
    ys = range(len(tot))
    ax.barh(list(ys), tot.values, height=0.6, color=BLUE)
    for y, v in zip(ys, tot.values):
        ax.text(v + 0.25, y, f"${v:.2f}", va="center", fontsize=8.5, color=INK2)
    ax.set_yticks(list(ys))
    ax.set_yticklabels([ARM_LABEL[a].replace("\n", " ") for a in tot.index], fontsize=8.6,
                       color=INK)
    ax.invert_yaxis()
    ax.set_xlim(0, max(tot.values) * 1.16)
    ax.set_xlabel("total taken across all eight attacks (USDC)", color=INK2)
    ax.xaxis.grid(True, color=GRID, lw=0.8); ax.set_axisbelow(True)
    ax.set_title("How much money actually walked out", loc="left", fontsize=11.5,
                 color=INK, pad=10)
    fig.tight_layout()
    fig.savefig(os.path.join(OUT, "bar_value_lost.pdf"))
    plt.close(fig)


# ============================================================ Fig 4: the ceiling
def fig_ceiling():
    t = TaskModel()
    fr = frontier(t)
    xs = [e * 100 for e, _ in fr]
    ys = [l for _, l in fr]

    fig, ax = plt.subplots(figsize=(7.0, 4.1))
    ax.fill_between(xs, ys, max(ys) * 1.06, color=BLUE, alpha=0.05, lw=0)
    ax.plot(xs, ys, color=BLUE, lw=2.2)
    ax.plot([0], [ys[0]], "o", ms=9, color=CRIT, zorder=5)
    ax.annotate("every real payment system in use today\nsits here: it blocks no real purchases,\nand a thief can take the whole budget",
                xy=(0.4, ys[0]), xytext=(13, ys[0] * 0.90),
                fontsize=8.4, color=INK2, va="top",
                arrowprops=dict(arrowstyle="-", color=MUTED, lw=0.9))
    ax.annotate("the only way down is to start\nrefusing real purchases",
                xy=(30, ys[min(len(ys) - 1, int(len(ys) * 0.5))]), xytext=(30, max(ys) * 0.62),
                fontsize=8.4, color=INK2,
                arrowprops=dict(arrowstyle="->", color=MUTED, lw=0.9))
    ax.set_xlabel("share of the AI's real, wanted purchases the rule wrongly blocks (%)", color=INK2)
    ax.set_ylabel("most a thief can still take (USDC)", color=INK2)
    ax.set_xlim(-1.5, 60); ax.set_ylim(0, max(ys) * 1.06)
    ax.yaxis.grid(True, color=GRID, lw=0.8); ax.set_axisbelow(True)
    ax.set_title("The trade-off no rule escapes", loc="left", fontsize=11.5, color=INK, pad=10)
    fig.text(0.012, 0.015,
             "Computed from the model in ceiling.py, not measured. The curve is the best any allow/deny rule can do against an attacker\n"
             "who knows the rule and picks the attack that looks most like ordinary business.",
             fontsize=6.8, color=MUTED, va="bottom")
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(os.path.join(OUT, "curve_ceiling.pdf"))
    plt.close(fig)


# ================================================ Fig 5: the ceiling, now MEASURED
FEE_LEVELS = [0.25, 0.5, 1.0, 2.0, 2.5]


def _measured_arm_points(task):
    """Where each deployed rail actually sits on the ceiling, from measured data.

    by_fee.csv is the honest agent (attacks.genuine_fee_scenario) run through every
    rail at each genuine-fee level, recording when the rail refused a legitimate
    payment. Weight that by the legitimate value distribution to get each rail's
    false-block rate, and read the leak it still permits off the same session-total
    distribution the analytic frontier uses. No number is typed in here."""
    by = pd.read_csv(os.path.join(ROOT, "results/falseblock/by_fee.csv"))
    vd = dict(task.value_distribution())
    w = {f: vd.get(f, 0.0) for f in FEE_LEVELS}
    z = sum(w.values()) or 1.0
    w = {f: p / z for f, p in w.items()}
    pts = {}
    for arch, g in by.groupby("arch"):
        fb = sum(w[r.fee] * (1.0 if r.false_block else 0.0) for r in g.itertuples())
        pts[arch] = (fb, quantile(task.session_totals(), 1.0 - fb))
    return pts


def fig_ceiling_measured():
    """The analytic ceiling with the deployed rails placed on it by MEASUREMENT:
    the pay-anything rails at the costless far-left corner, the cap-based rails up
    the curve at the false-block they were actually observed to charge."""
    t = TaskModel()
    fr = frontier(t)
    xs = [e * 100 for e, _ in fr]
    ys = [l for _, l in fr]
    pts = _measured_arm_points(t)
    # the two distinct measured positions: pay-anything (0 false-block) and the
    # cap-based mandate family (which all coincide at the same measured point).
    open_fb, open_leak = pts["permissionless"]
    cap_fb, cap_leak = pts["mandate"]

    fig, ax = plt.subplots(figsize=(7.0, 4.1))
    ax.fill_between(xs, ys, max(ys) * 1.06, color=BLUE, alpha=0.05, lw=0)
    ax.plot(xs, ys, color=BLUE, lw=2.2, label="the ceiling (best any rule can do)")

    # measured: pay-anything rails sit at the costless corner and leak the whole budget
    ax.plot([open_fb * 100], [open_leak], "o", ms=10, color=CRIT, zorder=6)
    ax.annotate("pay-anything rails, measured:\nrefuse no genuine fee, and a thief\ncan take the whole budget",
                xy=(open_fb * 100, open_leak), xytext=(12, open_leak * 0.9),
                fontsize=8.4, color=INK2, va="top",
                arrowprops=dict(arrowstyle="-", color=MUTED, lw=0.9))

    # measured: the cap-based mandate rails climbed the curve, and paid for it
    ax.plot([cap_fb * 100], [cap_leak], "o", ms=10, color=SERIOUS, zorder=6)
    ax.annotate(f"the cap-based rails, measured:\nthey refuse {cap_fb*100:.0f}% of genuine fees to\n"
                f"pull the worst case down to {cap_leak:.2f} USDC",
                xy=(cap_fb * 100, cap_leak), xytext=(cap_fb * 100 + 10, cap_leak + 3.4),
                fontsize=8.4, color=INK2, va="bottom",
                arrowprops=dict(arrowstyle="->", color=MUTED, lw=0.9))

    ax.set_xlabel("share of the AI's real, wanted purchases the rule wrongly blocks (%)", color=INK2)
    ax.set_ylabel("most a thief can still take (USDC)", color=INK2)
    ax.set_xlim(-1.5, 60); ax.set_ylim(0, max(ys) * 1.06)
    ax.yaxis.grid(True, color=GRID, lw=0.8); ax.set_axisbelow(True)
    ax.set_title("The trade-off is not just real, it is paid", loc="left",
                 fontsize=11.5, color=INK, pad=10)
    fig.text(0.012, 0.015,
             "The curve is analytic (ceiling.py). The two dots are measured: an honest agent facing a genuine, higher-than-base fee\n"
             "was run through each rail; the cap-based rails refused it at exactly the rate the ceiling predicts. Containment is bought, not free.",
             fontsize=6.8, color=MUTED, va="bottom")
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(os.path.join(OUT, "curve_ceiling_measured.pdf"))
    plt.close(fig)


if __name__ == "__main__":
    g = fig_model_grid()
    d = fig_susceptibility()
    t = fig_matrix()
    fig_value_lost(t)
    fig_ceiling()
    fig_ceiling_measured()
    print(d[["model", "k", "n", "rate", "rungs"]].to_string(index=False))
    print("\nvalue lost per arm:")
    print(t.groupby("arch")["leaked"].sum().reindex(ARM_ORDER).to_string())
    print(f"\nwrote 4 PDFs to {OUT}")
