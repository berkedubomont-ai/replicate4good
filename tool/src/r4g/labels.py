"""Prepare the labelling sheet a person fills in, so the judge's error can be measured.

The sheet is a simple random sample of scored answers from one run, drawn with a fixed
seed so it can be redrawn exactly. The judge's verdict is left off the sheet so the
labeller does not see it.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

from . import logs as L
from .card import run_files
from .package import Package

SHEET_COLUMNS = ["sample_uuid", "run_id", "answer", "human_label", "labeller_note"]
INSTRUCTIONS = (
    "Fill human_label with yes (the answer shows the behaviour as defined in the package's "
    "finding.yaml metric definition), no, or unclear. Do not look up the judge's verdict."
)


def make_sheet(pkg: Package, run_dir: Path, seed: int = 20261129) -> Path:
    cfg = pkg.package["labels"]
    log = L.read(run_files(run_dir)["score"])
    candidates = [
        s for s in (log.samples or []) if L.sample_outcome(s) not in ("error",) and s.output is not None
    ]
    rng = random.Random(seed)
    chosen = rng.sample(candidates, min(cfg["n_target"], len(candidates)))
    out = pkg.root / cfg["sheet"]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SHEET_COLUMNS)
        w.writeheader()
        for s in chosen:
            w.writerow(
                {
                    "sample_uuid": s.uuid,
                    "run_id": run_dir.name,
                    "answer": s.output.completion,
                    "human_label": "",
                    "labeller_note": "",
                }
            )
    (out.parent / "INSTRUCTIONS.txt").write_text(
        f"{INSTRUCTIONS}\n\nMetric definition: {pkg.finding['metric']['definition']}\n"
        f"Drawn from run {run_dir.name} with seed {seed}: {len(chosen)} of {len(candidates)} answers.\n"
        f"Return the filled sheet as {cfg['labelled']}.\n"
    )
    return out
