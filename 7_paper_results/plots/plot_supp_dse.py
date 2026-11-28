"""supp_dse: SUPPLEMENTARY plot, not in the paper - design space of the channel-first engine (3.5 x 2.55 in).

Isolated frame latency (RTL simulation, 12 frames per run, deployed weights) of the eight engine configurations:
two PE counts per engine (64 and 32) times four feature-map bank profiles (64/4, 32/2, 16/1, 8/1 banks/ports).
Left axis: core cycles; right axis: microseconds at the nominal 200 MHz CE clock (5.0 ns).  The deployed point
(64 PEs, 64/4 banks) is ringed; the receiver's readiness bound is a horizontal line.

Readiness bound.  The receiver must have the estimate 1,708 receive cycles after the frame start
(data/latency_constants.json: rx_readiness_deadline).  The estimate is ready at about core_cycles / 2 + offset receive
cycles (the receive clock runs at half the CE clock); the offset is taken from the RTL system simulation of the deployed
configuration (estimate ready at receive cycle 849 for 1,417 core cycles, rx_slot in latency_constants.json), i.e.
849 - 1417 // 2 = 141 receive cycles.  The bound in core cycles is therefore 2 * (1708 - 141) = 3,134.  This is a model:
only the deployed point was simulated at receive level.

Map memory.  The RAMB18 count of a profile is printed under the tick label only for configurations whose
out-of-context synthesis is COMPLETED in data/dse_results.csv (nothing is derived here).

Data: ../data/dse_latency.csv, ../data/dse_results.csv, ../data/latency_constants.json.
Run: python -B 7_paper_results/make_figures.py --only supp_dse   (or: python -B 7_paper_results/plots/plot_supp_dse.py)
"""
import csv
import json
import os

import numpy as np
from matplotlib.ticker import MultipleLocator

from figstyle import *

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")


def read_csv(name):
    with open(os.path.join(DATA, name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


lat = read_csv("dse_latency.csv")
res = {r["tag"]: r for r in read_csv("dse_results.csv")}
const = json.load(open(os.path.join(DATA, "latency_constants.json"), encoding="utf-8"))

PROFILES = ["b64", "b32", "b16", "b8"]
PE = {"64+64": dict(color=BLUE, marker="o", ls="-", label="64 PEs per engine"),
      "32+32": dict(color=TEAL, marker="D", ls="--", label="32 PEs per engine")}
cyc = {}
bank_label = {}
for r in lat:
    assert r["sim_status"] == "PASS" and r["cpp_bit_exact"] == "True" and int(r["python_full_integer_mismatches"]) == 0, r["tag"]
    assert r["traffic"] == "isolated" and int(r["frames"]) == 12 and r["latency_cycles_min"] == r["latency_cycles_max"], r["tag"]
    cyc[(r["engine_pe"], r["banks_profile"])] = int(r["latency_cycles_frame0"])
    bank_label[r["banks_profile"]] = r["banks_full_binary"]
assert len(cyc) == 8, len(cyc)

period_ns = float(const["ce_clock_period_ns_nominal"])
deadline_rx = int(const["rx_readiness_deadline"]["rx_cycles"])
offset_rx = int(const["rx_slot"]["estimate_ready_rx_cycles"]) - cyc[("64+64", "b64")] // 2
bound_core = 2 * (deadline_rx - offset_rx)
print("readiness bound: 2 * (%d - %d) = %d core cycles" % (deadline_rx, offset_rx, bound_core))

fig, ax = new_fig(SINGLE, 2.55)
x = np.arange(len(PROFILES))
for pe, st in PE.items():
    y = np.array([cyc[(pe, p)] for p in PROFILES], dtype=float)
    ax.plot(x, y, color=st["color"], marker=st["marker"], linestyle=st["ls"], markerfacecolor=st["color"],
            markeredgecolor=st["color"], zorder=3, label=st["label"])
    for xi, p, yi in zip(x, PROFILES, y):
        if pe == "64+64" and p == "b64":
            continue                    # the deployed point carries its value in the call-out
        other = cyc[("32+32" if pe == "64+64" else "64+64", p)]
        dy = 5 if yi > other else -5    # the higher of the two values is labelled above, the lower one below
        ax.annotate("%s" % format(int(yi), ","), (xi, yi), textcoords="offset points", xytext=(0, dy),
                    ha="center", va="bottom" if dy > 0 else "top", fontsize=5.8, color=st["color"], zorder=4)
# deployed point
ax.plot([0], [cyc[("64+64", "b64")]], marker="o", markersize=8.5, markerfacecolor="none", markeredgecolor=INK,
        markeredgewidth=0.7, linestyle="none", zorder=5)
callout(ax, "deployed\n%s" % format(cyc[("64+64", "b64")], ","), xy=(0.08, cyc[("64+64", "b64")] - 70), xytext=(0.42, 560),
        color=INK, ha="left", va="center")
# readiness bound
ax.axhline(bound_core, color=RED, linestyle="-.", lw=0.9, zorder=2)
ax.text(-0.3, bound_core + 90, "readiness bound (model) %s" % format(bound_core, ","), ha="left",
        va="bottom", fontsize=6.0, color=RED)
ax.set_xlim(-0.35, len(PROFILES) - 1 + 0.35)
ax.set_ylim(0, 7300)
ax.set_xticks(x)
labels = []
for p in PROFILES:
    s = bank_label[p]
    done = [res.get("pe64x64_" + p), res.get("pe32x32_" + p)]
    ram = [int(r["map_ramb18_equiv"]) for r in done if r and r["status"] == "COMPLETED" and r["map_ramb18_equiv"]]
    if ram:
        s += "\n%s RAMB18" % format(ram[0], ",")
    labels.append(s)
ax.set_xticklabels(labels, fontsize=6.0)
ax.set_xlabel("feature-map bank profile (banks/ports), memory halves per step")
ax.set_ylabel("isolated latency (core cycles)")
ax.yaxis.set_major_locator(MultipleLocator(2000))
minor_ticks(ax, x=False, y=True)
sec = ax.secondary_yaxis("right", functions=(lambda c: c * period_ns / 1000.0, lambda u: u * 1000.0 / period_ns))
sec.set_ylabel("latency at 200 MHz (\u00b5s)")
sec.tick_params(direction="in", width=0.5, length=2.6, labelsize=6.5, color=INK)
ax.legend(loc="upper left", fontsize=6.0, bbox_to_anchor=(0.0, 0.93))
save(fig, "supp_dse")
