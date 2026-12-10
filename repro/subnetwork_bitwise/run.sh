#!/usr/bin/env bash
# Do T-Route's by-subnetwork parallel modes reproduce serial runs bit for bit, with the MC
# kernel as published (unpatched), with ../kernel_fixes patch 0001 only (L1: the uninitialized
# reads in secant2_h), and with patches 0001-0008 (corrected)?
# AI-written (Claude, 2026-12-09); not yet reviewed.
#
# 1. A T-Route build (CIROH-UA d29f663) per kernel. An existing working copy is reused when
#    its own build_troute.py check passes (same commit, same kernel, same patch SHA-256s,
#    packages import); it is only read, never rebuilt. Otherwise a working copy of
#    ../short_ts_switch is made in build/troute/<kernel>/ and built there, as
#    ../kernel_fixes/troute_compare.sh does.
# 2. ../short_ts_switch's potomac_storm case (16,454 segments, 40 days, dt = 300 s,
#    assume_short_ts True and False), once per compute mode: serial (saved in full as the reference),
#    serial again (control), by-network, by-subnetwork-jit and by-subnetwork-jit-clustered at
#    each subnetwork_target_size in TARGETS. Each run is compared with its kernel's serial
#    reference on every segment, step and variable as it runs (run_mode.py). The references
#    take 2.3 GB each in build/full/ (14 GB for the default matrix); delete them afterwards.
# 3. subnetworks.py (boundaries per target size), analyze.py -> results/summary.json;
#    provenance; check.py.
#
# Needs ../short_ts_switch/run.sh to have been run (its data/ and build/inputs/ are reused).
# KERNELS (default "unpatched L1 corrected"; L1 = patch 0001 only), TARGETS (default "100000 10000 2000 500 100"),
# STS_SETTINGS (default "true false"), CPU (cpu_pool, default 4), JOBS (runs at once, default 3).
# FORCE=1 reruns (and rebuilds this experiment's own builds). About 35 min on a 16-core Mac (Apple M4 Max).
set -euo pipefail
cd "$(dirname "$0")"
HERE="$PWD"
STS="$(cd ../short_ts_switch && pwd)"
KF="$(cd ../kernel_fixes && pwd)"
command -v uv >/dev/null || { echo "ERROR: uv is required"; exit 1; }
[ -f "$STS/build/inputs/potomac_storm/case.json" ] || { echo "ERROR: run ../short_ts_switch/run.sh first (its inputs are reused)"; exit 1; }
KERNELS="${KERNELS:-unpatched L1 corrected}"
TARGETS="${TARGETS:-100000 10000 2000 500 100}"
STS_SETTINGS="${STS_SETTINGS:-true false}"
CPU="${CPU:-4}"
CASE=potomac_storm
DT=300
export KERNEL_FIXES="$KF"
uv sync -q --locked

# --- 1. T-Route builds ------------------------------------------------------------------
# Candidates for reuse (working copies of ../short_ts_switch made by other experiments).
candidates() {
  case "$1" in
    unpatched) echo "$STS/build/unpatched_kernel" ;;
    corrected) echo "$STS $HERE/../kernel_fixes/build/troute/corrected $HERE/../wrfhydro_mc_x_factor/build/troute/corrected" ;;
  esac
  echo "$HERE/build/troute/$1"
}
is_built() {  # $1 working copy, $2 kernel: that copy's own build_troute.already_built(), read-only
  [ -x "$1/.venv/bin/python" ] && [ -f "$1/build_troute.py" ] || return 1
  (cd "$1" && .venv/bin/python -c "
import sys; sys.path.insert(0, '.')
import build_troute as b
sys.exit(0 if b.already_built(b.kernel_label('$2', False), '$2', False) else 1)" 2>/dev/null)
}
mkdir -p build/troute results/runs
for k in $KERNELS; do
  env_dir=""
  if [ -z "${FORCE:-}" ]; then
    for c in $(candidates "$k"); do
      if is_built "$c" "$k"; then env_dir="$(cd "$c" && pwd)"; break; fi
    done
  fi
  if [ -z "$env_dir" ]; then
    W="$HERE/build/troute/$k"
    mkdir -p "$W/data" "$W/build"
    cp "$STS"/*.py "$STS"/pyproject.toml "$STS"/uv.lock "$STS"/.python-version "$W"/
    ln -sfn "$STS/data/t-route" "$W/data/t-route"
    ln -sfn "$STS/data/RouteLink_CONUS.nc" "$W/data/RouteLink_CONUS.nc"
    ln -sfn "$STS/build/inputs" "$W/build/inputs"
    (cd "$W" && uv sync -q --locked --inexact && uv run --locked python build_troute.py --kernel "$k" ${FORCE:+--force} | tail -1)
    env_dir="$W"
  fi
  echo "$env_dir" > "build/troute/$k.env"
  echo "ok      kernel $k: T-Route build in ${env_dir#"$(cd .. && pwd)"/}"
done

# --- 2. runs -----------------------------------------------------------------------------
run_one() {  # kernel sts mode target label [extra args]
  set -euo pipefail
  k=$1; s=$2; mode=$3; target=$4; label=$5; shift 5
  PY="$(cat "$HERE/build/troute/$k.env")/.venv/bin/python"
  out="$HERE/results/runs/$k/sts$s/$label.json"
  [ -z "${FORCE:-}" ] && [ -f "$out" ] && { echo "skip    $k sts=$s $label"; return 0; }
  mkdir -p "$(dirname "$out")"
  cpu=$CPU; [ "$mode" = serial ] && cpu=1
  TROUTE_BUILD_INFO="$(cat "$HERE/build/troute/$k.env")/build/build_info.json" \
    "$PY" "$HERE/run_mode.py" "$CASE" "$DT" "$s" "$mode" --target "$target" --cpu "$cpu" \
    --label "$label" --out "$out" "$@" > "${out%.json}.log" 2>&1 || { echo "FAILED  $k sts=$s $label (see ${out%.json}.log)"; return 0; }
  echo "$(tail -1 "${out%.json}.log")  [$k sts=$s]"
}
export -f run_one
export HERE CASE DT CPU FORCE
mkdir -p build/full
# Serial references first (saved in full: segments x steps x 3 float32).
ref_jobs=()
for k in $KERNELS; do for s in $STS_SETTINGS; do
  ref="$HERE/build/full/${k}_sts${s}_serial.f32"
  [ -n "${FORCE:-}" ] && rm -f "$HERE/results/runs/$k/sts$s/serial.json"
  ref_jobs+=("$k $s serial 10000 serial --save $ref")
done; done
printf '%s\n' "${ref_jobs[@]}" | xargs -P "${JOBS:-3}" -L 1 bash -c 'run_one "$@"' _
# Everything else, compared with its kernel's serial reference.
jobs=()
for k in $KERNELS; do for s in $STS_SETTINGS; do
  ref="$HERE/build/full/${k}_sts${s}_serial.f32"
  jobs+=("$k $s serial 10000 serial_repeat --ref $ref")
  jobs+=("$k $s by-network 10000 by-network --ref $ref")
  for t in $TARGETS; do
    jobs+=("$k $s by-subnetwork-jit $t jit_$t --ref $ref")
    jobs+=("$k $s by-subnetwork-jit-clustered $t jitc_$t --ref $ref")
  done
done; done
printf '%s\n' "${jobs[@]}" | xargs -P "${JOBS:-3}" -L 1 bash -c 'run_one "$@"' _

# --- 3. analysis, provenance, check --------------------------------------------------------
# Subnetwork boundaries at each target size, from T-Route's own build_subnetworks.
k0=$(echo $KERNELS | awk '{print $NF}')
"$(cat "build/troute/$k0.env")/.venv/bin/python" subnetworks.py "$CASE" $TARGETS 2>&1 | grep -v "supernetwork connections"
uv run --locked python analyze.py | tee results/summary_table.md
KERNELS="$KERNELS" uv run --locked python -c "
import json, os, sys
from pathlib import Path
sys.path.insert(0, '.')
import provenance
S = Path('../short_ts_switch/build/inputs/potomac_storm')
inputs = {f'potomac_storm/{f}': S / f for f in ('RouteLink.nc', 'restart.pkl', 'segments.parquet', 'case.json')}
builds = {}
for k in os.environ['KERNELS'].split():
    info = json.loads((Path(Path(f'build/troute/{k}.env').read_text().strip()) / 'build/build_info.json').read_text())
    builds[k] = {x: v for x, v in info.items() if x != 'steps'}
first = next(iter(builds.values()))
provenance.write(Path('.').resolve(), Path('results'), inputs=inputs,
    sources={'t-route': {'repo': first['troute_repo'], 'commit': first['troute_commit']}},
    compilers=[['gfortran', '--version'], ['gcc', '--version']],
    extra={'troute_builds': builds})
print('ok      results/provenance.json')
"
uv run --locked python check.py
