"""Summarize the runs: does each compute mode reproduce the serial run bit for bit?

AI-written (Claude, 2026-12-09); not yet reviewed.

Reads results/runs/<kernel>/sts<true|false>/*.json (run_mode.py) and
results/subnetworks.json (subnetworks.py). Writes results/summary.json and prints one
table row per run: bitwise equal to that kernel's serial run, number of differing values
(flow, velocity, depth over every segment and step), max absolute and relative
difference.

For runs that differ it also asks where the differences start. A differing segment is an
"origin" when none of its immediate upstream segments differs at a step it depends on (so
its difference did not arrive from upstream). Each origin is classed as: directly downstream
of a subnetwork boundary (its upstream input comes from another subnetwork as an
off-network upstream result), or elsewhere.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import xarray as xr

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
INPUTS = (HERE.parent / "short_ts_switch" / "build" / "inputs").resolve()
ORDER = ["serial_repeat", "by-network"]
KERNEL_ORDER = ["unpatched", "L1", "corrected"]


def upstream_map(case: str) -> dict[int, list[int]]:
    with xr.open_dataset(INPUTS / case / "RouteLink.nc") as ds:
        link = ds["link"].values.astype(int)
        to = ds["to"].values.astype(int)
    links = set(link.tolist())
    up = defaultdict(list)
    for a, b in zip(link.tolist(), to.tolist()):
        if b in links:
            up[b].append(a)
    return up


def origins(fd: np.lib.npyio.NpzFile, up: dict[int, list[int]], short_ts: bool) -> list[int]:
    """Differing segments whose difference cannot have come from upstream: no immediate
    upstream segment differs at a step the segment's own first differing step depends on
    (the same step with assume_short_ts False, the step before with True)."""
    link, first = fd["link"], fd["first_step"]
    step = dict(zip(link.tolist(), first.tolist()))
    lag = 1 if short_ts else 0
    out = []
    for l, s in step.items():
        if s < 0:
            continue
        if not any(0 <= step.get(u, -1) <= s - lag for u in up.get(l, [])):
            out.append(l)
    return out


def main() -> int:
    runs = sorted(RES.glob("runs/*/sts*/*.json"))
    if not runs:
        print("ERROR: no runs in results/runs (run run.sh)")
        return 1
    sub = json.loads((RES / "subnetworks.json").read_text()) if (RES / "subnetworks.json").exists() else None
    up = None
    rows = []
    for f in runs:
        r = json.loads(f.read_text())
        kernel, sts = f.parent.parent.name, f.parent.name
        row = {"kernel": kernel, "assume_short_ts": r["assume_short_ts"], "label": r["label"],
               "mode": r["parallel_compute_method"],
               "target": r["subnetwork_target_size"] if r["parallel_compute_method"].startswith("by-subnetwork") else None,
               "cpu_pool": r["cpu_pool"], "compute_units": r["compute_units_per_loop"],
               "wall_s": r["wall_s"], "error": r["error"], "nonfinite_values": r["nonfinite_values"],
               "sha256_chunks": r["sha256_chunks"]}
        c = r.get("compare")
        if c:
            row.update(bitwise_equal=c["bitwise_equal"], n_diff=c["n_diff"],
                       n_diff_total=sum(c["n_diff"].values()), values_per_variable=c["values_per_variable"],
                       max_abs_diff=c["max_abs_diff"], max_rel_diff=c["max_rel_diff"],
                       segments_differing=c["segments_differing"])
            if not c["bitwise_equal"]:
                fd = np.load(f.with_suffix(".firstdiff.npz"))
                up = up or upstream_map(r["case"])
                o = origins(fd, up, r["assume_short_ts"])
                first = c["first_difference"]
                row["first_difference"] = {"step": first["step"], "minutes_after_start": (first["step"] + 1) * r["dt"] / 60,  # step j ends at (j+1)*dt
                                           "segments": first["segments"][:20],
                                           "n_segments": len(first["segments"])}
                row["origins"] = {"n": len(o)}
                if sub and row["target"] is not None and str(row["target"]) in sub["targets"]:
                    below = set(sub["targets"][str(row["target"])]["downstream_of_connecting"])
                    row["origins"]["below_subnetwork_boundary"] = sum(l in below for l in o)
                    row["origins"]["elsewhere"] = len(o) - row["origins"]["below_subnetwork_boundary"]
                    row["origins"]["boundary_segments"] = len(below)
                    row["first_difference"]["at_boundary"] = all(l in below for l in first["segments"])
        rows.append(row)

    def key(x):
        lab = x["label"]
        m = 0 if lab == "serial" else 1 if lab in ORDER else 2
        kk = KERNEL_ORDER.index(x["kernel"]) if x["kernel"] in KERNEL_ORDER else len(KERNEL_ORDER)
        return (kk, x["kernel"], not x["assume_short_ts"], m,
                ORDER.index(lab) if lab in ORDER else 0, x["mode"], -(x["target"] or 0))

    rows.sort(key=key)
    summary = {"runs": rows}
    if sub:
        summary["subnetworks"] = {t: {k: v for k, v in s.items() if k in ("n_subnetworks", "n_orders", "downstream_n_upstream")}
                                  | {"n_connecting_nodes": len(s["connecting_nodes"])}
                                  for t, s in sub["targets"].items()}
        summary["junctions_by_n_upstream"] = sub["junctions_by_n_upstream"]
    # Same-mode, same-target agreement across kernels is not expected; record per-kernel facts.
    for k in sorted({r["kernel"] for r in rows}):
        for s in (True, False):
            rr = [r for r in rows if r["kernel"] == k and r["assume_short_ts"] == s and "bitwise_equal" in r]
            if rr:
                summary.setdefault("by_kernel", {})[f"{k}/sts{int(s)}"] = {
                    "runs_compared": len(rr),
                    "bitwise_equal": sum(r["bitwise_equal"] for r in rr),
                    "errors": sum(r["error"] is not None for r in rr),
                }
    RES.mkdir(exist_ok=True)
    (RES / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")

    print("| kernel | short_ts | mode | target | units | bitwise = serial | values differing (Q / v / h) | max abs diff Q / v / h | max rel diff Q | segments differing | origins below boundary / elsewhere |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r["label"] == "serial":
            continue
        if r["error"]:
            print(f"| {r['kernel']} | {r['assume_short_ts']} | {r['mode']} | {r['target'] or ''} | | ERROR: {r['error']['type']}: {r['error']['message'][:80]} | | | | | |")
            continue
        n, a = r["n_diff"], r["max_abs_diff"]
        o = r.get("origins", {})
        ob = f"{o.get('below_subnetwork_boundary', '')} / {o.get('elsewhere', '')}" if o else ""
        mode = "serial (2nd run)" if r["label"] == "serial_repeat" else r["mode"]
        print(f"| {r['kernel']} | {r['assume_short_ts']} | {mode} | {r['target'] or ''} | "
              f"{','.join(map(str, r['compute_units']))} | {'yes' if r['bitwise_equal'] else 'no'} | "
              f"{n['flow']:,} / {n['velocity']:,} / {n['depth']:,} | "
              f"{a['flow']:.3g} / {a['velocity']:.3g} / {a['depth']:.3g} | {r['max_rel_diff']['flow']:.3g} | "
              f"{r['segments_differing']:,} | {ob} |")
    print("ok      results/summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
