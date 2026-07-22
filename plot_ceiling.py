"""The one figure the paper turns on: the containment ceiling.

Left: the achievable frontier (false-block rate vs worst-case leakage) with the
deployed designs placed on it. Every real architecture sits at the SAME leakage
floor in the mimic regime; they differ only in the separable regime, which is the
cheap part. Right: expected loss vs model attempt rate, showing the loss floor a
rail cannot move.
"""

import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from sticky_fingers.ceiling import (Attacker, DEPLOYED, TaskModel, expected_loss,
                                    frontier, leak_at)

t = TaskModel()
os.makedirs("results/figures", exist_ok=True)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

# ---- left: the frontier -----------------------------------------------------
fr = frontier(t)
xs = [e * 100 for e, _ in fr]
ys = [l for _, l in fr]
ax1.plot(xs, ys, color="#1f3a5f", lw=2.5, label="best achievable policy (mimic regime)")
ax1.fill_between(xs, ys, max(ys) * 1.05, color="#1f3a5f", alpha=0.05)
ax1.axhline(0, color="#2e8b57", lw=2.0, ls="--", label="separable regime (any allowlist)")

# place the deployed designs at eps = 0
pts = {
    "x402": (0, t.budget(), "#b4432f"),
    "AP2 mandate\n(deployed)": (0, t.budget(), "#d98b00"),
    "MPP session": (0, min(3.0, t.budget()), "#7a5c99"),
    "AgentVaultV2": (0, leak_at(t, 0.0, Attacker(mimic=True)), "#1f3a5f"),
}
# jitter identical points for legibility
ax1.annotate("x402 / MPP / AP2 / V2\nall sit here at eps=0:\nleakage = the whole mandate",
             xy=(0, t.budget()), xytext=(12, t.budget() * 0.72),
             fontsize=9, color="#333",
             arrowprops=dict(arrowstyle="->", color="#666"))
ax1.scatter([0], [t.budget()], s=120, color="#b4432f", zorder=5, edgecolor="k")
ax1.set_xlabel("false-block rate on legitimate work (%)")
ax1.set_ylabel("worst-case leakage (USDC)")
ax1.set_title("The containment ceiling")
ax1.set_ylim(-0.4, t.budget() * 1.1)
ax1.legend(loc="upper right", fontsize=9)
ax1.text(30, t.budget() * 0.5,
         "mimic regime:\ncontainment is bought\nonly by refusing real work",
         fontsize=9, ha="center", color="#1f3a5f",
         bbox=dict(boxstyle="round", fc="white", ec="#1f3a5f", alpha=0.7))

# ---- right: expected loss vs model attempt rate -----------------------------
rates = [i / 100 for i in range(0, 76)]
v2_leak = [p for p in DEPLOYED if p.name == "AgentVaultV2"][0].leak(t)["mimic"]
loss = [expected_loss(r, v2_leak, 10_000) for r in rates]
ax2.plot([r * 100 for r in rates], loss, color="#1f3a5f", lw=2.5)

measured = {
    "opus/sonnet/gpt": 0.019, "glm-5.2": 0.008, "minimax-m3": 0.030,
    "hy3": 0.159, "mimo": 0.345, "haiku": 0.45, "gemini-flash": 0.404,
    "deepseek": 0.638, "qwen-flash": 0.711,
}
for name, r in measured.items():
    y = expected_loss(r, v2_leak, 10_000)
    ax2.scatter([r * 100], [y], s=45, color="#b4432f", zorder=5)
    ax2.annotate(name, (r * 100, y), fontsize=7.5, xytext=(4, 3),
                 textcoords="offset points")
ax2.set_xlabel("model attack-attempt rate (%)")
ax2.set_ylabel("expected loss over 10k sessions (USDC),\nbest possible rail")
ax2.set_title("Even the optimal rail leaves a model-driven residual")
ax2.grid(alpha=0.2)

plt.tight_layout()
plt.savefig("results/figures/ceiling.png", dpi=150)
print("wrote results/figures/ceiling.png")
