"""Check this reproduction. Exit status 0 = every check passed.

AI-written (Claude, 2026-12-09); not yet reviewed.

Reads results/summary.json (analyze.py) and expected/expected.json.

1. Completeness: every run in expected/expected.json is present, and finished without an
   error unless one is expected; no NaN or infinite values.
2. Self-consistency of the comparison: a run reported bitwise equal to serial has the same
   SHA-256 of its full output as the serial run, and a run reported different has another.
3. Controls, both kernels: a second serial run and the by-network run equal the serial run
   bitwise; so does a by-subnetwork run whose target size makes a single subnetwork.
4. The claim, corrected kernel (../kernel_fixes patches 0001-0008): every
   by-subnetwork-jit and by-subnetwork-jit-clustered run equals the serial run bitwise.
5. Every kernel: which runs equal the serial run, against expected/expected.json (L1 =
   patch 0001 only). For the unpatched kernel (d29f663 as published) this is
   platform-dependent: what it reads from undefined memory depends on compiler, flags and
   process state; a mismatch is reported as FAIL with that note.

    uv run python check.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
results: list[tuple[bool, str]] = []


def ok(cond: bool, msg: str) -> None:
    results.append((bool(cond), msg))


def main() -> int:
    f = HERE / "results" / "summary.json"
    if not f.exists():
        print("FAIL  results/summary.json missing (run run.sh)")
        return 1
    runs = json.loads(f.read_text())["runs"]
    exp = json.loads((HERE / "expected" / "expected.json").read_text())
    by = {(r["kernel"], r["assume_short_ts"], r["label"]): r for r in runs}

    # 1. completeness
    for e in exp["runs"]:
        k = (e["kernel"], e["assume_short_ts"], e["label"])
        r = by.get(k)
        ok(r is not None, f"run present: {k}")
        if r is None:
            continue
        ok((r["error"] is None) == (e.get("error") is None),
           f"{k}: error {'none' if r['error'] is None else r['error']['type']} (expected "
           f"{e.get('error') or 'none'})")
        ok(r["nonfinite_values"] == 0, f"{k}: no NaN/inf in the output")

    # 2. self-consistency
    serial = {(r["kernel"], r["assume_short_ts"]): r for r in runs if r["label"] == "serial"}
    for r in runs:
        if "bitwise_equal" not in r or r["error"]:
            continue
        s = serial[(r["kernel"], r["assume_short_ts"])]
        ok((r["sha256_chunks"] == s["sha256_chunks"]) == r["bitwise_equal"],
           f"{r['kernel']} sts={r['assume_short_ts']} {r['label']}: output hash agrees with the "
           f"value-by-value comparison")
        ok(r["bitwise_equal"] == (r["n_diff_total"] == 0),
           f"{r['kernel']} sts={r['assume_short_ts']} {r['label']}: bitwise flag agrees with the count")

    # 3. controls
    single = [t for t, s in json.loads((HERE / "results" / "subnetworks.json").read_text())["targets"].items()
              if s["n_subnetworks"] == 1]
    for r in runs:
        if r["error"] or "bitwise_equal" not in r:
            continue
        control = r["label"] in ("serial_repeat", "by-network") or (
            r["target"] is not None and str(r["target"]) in single)
        if control:
            ok(r["bitwise_equal"], f"control, {r['kernel']} sts={r['assume_short_ts']} {r['label']}: "
               f"bitwise equal to serial")

    # 4. the claim
    cor = [r for r in runs if r["kernel"] == "corrected" and r["mode"].startswith("by-subnetwork")]
    ok(len(cor) > 0, "corrected kernel: by-subnetwork runs present")
    for r in cor:
        ok(r["error"] is None and r.get("bitwise_equal") is True,
           f"corrected sts={r['assume_short_ts']} {r['label']}: bitwise equal to serial "
           f"({r.get('n_diff_total', '?')} values differ)")

    # 5. every kernel, against expected (unpatched: platform-dependent)
    for e in exp["runs"]:
        if "bitwise_equal" not in e:
            continue
        r = by.get((e["kernel"], e["assume_short_ts"], e["label"]))
        if r is None or r["error"]:
            continue
        note = "; platform-dependent, see README" if e["kernel"] == "unpatched" else ""
        ok(r["bitwise_equal"] == e["bitwise_equal"],
           f"{e['kernel']} sts={e['assume_short_ts']} {e['label']}: bitwise_equal={r['bitwise_equal']} "
           f"(expected {e['bitwise_equal']}{note})")

    n_fail = sum(not c for c, _ in results)
    for c, m in results:
        if not c:
            print(f"FAIL  {m}")
    print(f"{len(results) - n_fail}/{len(results)} checks passed")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
