"""Gauge hydrographs and peak table: short-time-step assumption on vs off, Potomac storm.

Reads the existing Potomac runs (results/runs/potomac_storm/dt300_sts{0,1}.npz, written by
run.sh) and writes:
  results/fig_gauge_hydrographs.png / .pdf  four USGS gauge locations, on vs off, dt = 300 s
  results/gauge_peaks.csv                   peak flow off / on and the change, seven gauges

Run: uv run python fig_gauges.py  (in this folder; uses the project's pinned environment)

AI-written (Claude, 2026-12-04) at James Halgren's request for the troute-lab catalog card;
not yet reviewed. Gauge links are the record points of ../wrfhydro_mc_x_factor
(results/potomac_summary.json, "troute_comparison").
"""
from __future__ import annotations

import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
RUNS = HERE / "results" / "runs" / "potomac_storm"
OUT = HERE / "results"
DT = 300

# (NWM link, label); order = small to large
TABLE = [
    (22338427, "Sligo Creek near Takoma Park, MD"),
    (5891846, "Marsh Run at Grimes, MD"),
    (22338431, "Rock Creek at Joyce Rd, Washington, DC"),
    (8448416, "Monocacy River at Bridgeport, MD"),
    (5894726, "Antietam Creek near Sharpsburg, MD"),
    (8445070, "Shenandoah River at Millville, WV"),
    (4512772, "Potomac River near Washington, DC (Little Falls)"),
]
PANELS = [22338431, 5894726, 8445070, 4512772]
OFF_COLOR, ON_COLOR = "#222222", "#ef7d00"


def main() -> None:
    off = np.load(RUNS / f"dt{DT}_sts0.npz")
    on = np.load(RUNS / f"dt{DT}_sts1.npz")
    assert np.array_equal(off["link"], on["link"])
    idx = {int(l): i for i, l in enumerate(off["link"])}
    names = dict(TABLE)

    with open(OUT / "gauge_peaks.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["gauge", "nwm_link", "peak_off_m3s", "peak_on_m3s", "change_pct"])
        for link, name in TABLE:
            i = idx[link]
            a, b = float(off["peak_q"][i]), float(on["peak_q"][i])
            w.writerow([name, link, f"{a:.1f}", f"{b:.1f}", f"{100 * (b - a) / a:+.1f}"])

    plt.rcParams.update({"font.family": "sans-serif", "font.size": 9, "pdf.fonttype": 42,
                         "axes.spines.top": False, "axes.spines.right": False})
    fig, axes = plt.subplots(2, 2, figsize=(7.5, 5.2))
    hours = np.arange(off["q_hourly"].shape[1])
    for ax, link in zip(axes.flat, PANELS):
        i = idx[link]
        qa, qb = off["q_hourly"][i], on["q_hourly"][i]
        base = min(qa[0], qb[0])
        active = np.where((qa > base + 0.02 * (qa.max() - base)) | (qb > base + 0.02 * (qb.max() - base)))[0]
        t0, t1 = max(active[0] - 12, 0), min(active[-1] + 24, hours[-1])
        ax.plot(hours[t0:t1], qa[t0:t1], color=OFF_COLOR, lw=1.6)
        ax.plot(hours[t0:t1], qb[t0:t1], color=ON_COLOR, lw=1.8, ls=(0, (5, 2)))
        a, b = float(off["peak_q"][i]), float(on["peak_q"][i])
        ax.set_title(f"{names[link]}\npeak {100 * (b - a) / a:+.0f}% with the assumption on",
                     fontsize=9, loc="left")
        ia, ib = int(np.argmax(qa)), int(np.argmax(qb))
        ax.annotate("on (NWM)", (hours[ib], qb[ib]), xytext=(6, 2), textcoords="offset points",
                    color=ON_COLOR, fontsize=8, va="bottom")
        ax.annotate("off", (hours[ia], qa[ia]), xytext=(6, -2), textcoords="offset points",
                    color=OFF_COLOR, fontsize=8, va="top")
        ax.set_ylim(bottom=0, top=max(qa.max(), qb.max()) * 1.15)
        ax.tick_params(direction="out", length=3)
    for ax in axes[:, 0]:
        ax.set_ylabel("flow (m³/s)")
    for ax in axes[1, :]:
        ax.set_xlabel("hours after the start of the run")
    fig.text(0.01, 0.005, "Synthetic storm on the NWM v3.1.7 Potomac network, dt = 300 s, "
             "T-Route CIROH-UA d29f663 + kernel fixes 0001-0008. repro/short_ts_switch",
             fontsize=6.5, color="#555555")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    for ext in ("png", "pdf"):
        fig.savefig(OUT / f"fig_gauge_hydrographs.{ext}", dpi=170)
    print("wrote", OUT / "fig_gauge_hydrographs.png", "and gauge_peaks.csv")


if __name__ == "__main__":
    main()
