"""Run T-Route once with one parallel_compute_method, and compare it bitwise with a serial run.

AI-written (Claude, 2026-12-09); not yet reviewed.

T-Route does the routing: this script writes a V4 YAML configuration and calls
`nwm_routing.__main__.main_v04(["-f", <yaml>])`, as ../short_ts_switch/run_troute.py does,
with the same case, kernel settings and 24-h forcing loops. Only
`compute_parameters.parallel_compute_method`, `subnetwork_target_size` and `cpu_pool`
change between runs. T-Route's output writer `nwm_output_generator` is replaced by a
function that receives each loop's flow/velocity/depth arrays (float32, every segment,
every routing step) in memory:

  --save FILE   writes them, in link order, to a raw float32 file of shape
                (segments, steps, 3) (the serial reference, ~2.3 GB for potomac_storm);
  --ref FILE    compares them with such a file as they arrive: bitwise (the float32 bit
                patterns, so -0.0 vs 0.0 and NaN payloads count), max absolute and
                relative difference, and the first differing step of every segment.

Must run with the Python of a T-Route build (a working copy of ../short_ts_switch whose
build_troute.py has run). Writes --out (JSON) and, with --ref, <out>.firstdiff.npz.

    python run_mode.py potomac_storm 300 true by-subnetwork-jit --target 500 --cpu 4 \
        --ref build/full/corrected_serial.f32 --out results/runs/corrected/jit_500.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
STS = (HERE.parent / "short_ts_switch").resolve()
INPUTS = STS / "build" / "inputs"
LOOP_HOURS = 24  # as ../short_ts_switch/run_troute.py
VARS = ("flow", "velocity", "depth")

COLUMNS = {"key": "link", "downstream": "to", "dx": "Length", "n": "n", "ncc": "nCC", "s0": "So",
           "bw": "BtmWdth", "waterbody": "NHDWaterbodyComID", "gages": "gages", "tw": "TopWdth",
           "twcc": "TopWdthCC", "musk": "MusK", "musx": "MusX", "cs": "ChSlp", "alt": "alt"}


def config(case: str, dt: int, short_ts: bool, hours: int, mode: str, target: int, cpu: int) -> dict:
    """../short_ts_switch/run_troute.py's configuration with the compute method changed."""
    d = INPUTS / case
    info = json.loads((d / "case.json").read_text())
    return {
        "log_parameters": {"showtiming": False, "log_level": "WARNING"},
        "network_topology_parameters": {
            "supernetwork_parameters": {"geo_file_path": str(d / "RouteLink.nc"),
                                        "network_type": "NHDNetwork", "columns": COLUMNS},
            "waterbody_parameters": {"break_network_at_waterbodies": False},
        },
        "compute_parameters": {
            "parallel_compute_method": mode,
            "compute_kernel": "V02-structured",
            "assume_short_ts": bool(short_ts),
            "subnetwork_target_size": int(target),
            "cpu_pool": int(cpu),
            "restart_parameters": {"lite_channel_restart_file": str(d / "restart.pkl")},
            "forcing_parameters": {
                "qts_subdivisions": 3600 // dt,
                "dt": dt,
                "qlat_input_folder": str(STS / info["forcing_dir"]),
                "qlat_file_pattern_filter": "*.CHRTOUT_DOMAIN1",
                "nts": hours * 3600 // dt,
                "max_loop_size": LOOP_HOURS,
            },
            "data_assimilation_parameters": {
                "streamflow_da": {"streamflow_nudging": False},
                "reservoir_da": {
                    "reservoir_persistence_da": {"reservoir_persistence_usgs": False,
                                                 "reservoir_persistence_usace": False,
                                                 "reservoir_persistence_greatLake": False},
                    "reservoir_rfc_da": {"reservoir_rfc_forecasts": False},
                },
            },
        },
    }


class Collector:
    """Receives each forcing loop's results; saves and/or compares them with the reference."""

    def __init__(self, link: np.ndarray, nts: int, save: Path | None, ref: Path | None):
        self.link, self.nts = link, nts
        n = len(link)
        shape = (n, nts, 3)
        self.out = np.memmap(save, dtype=np.float32, mode="w+", shape=shape) if save else None
        self.ref = np.memmap(ref, dtype=np.float32, mode="r", shape=shape) if ref else None
        self.t = 0
        self.sha = hashlib.sha256()
        self.n_units: list[int] = []      # result tuples (compute units) per loop
        self.nonfinite = 0
        self.n_diff = np.zeros(3, dtype=np.int64)
        self.max_abs = np.zeros(3)
        self.max_rel = np.zeros(3)
        self.first_step = np.full(n, -1, dtype=np.int64)      # first differing step, any variable
        self.n_diff_seg = np.zeros(n, dtype=np.int64)          # differing values per segment
        self.first: dict | None = None                         # earliest difference (step, segment)

    def add(self, run_results) -> None:
        self.n_units.append(len(run_results))
        idx = np.concatenate([np.asarray(r[0]) for r in run_results])
        fvd = np.concatenate([np.asarray(r[1]) for r in run_results])
        if fvd.dtype != np.float32:
            raise RuntimeError(f"T-Route returned {fvd.dtype}, expected float32")
        order = pd.Series(np.arange(len(idx)), index=idx).reindex(self.link)
        if order.isna().any() or len(idx) != len(self.link):
            raise RuntimeError(f"T-Route returned {len(idx)} rows for {len(self.link)} segments")
        fvd = fvd[order.to_numpy().astype(int)]
        m = fvd.shape[1] // 3
        a = np.ascontiguousarray(fvd.reshape(len(self.link), m, 3))
        t0, t1 = self.t, self.t + m
        if t1 > self.nts:
            raise RuntimeError("more steps than expected")
        self.sha.update(a.tobytes())
        self.nonfinite += int((~np.isfinite(a)).sum())
        if self.out is not None:
            self.out[:, t0:t1, :] = a
        if self.ref is not None:
            b = np.asarray(self.ref[:, t0:t1, :])
            neq = a.view(np.uint32) != b.view(np.uint32)
            self.n_diff += neq.sum(axis=(0, 1))
            if neq.any():
                d = np.abs(a.astype(np.float64) - b.astype(np.float64))
                d = np.where(neq, d, 0.0)
                self.max_abs = np.fmax(self.max_abs, np.nanmax(d, axis=(0, 1)))
                den = np.abs(b.astype(np.float64))
                rel = np.where(neq & (den > 0), d / np.where(den > 0, den, 1.0), 0.0)
                self.max_rel = np.fmax(self.max_rel, np.nanmax(rel, axis=(0, 1)))
                seg_any = neq.any(axis=2)                      # (segments, steps)
                self.n_diff_seg += neq.sum(axis=(1, 2))
                new = (self.first_step < 0) & seg_any.any(axis=1)
                self.first_step[new] = t0 + seg_any[new].argmax(axis=1)
                if self.first is None:
                    j = int(seg_any.any(axis=0).argmax())       # earliest step in this loop
                    segs = np.flatnonzero(seg_any[:, j])
                    self.first = {
                        "step": t0 + j,
                        "segments": [int(self.link[s]) for s in segs],
                        "values": [{"link": int(self.link[s]),
                                    "this": [float(x) for x in a[s, j]],
                                    "serial": [float(x) for x in b[s, j]]} for s in segs[:10]],
                    }
        self.t = t1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("case")
    ap.add_argument("dt", type=int)
    ap.add_argument("short_ts", choices=["true", "false"])
    ap.add_argument("mode", choices=["serial", "by-network", "by-subnetwork-jit",
                                     "by-subnetwork-jit-clustered"])
    ap.add_argument("--target", type=int, default=10000, help="subnetwork_target_size")
    ap.add_argument("--cpu", type=int, default=1, help="cpu_pool")
    ap.add_argument("--hours", type=int, default=None, help="shorter run (testing only)")
    ap.add_argument("--save", type=Path, default=None)
    ap.add_argument("--ref", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    short_ts = args.short_ts == "true"
    info = json.loads((INPUTS / args.case / "case.json").read_text())
    hours = args.hours or int(info["hours"])
    nts = hours * 3600 // args.dt
    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    cfg = config(args.case, args.dt, short_ts, hours, args.mode, args.target, args.cpu)
    cfg_path = out.with_suffix(".yaml")
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))

    import nwm_routing.__main__ as M  # T-Route (installed by build_troute.py)

    seg = pd.read_parquet(INPUTS / args.case / "segments.parquet")
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
    col = Collector(seg["link"].to_numpy(), nts, args.save, args.ref)
    M.nwm_output_generator = lambda run, run_results, *a, **k: col.add(run_results)
    t_start = time.perf_counter()
    error = None
    try:
        M.main_v04(["-f", str(cfg_path)])
    except Exception as e:  # recorded exactly (task: a mode that fails on d29f663 is a result)
        import traceback
        error = {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()}
    wall = time.perf_counter() - t_start
    if error is None and col.t != nts:
        error = {"type": "RuntimeError", "message": f"{col.t} steps returned, expected {nts}"}
    if col.out is not None:
        col.out.flush()
    res = {
        "label": args.label, "case": args.case, "dt": args.dt, "assume_short_ts": short_ts,
        "hours": hours, "n_segments": int(len(col.link)), "n_steps": nts,
        "parallel_compute_method": args.mode, "subnetwork_target_size": args.target,
        "cpu_pool": args.cpu, "wall_s": round(wall, 1), "error": error,
        "compute_units_per_loop": sorted(set(col.n_units)),
        "n_loops": len(col.n_units), "nonfinite_values": col.nonfinite,
        "sha256_chunks": col.sha.hexdigest() if error is None else None,
        "troute_build": os.environ.get("TROUTE_BUILD_INFO", ""),
        "platform": platform.platform(),
    }
    if args.ref is not None and error is None:
        nvals = len(col.link) * nts
        res["compare"] = {
            "reference": args.ref.name,
            "bitwise_equal": bool(col.n_diff.sum() == 0),
            "values_per_variable": nvals,
            "n_diff": dict(zip(VARS, map(int, col.n_diff))),
            "max_abs_diff": dict(zip(VARS, map(float, col.max_abs))),
            "max_rel_diff": dict(zip(VARS, map(float, col.max_rel))),
            "segments_differing": int((col.first_step >= 0).sum()),
            "first_difference": col.first,
        }
        np.savez_compressed(out.with_suffix(".firstdiff.npz"), link=col.link,
                            first_step=col.first_step, n_diff=col.n_diff_seg)
    out.write_text(json.dumps(res, indent=1) + "\n")
    c = res.get("compare")
    tail = (f"bitwise_equal={c['bitwise_equal']} n_diff={sum(c['n_diff'].values())}" if c
            else ("saved" if args.save else ""))
    print(f"{'ok     ' if error is None else 'ERROR  '} {args.label or args.mode} "
          f"target={args.target} {wall:.0f} s {tail}{' ' + error['type'] + ': ' + error['message'] if error else ''}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
