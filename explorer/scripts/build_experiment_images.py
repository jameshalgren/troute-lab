# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow==12.0.0"]
# ///
"""Web-sized take-home images for the Experiments catalog page (experiments/index.html).

Each image is a resized (and in one case cropped) copy of a figure that an experiment's
own scripts write into repro/<experiment>/figures/ or repro/<experiment>/results/. Nothing
is redrawn here. Rerun after rerunning an experiment whose figure is listed below:

    uv run explorer/scripts/build_experiment_images.py
    uv run explorer/scripts/build_experiment_images.py --from DIR
        # read the figures from DIR/repro/... instead of this repo's repro/

The results/ folders are not committed, so the source figures exist only in a checkout
where the experiment has been run. Missing sources are reported and skipped, and the
committed image is kept.

Run stamps. Each experiment's run writes results/provenance.json (repro/*/provenance.py):
the run time and the commit of the checkout it ran in, with a flag if the experiment folder
had uncommitted changes. This script copies those facts into img/stamps.json, which the
page shows under each image ("Run 9 Oct 2026. Commit 6d480b7."), and into the PNG's text
metadata. It also warns when a run had uncommitted changes, when the experiment's code has
changed since the run's commit, or when there is no run record at all.

The page links each commit to that version of the experiment in this repo. All git
questions are asked of the experiment's own folder. A commit this repo doesn't have (a
run made in some other working copy before the experiments moved here, 2026-12-07) is
stamped "(private working repo)", with no link, and the script warns. So does a commit
that isn't on GitHub's main yet (push before deploying).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "explorer" / "experiments" / "img"
STAMPS = OUT / "stamps.json"
PUBLIC_REPO = "jameshalgren/troute-lab"  # as in the public repo's data_bundles.json "repo"

# name (= the experiment folder under repro/) -> (source figure, crop boxes as fractions
#   (left, top, right, bottom) stacked top to bottom, or None for the whole figure;
#   output width in px)
IMAGES = {
    # the run's own output (run.sh also refreshes the README's copy in figures/)
    "wrfhydro_mc_x_factor": ("repro/wrfhydro_mc_x_factor/results/fig_potomac_map.png", None, 1000),
    # four-gauge hydrographs, assumption on vs off (fig_gauges.py; James's choice 2026-12-04)
    "short_ts_switch": ("repro/short_ts_switch/results/fig_gauge_hydrographs.png", None, 1275),
    "network_stats": ("repro/network_stats/results/fig_makespan.png", None, 800),
    # panel F (candidate: mainstem + fringes, error-flagged, surveyable) with its caption;
    # James's choice 2026-12-07. The panel title (with its "B ∩" jargon) and the figure's v3.1.6 title are cropped out.
    "diffusive_mainstem": ("repro/diffusive_mainstem/results/fig_config_maps.png",
                           [(0.497, 0.72, 1.0, 0.985)], 900),
    "mc_courant_timestep": ("repro/mc_courant_timestep/results/courant_test_hydrographs.png", None, 900),
}


def git(src_root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(src_root), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def origin_repo(d: Path) -> str | None:
    """owner/name of the GitHub origin of the repo that holds folder d, if any."""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", git(d, "remote", "get-url", "origin"))
    return m.group(1) if m else None


def has_commit(d: Path, commit: str) -> bool:
    return subprocess.run(["git", "-C", str(d), "cat-file", "-e", f"{commit}^{{commit}}"],
                          capture_output=True).returncode == 0


def run_stamp(src_root: Path, name: str) -> dict:
    """The run record for one experiment, from its results/provenance.json."""
    exp = (src_root / "repro" / name).resolve()  # follows the repro link into the public repo
    prov = exp / "results" / "provenance.json"
    if not prov.exists():
        return {"run_utc": None, "commit": None, "uncommitted_changes": None,
                "note": f"no run record (repro/{name}/results/provenance.json)"}
    d = json.loads(prov.read_text())
    pr = d.get("paper_repo") or {}  # the checkout the run happened in (key name is historical)
    commit = pr.get("commit")
    # a real commit ID (early runs in a repo with no commits recorded the word "HEAD")
    commit = commit if commit and re.fullmatch(r"[0-9a-f]{40}", commit) else None
    public = bool(commit) and origin_repo(exp) == PUBLIC_REPO and has_commit(exp, commit)
    return {"run_utc": d.get("timestamp_utc"), "commit": commit,
            "uncommitted_changes": pr.get("experiment_dir_has_uncommitted_changes"),
            "public": public,
            "code_url": f"https://github.com/{PUBLIC_REPO}/tree/{commit}/repro/{name}" if public else None}


def warnings(src_root: Path, name: str, st: dict) -> list[str]:
    w = []
    if st["run_utc"] is None:
        w.append(st["note"])
        return w
    exp = (src_root / "repro" / name).resolve()
    if not st.get("public"):
        w.append(f"the run's commit {(st['commit'] or 'not recorded')[:12]} is not in {PUBLIC_REPO}: "
                 "the page will cite a private commit, or none")
        return w
    if not git(exp, "branch", "-r", "--contains", st["commit"]):
        w.append(f"the run's commit {st['commit'][:7]} is not on GitHub yet: push before deploying, "
                 "or the stamp's link will not open")
    if st["uncommitted_changes"]:
        w.append(f"the run had uncommitted changes in repro/{name}/ (commit {st['commit'][:7]} "
                 "does not hold all of the code that ran)")
    if st["commit"]:
        changed = git(exp, "diff", "--relative", "--name-only", st["commit"], "HEAD", "--", ".",
                      ":!README.md", ":!results")
        if changed:
            files = changed.splitlines()
            w.append(f"code changed since the run's commit {st['commit'][:7]}: " + ", ".join(files))
    return w


def build(src_root: Path, name: str, src: str, boxes, width: int) -> dict | None:
    p = src_root / src
    if not p.exists():
        print(f"skip {name}: {src} not found (run the experiment first)")
        return None
    im = Image.open(p).convert("RGB")
    if boxes:
        W, H = im.size
        parts = [im.crop((round(l * W), round(t * H), round(r * W), round(b * H))) for l, t, r, b in boxes]
        im = Image.new("RGB", (max(x.width for x in parts), sum(x.height for x in parts)), "white")
        y = 0
        for x in parts:
            im.paste(x, (0, y))
            y += x.height
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)

    st = {"source": src, **run_stamp(src_root, name)}
    meta = PngInfo()
    # no private repo names or local paths here: the PNG is published
    meta.add_text("Source", (f"{PUBLIC_REPO} " if st.get("public") else "private working repo ") + src)
    meta.add_text("Run", st["run_utc"] or "not recorded")
    meta.add_text("Commit", (st["commit"] or "not recorded")
                  + (" (with uncommitted changes)" if st["uncommitted_changes"] else ""))

    OUT.mkdir(parents=True, exist_ok=True)
    dst = OUT / f"{name}.png"
    im.save(dst, optimize=True, pnginfo=meta)
    run = (datetime.fromisoformat(st["run_utc"]).strftime("%d %b %Y") if st["run_utc"] else "not recorded")
    print(f"{dst.relative_to(ROOT)}  {im.width}x{im.height}  {dst.stat().st_size / 1024:.0f} KB  <- {src}"
          f"  [run {run}, commit {(st['commit'] or '-')[:7]}]")
    for msg in warnings(src_root, name, st):
        print(f"  WARNING {name}: {msg}")
    return st


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="src_root", type=Path, default=ROOT)
    a = ap.parse_args()
    stamps = json.loads(STAMPS.read_text()) if STAMPS.exists() else {}
    for k, v in IMAGES.items():
        st = build(a.src_root.resolve(), k, *v)
        if st is not None:  # a skipped image keeps its earlier stamp, like its committed PNG
            stamps[k] = st
    STAMPS.write_text(json.dumps(stamps, indent=2) + "\n")
    print(f"{STAMPS.relative_to(ROOT)}  ({len(stamps)} stamps)")
