"""Example plotting script provided by the platform: returns a matplotlib Figure."""
import matplotlib.pyplot as plt
import numpy as np


def make_figure():
    rng = np.random.default_rng(7)
    x = np.linspace(0.0, 5.0, 40)
    y = 2.4 * np.exp(-0.45 * x) + 0.12 * rng.standard_normal(x.size) + 0.15

    fig, ax = plt.subplots(figsize=(3.5, 2.6))
    ax.plot(x, y, "o-", color="#0072B2", markersize=4, linewidth=1.0, label="measured")
    ax.plot(x, 2.4 * np.exp(-0.45 * x) + 0.15, "--", color="#D55E00", linewidth=0.6, label="fit")
    ax.set_xlabel("Time t (s)", fontsize=9)
    ax.set_ylabel("Signal A (a.u.)", fontsize=9)
    ax.set_title("Decay of the signal", fontsize=10, fontweight="bold")
    leg = ax.legend(frameon=True, fontsize=7, edgecolor="#555555")
    leg.get_frame().set_linewidth(0.5)
    ax.grid(True, linewidth=0.3, color="#DDDDDD")
    ax.tick_params(width=0.4, labelsize=8)
    for spine in ax.spines.values():
        spine.set_linewidth(0.7)
    fig.tight_layout(pad=0.4)
    return fig
