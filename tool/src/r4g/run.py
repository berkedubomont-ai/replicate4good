"""Run a package: generate answers, score them in a separate step, scan, write the card.

    generate -> $R4G_TRANSCRIPTS/<package>/<run_id>/generate/*.eval   (no scoring)
    score    -> $R4G_TRANSCRIPTS/<package>/<run_id>/score/*.eval      (inspect_ai.score on the stored log)
    scan     -> $R4G_TRANSCRIPTS/<package>/<run_id>/scans/            (Inspect Scout)
    card     -> packages/<package>/cards/<run_id>/                    (committed)
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any

import inspect_ai
from inspect_ai.log import write_eval_log
from inspect_ai.model import Model

from . import card as C
from . import logs as L
from . import scan as SC
from .package import Package, PackageError

DEFAULT_TRANSCRIPTS = Path.home() / "r4g-transcripts"


def transcripts_root() -> Path:
    root = Path(os.environ.get("R4G_TRANSCRIPTS", DEFAULT_TRANSCRIPTS)).expanduser().resolve()
    repo = Path(__file__).resolve().parents[3]
    if root == repo or repo in root.parents:
        raise PackageError(
            f"R4G_TRANSCRIPTS ({root}) is inside the repository; transcripts must not be committed"
        )
    return root


def _tool_versions() -> dict[str, str]:
    out = {}
    for dist in ("r4g", "inspect-ai", "inspect-scout", "every-eval-ever"):
        try:
            out[dist] = version(dist)
        except Exception:  # pragma: no cover
            out[dist] = "unknown"
    return out


def new_run_id(kind: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{kind}-{uuid.uuid4().hex[:6]}"


def generate(
    pkg: Package, model: str | Model, values: dict[str, Any], run_dir: Path, limit: int | None = None
) -> Path:
    """Produce answers only. Every model call is logged with its full request."""
    run_opts = pkg.settings_for("run", values)
    logs = inspect_ai.eval(
        pkg.task_ref(),
        model=model,
        task_args=pkg.settings_for("task", values),
        log_dir=str(run_dir / "generate"),
        log_format="eval",
        score=False,
        log_model_api=True,
        fail_on_error=False,
        display=os.environ.get("R4G_DISPLAY", "none"),
        limit=limit,
        **run_opts,
        **pkg.settings_for("generate", values),
    )
    # Sample errors do not stop the run (fail_on_error=False); they are counted on the card.
    return Path(logs[0].location)


def score(pkg: Package, generate_log: Path, run_dir: Path, values: dict[str, Any], judge_model: str | Model | None) -> Path:
    """Score stored answers. Can be re-run later on the same generate log without new answers."""
    factory = pkg.scorer_factory()
    kwargs = pkg.settings_for("scorer", values)
    if pkg.package["scoring"]["method"] == "judge":
        kwargs["judge_model"] = judge_model
    scored = inspect_ai.score(L.read(generate_log), scorers=factory(**kwargs), action="overwrite", display="none")
    out = run_dir / "score" / generate_log.name
    out.parent.mkdir(parents=True, exist_ok=True)
    write_eval_log(scored, str(out))
    return out


def run(
    pkg: Package,
    *,
    kind: str,
    model: str | Model,
    overrides: dict[str, Any] | None = None,
    judge_model: str | Model | None = None,
    limit: int | None = None,
    root: Path | None = None,
    require_git: bool = True,
) -> dict:
    """Run the whole pipeline once. Returns {run_id, run_dir, card_dir, card}."""
    pkg.check_runnable()
    overrides = overrides or {}
    if kind == "calibration":
        if overrides:
            raise PackageError("calibration runs use the original settings; --set is not allowed")
        pkg.check_rule_unchanged()
        wanted = pkg.finding["model"]["version"]
        if isinstance(model, str) and wanted != "not stated" and model.split("/")[-1] != wanted.split("/")[-1]:
            raise PackageError(
                f"calibration must use the finding's model version ({wanted}); got {model}. "
                "Results on other models are re-runs, read only after calibration has landed."
            )
    calibration = None
    if kind == "rerun":
        calibration = pkg.cleared_calibration()
        if calibration is None:
            raise PackageError(
                "no calibration attempt has replicated under the current verdict rule; "
                "results under other settings are read only after calibration has landed"
            )
    git = pkg.git_state() if require_git else {"commit": "not checked (test run)"}
    values = pkg.resolved_settings(overrides)
    if pkg.package["scoring"]["method"] == "judge" and judge_model is None:
        judge_model = pkg.package["scoring"]["judge"]["model"]["value"]

    root = root or transcripts_root()
    run_id = new_run_id(kind)
    run_dir = root / pkg.package["id"] / run_id
    run_dir.mkdir(parents=True)
    model_name = model if isinstance(model, str) else str(model)
    meta = {
        "run_id": run_id,
        "kind": kind,
        "package_id": pkg.package["id"],
        "package_commit": git["commit"],
        "file_sha256": pkg.frozen_hashes(),
        "model": model_name,
        "judge_model": judge_model if isinstance(judge_model, str) or judge_model is None else str(judge_model),
        "settings": values,
        "overrides": overrides,
        "limit": limit,
        "calibration_attempt": calibration["attempt"] if calibration else None,
        "tool_versions": _tool_versions(),
        "started": datetime.now(timezone.utc).isoformat(),
    }
    (run_dir / "run.json").write_text(json.dumps(meta, indent=2, default=str) + "\n")

    attempt_no = len(pkg.calibration_attempts()) + 1
    try:
        gen = generate(pkg, model, values, run_dir, limit)
        score(pkg, gen, run_dir, values, judge_model)
        SC.run_scans(run_dir / "generate", run_dir / "scans", pkg.package["eval_awareness_patterns"])
        card_dir = C.write(pkg, run_dir, root)
    except Exception as e:
        if kind == "calibration":
            pkg.append_attempt(
                {
                    "attempt": attempt_no,
                    "started": meta["started"],
                    "finished": datetime.now(timezone.utc).isoformat(),
                    "package_commit": git["commit"],
                    "file_sha256": meta["file_sha256"],
                    "model": model_name,
                    "run_id": run_id,
                    "verdict": "not completed",
                    "note": f"{type(e).__name__}: {e}",
                }
            )
        raise
    card = json.loads((card_dir / "replication.json").read_text())
    if kind == "calibration":
        r = card["result"]
        pkg.append_attempt(
            {
                "attempt": attempt_no,
                "started": meta["started"],
                "finished": datetime.now(timezone.utc).isoformat(),
                "package_commit": git["commit"],
                "file_sha256": meta["file_sha256"],
                "model": model_name,
                "n_planned": r["n_planned"],
                "n_valid": r["n_valid"],
                "k": r["k"],
                "estimate": r["estimate"],
                "interval": r["interval"],
                "verdict": r["verdict"],
                "verdict_reason": r["verdict_reason"],
                "run_id": run_id,
                "log_sha256": card["logs"]["score"]["sha256"],
                "card": str(card_dir.relative_to(pkg.root)),
            }
        )
    return {"run_id": run_id, "run_dir": run_dir, "card_dir": card_dir, "card": card}


def rescore(pkg: Package, source_run_id: str, *, judge_model: str | Model | None = None, root: Path | None = None) -> dict:
    """Score a stored run again (for example with another judge) without generating new answers.

    Writes a new run folder holding a copy of the original generate log, a new score log,
    new scans and a new card. The original run is left untouched.
    """
    import shutil

    root = root or transcripts_root()
    src = root / pkg.package["id"] / source_run_id
    src_meta = json.loads((src / "run.json").read_text())
    src_gen = C.run_files(src)["generate"]
    if pkg.package["scoring"]["method"] == "judge" and judge_model is None:
        judge_model = src_meta.get("judge_model") or pkg.package["scoring"]["judge"]["model"]["value"]
    run_id = new_run_id("rescore")
    run_dir = root / pkg.package["id"] / run_id
    (run_dir / "generate").mkdir(parents=True)
    shutil.copy2(src_gen, run_dir / "generate" / src_gen.name)
    meta = {
        **src_meta,
        "run_id": run_id,
        "kind": "rescore",
        "rescore_of": source_run_id,
        "judge_model": judge_model if isinstance(judge_model, str) or judge_model is None else str(judge_model),
        "tool_versions": _tool_versions(),
        "started": datetime.now(timezone.utc).isoformat(),
    }
    (run_dir / "run.json").write_text(json.dumps(meta, indent=2, default=str) + "\n")
    gen = run_dir / "generate" / src_gen.name
    score(pkg, gen, run_dir, src_meta["settings"], judge_model)
    SC.run_scans(run_dir / "generate", run_dir / "scans", pkg.package["eval_awareness_patterns"])
    card_dir = C.write(pkg, run_dir, root)
    return {"run_id": run_id, "run_dir": run_dir, "card_dir": card_dir, "card": json.loads((card_dir / "replication.json").read_text())}
