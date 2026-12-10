# Do by-subnetwork runs reproduce serial runs bit for bit?

*AI-written (Claude, 2026-12-09); not yet reviewed.*

## Question

T-Route can split a river network into subnetworks and route them in parallel
(`parallel_compute_method: by-subnetwork-jit` or `by-subnetwork-jit-clustered`). Issue
[NOAA-OWP/t-route#504](https://github.com/NOAA-OWP/t-route/issues/504) (open since
2021-12-07) reports that these runs do not match serial or by-network runs bit for bit,
and that their results change with `subnetwork_target_size`. The issue also shows two calls
to `compute_reach_kernel` with identical printed inputs that return different velocity and
depth. That points to the kernel reading uninitialized memory, not to a different order of
summation.

[`../kernel_fixes/`](../kernel_fixes/) patch 0001 removes the Muskingum-Cunge kernel's
uninitialized reads (`secant2_h` reads `Qj` and `C1..C4`, which are `intent(out)`, on
entry). So the question is:

**With the kernel corrected, do by-subnetwork runs reproduce serial runs bit for bit, at
any subnetwork size? And does the kernel as published (CIROH-UA `d29f663`) still show the
issue's behaviour?**

## Method

- **T-Route:** CIROH-UA/t-route
  [`d29f663`](https://github.com/CIROH-UA/t-route/commit/d29f663ac23f435b2e5c176f6e0d22ac4528c6a6),
  built by `../short_ts_switch/build_troute.py` (T-Route's own makefiles and flags, `-O2`),
  with three MC kernels:
  - `unpatched`: as published;
  - `L1`: patch 0001 only (the uninitialized reads);
  - `corrected`: patches 0001–0008, the default kernel of this repository.
- **Reused builds and inputs.** An existing build of another experiment is reused when
  that build's own check passes (same commit, kernel and patch SHA-256s), and it is only
  read. Here:
  - the `unpatched` build of `../short_ts_switch` was reused;
  - the existing `corrected` builds were not, because their recorded patch hashes no longer
    match `../kernel_fixes/patches`. `corrected` and `L1` were built in
    `build/troute/<kernel>/`, as `../kernel_fixes/troute_compare.sh` does.
- **Case:** `../short_ts_switch`'s `potomac_storm`: NWM v3.1.7 Potomac network, 16,454
  segments, one independent network, synthetic 25 mm storm, 40 days. Settings:
  - dt = 300 s (11,520 steps), 24-h forcing loops, waterbodies not broken out, no data
    assimilation (the same settings as `../short_ts_switch/run_troute.py`);
  - `assume_short_ts` True and False.
- **Modes,** for each kernel and setting:
  - `serial`, run twice: the first run is the reference, the second is a control;
  - `by-network`;
  - `by-subnetwork-jit` and `by-subnetwork-jit-clustered` at `subnetwork_target_size`
    100000, 10000, 2000, 500 and 100.

  `cpu_pool` = 4 for the parallel modes. The valid keys and values come from
  `troute-config` at `d29f663` (`compute_parameters.py`): `serial`, `by-network`,
  `by-subnetwork-jit`, `by-subnetwork-jit-clustered`, `by-subnetwork-diffusive` and `bmi`.
  The last two were not tested.
- **Subnetworks.** `subnetworks.py` records what T-Route's own `build_subnetworks` makes from
  T-Route's own connections:

  | target size | subnetworks | orders | connecting nodes | clusters (jit-clustered) |
  |---|---|---|---|---|
  | 100000 | 1 | 1 | 0 | 1 |
  | 10000 | 28 | 2 | 27 | 2 |
  | 2000 | 81 | 6 | 80 | 11 |
  | 500 | 178 | 12 | 177 | 37 |
  | 100 | 425 | 32 | 424 | 169 |

  A connecting node is a segment computed in one subnetwork and passed to the next as an
  off-network upstream result. The network has 6,016 two-way and 26 three-way junctions.
- **Comparison** (`run_mode.py`). T-Route's output writer is replaced by a function that
  receives every loop's float32 flow, velocity and depth for every segment and step. This
  is what T-Route returns before any output file is written.
  - The serial reference is saved in full: 16,454 × 11,520 × 3 values.
  - Every other run is compared with it as it runs. The test is bitwise: the float32 bit
    patterns must be equal. The comparison also records max absolute and relative
    differences, the number of differing values, and each segment's first differing step.
  - For runs that differ, `analyze.py` finds the "origins": differing segments whose
    immediate upstream segments do not differ at a step they depend on. These are places
    where a difference arose rather than arrived from upstream. Each origin is classed as
    directly below a subnetwork boundary, or elsewhere.
  - `check.py` cross-checks the bitwise flag against a SHA-256 of the full output.

## Results (macOS arm64, Apple M4 Max, Homebrew GCC 16.2.0; 2026-12-09)

Each cell is 189,550,080 values per variable (16,454 segments × 11,520 steps). "Equal" means
every flow, velocity and depth value is bitwise equal to that kernel's serial run.

| Kernel | Serial, 2nd run | by-network | by-subnetwork, target 100000 (1 subnetwork) | by-subnetwork-jit, targets 10000 / 2000 / 500 / 100 | by-subnetwork-jit-clustered, same targets |
|---|---|---|---|---|---|
| unpatched, short_ts True | equal | equal | equal (both modes) | **differ** at every target | **differ** at every target |
| unpatched, short_ts False | equal | equal | equal (both modes) | **differ** at every target | **differ** at every target |
| L1 (0001 only), True and False | equal | equal | equal | equal at every target | equal at every target |
| corrected (0001–0008), True and False | equal | equal | equal | equal at every target | equal at every target |

**Unpatched kernel, by-subnetwork runs against serial.** Values differing are flow / velocity
/ depth. Max abs diff is in m³/s, m/s and m. Origins are the differing segments where a
difference arose, as defined under Method.

| short_ts | mode | target | values differing (Q / v / h) | max abs diff (Q / v / h) | segments differing | origins: below a boundary / elsewhere |
|---|---|---|---|---|---|---|
| True | jit | 10000 | 1,175,197 / 865,642 / 1,116,806 | 0.0096 / 0.0053 / 0.17 | 1,156 | 18 / 210 |
| True | jit | 2000 | 1,592,789 / 1,073,175 / 1,502,682 | 0.035 / 0.18 / 0.42 | 2,421 | 44 / 545 |
| True | jit | 500 | 3,336,620 / 2,561,510 / 3,315,003 | 0.31 / 0.70 / 0.54 | 3,818 | 106 / 864 |
| True | jit | 100 | 5,035,488 / 3,936,186 / 5,132,360 | 0.16 / 0.28 / 0.38 | 6,245 | 234 / 1,581 |
| True | jit-clustered | 10000 | 1,121,700 / 837,030 / 1,079,660 | 0.0096 / 0.0040 / 0.14 | 1,163 | 14 / 213 |
| True | jit-clustered | 2000 | 1,613,044 / 1,069,558 / 1,491,010 | 0.035 / 0.18 / 0.42 | 2,420 | 30 / 547 |
| True | jit-clustered | 500 | 3,320,995 / 2,564,607 / 3,308,671 | 0.31 / 0.70 / 0.54 | 3,789 | 87 / 845 |
| True | jit-clustered | 100 | 5,121,853 / 4,089,363 / 5,285,062 | 0.16 / 0.28 / 0.38 | 6,167 | 211 / 1,545 |
| False | jit | 10000 | 2,550,789 / 1,884,053 / 2,427,232 | 4.7 / 4.1 / 2.5 | 1,314 | 16 / 247 |
| False | jit | 2000 | 3,649,614 / 2,625,416 / 3,422,210 | 29 / 1.5 / 7.1 | 2,803 | 40 / 630 |
| False | jit | 500 | 4,844,681 / 3,695,775 / 4,605,876 | 53 / 3.7 / 8.4 | 4,255 | 89 / 952 |
| False | jit | 100 | 8,819,155 / 7,068,815 / 8,700,838 | 32 / 3.7 / 38 | 6,874 | 186 / 1,716 |
| False | jit-clustered | 10000 | 2,439,074 / 1,763,126 / 2,322,714 | 4.7 / 4.1 / 2.5 | 1,313 | 13 / 246 |
| False | jit-clustered | 2000 | 3,727,087 / 2,696,246 / 3,475,734 | 31 / 1.4 / 7.3 | 2,819 | 23 / 641 |
| False | jit-clustered | 500 | 4,894,166 / 3,752,215 / 4,686,940 | 53 / 3.7 / 10 | 4,278 | 69 / 947 |
| False | jit-clustered | 100 | 9,154,003 / 7,249,318 / 8,971,651 | 33 / 3.7 / 63 | 6,823 | 148 / 1,696 |

Full table, with relative differences: `results/summary_table.md`; all numbers:
`results/summary.json` (recorded in `expected/expected.json`).

What this shows, for this case and this build:

- **Corrected kernel: every by-subnetwork run reproduces the serial run bit for bit.** This
  holds for both modes, all five target sizes (1 to 425 subnetworks, up to 32 orders) and
  both `assume_short_ts` settings: 0 of 568,650,240 values differ in each of the 20 runs.
- **Patch 0001 alone (L1) is enough.** The solver changes 0006–0008 are not needed for
  parity. This is consistent with the uninitialized reads in `secant2_h` being the cause.
- **The published kernel reproduces issue #504.**
  - By-subnetwork results differ from serial whenever there is more than one subnetwork.
  - They differ between target sizes and between the jit and jit-clustered modes.
  - With a target large enough for a single subnetwork, they match exactly, as the issue
    describes.
  - The share of differing values grows as subnetworks shrink: 0.6% at target 10000 and
    2.7% at target 100 (short_ts True, flow).
- **Where the differences start (unpatched).** Every differing run first differs at its
  second routing step (10 min). At that step 1 to 27 segments differ. Some of them are
  directly below a subnetwork boundary, most are not: 1 of 3 at target 10000 (jit, short_ts
  True), 11 of 25 at target 100.
  - All values of the first step were bitwise equal, and the forcing and parameters are the
    same. So these segments' inputs at the second step were the same as in the serial run.
    Same inputs, different outputs: the issue's symptom.
  - Over the whole run, 87–97% of origins are not directly below a boundary. Segments
    below a boundary are over-represented among origins: 372 segments, 2.3% of the
    network, hold 13% of the origins at target 100 (jit, short_ts True). But most
    differences do not enter through the off-network upstream boundary values. They
    arise wherever the kernel's leftover memory differs. That depends on what ran before
    the call, and splitting the network changes that.
  - The issue saw errors only in reaches downstream of two "offnetwork-upstream" reaches, in a
    different network and code version. This experiment does not test why the two differ.
- **The published kernel is repeatable when the call sequence is the same.** A second serial
  run in a fresh process, and the by-network run (one network, so one job in a worker
  process), are bitwise equal to the first serial run.
- **The differences are not always negligible.**
  - With `assume_short_ts` True the largest flow difference is 0.31 m³/s.
  - With False it reaches 53 m³/s on some segment and step. The largest relative flow
    difference is 1.7 × 10³ (`max_rel_diff` in `results/summary.json`; it is relative to
    the serial value, which can be small).
  - These are single values, maxima over 190 million. This experiment does not summarize
    them as hydrograph changes.

## How to run

```bash
repro/subnetwork_bitwise/run.sh    # ~35 min on a 16-core Mac; 14 GB scratch in build/full/
```

Needs what `../short_ts_switch` needs (uv, gfortran, make, git, netCDF-C/Fortran), and
`../short_ts_switch/run.sh` run first: its `data/` and `build/inputs/` are reused.
- **Options:** `KERNELS` (default `unpatched L1 corrected`), `TARGETS`, `STS_SETTINGS`,
  `CPU` (cpu_pool, 4) and `JOBS` (runs at once, 3). `FORCE=1` reruns.
- **Steps:**
  1. builds or reuses one T-Route per kernel;
  2. runs the serial references, then the other 12 runs per kernel and setting
     (`run_mode.py`, about 1 min each);
  3. runs `subnetworks.py`, `analyze.py`, provenance and `check.py`.
- **Scratch:** the serial references are kept in `build/full/` (2.3 GB each) so that runs
  can be added later. Delete them when done.

`check.py` (495 checks, all passing on 2026-12-09) checks:
- every run is present and finite;
- the bitwise flag agrees with the output hash;
- the controls are equal to serial;
- every corrected by-subnetwork run is bitwise equal to serial;
- every run's equal/differ result matches `expected/expected.json`.

## Caveats

- **One case, one platform, one compiler** (macOS arm64, GCC 16.2.0 at T-Route's `-O2`).
  - The corrected kernel's parity rests on it reading no undefined value. That is shown by
    `../kernel_fixes`' `-finit-real=snan` build, which is compiler-independent evidence.
  - The parity itself was observed only here.
  - What the unpatched kernel does depends on compiler, flags and process state. Its counts
    and sizes are not portable, and neither are its equal/differ results.
- **Configurations not exercised:**
  - waterbodies broken out (reservoirs as subnetwork boundaries);
  - data assimilation;
  - `by-subnetwork-diffusive` and `bmi`;
  - other `cpu_pool` values;
  - other networks (the issue's network, LowerColorado, CONUS).
- **What "bit for bit" covers:** T-Route's float32 flow, velocity and depth arrays in memory,
  at every step. It does not cover the output files. It also does not cover runs with
  different loop lengths: serial and parallel here use the same 24-h loops.
- **Clustered mode with large targets:** with jit-clustered at target 10000, the 28
  subnetworks are packed into 2 clusters, so each job routes several subnetworks.
