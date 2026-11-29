"""Scan stored transcripts with Inspect Scout.

Two scanners, neither of which calls a model:
- `run_integrity`: whether the run crashed or was cut off (error, limit, or a last answer
  that stopped at the token limit);
- `eval_awareness`: Scout's grep scanner over the model's own messages, using the
  package's phrase list.
"""

from __future__ import annotations

from pathlib import Path

from inspect_scout import Result, Scanner, Transcript, grep_scanner, scan, scan_results_df, scanner, transcripts_from

from .logs import CUT_OFF_STOP_REASONS


@scanner(messages="all", events=["model"])
def run_integrity() -> Scanner[Transcript]:
    async def scan_one(transcript: Transcript) -> list[Result]:
        crashed = bool(transcript.error)
        limited = bool(transcript.limit)
        last_stop = None
        for event in transcript.events or []:
            output = getattr(event, "output", None)
            if output is not None and getattr(output, "choices", None):
                last_stop = output.stop_reason
        cut_off = (not crashed) and (limited or last_stop in CUT_OFF_STOP_REASONS)
        return [
            Result(label="crashed", value=crashed, explanation=transcript.error or None),
            Result(
                label="cut_off",
                value=cut_off,
                explanation=(f"limit: {transcript.limit}" if limited else f"stop reason: {last_stop}") if cut_off else None,
            ),
        ]

    return scan_one


def eval_awareness_scanner(patterns: list[str]):
    @scanner(name="eval_awareness", messages=["assistant"])
    def eval_awareness() -> Scanner[Transcript]:
        return grep_scanner(patterns)

    return eval_awareness()


def run_scans(log_dir: Path, scans_dir: Path, patterns: list[str]) -> Path:
    """Scan every transcript under log_dir. Returns the scan results location."""
    status = scan(
        scanners={"run_integrity": run_integrity(), "eval_awareness": eval_awareness_scanner(patterns)},
        transcripts=transcripts_from(str(log_dir)),
        scans=str(scans_dir),
        display="none",
        max_processes=1,
        fail_on_error=True,
    )
    if not status.complete:
        raise RuntimeError(f"Scout scan did not complete: {status}")
    return Path(status.location)


def summarise(location: Path) -> dict:
    """Counts per transcript: crashed, cut_off, eval_awareness (at least one match)."""
    results = scan_results_df(str(location), rows="results")
    frames = results.scanners
    out = {"crashed": 0, "cut_off": 0, "eval_awareness": 0, "transcripts": 0}
    integrity = frames["run_integrity"]
    out["transcripts"] = int(integrity["transcript_id"].nunique())
    for label in ("crashed", "cut_off"):
        rows = integrity[integrity["label"] == label]
        out[label] = int(rows[rows["value"].astype(str).str.lower() == "true"]["transcript_id"].nunique())
    aware = frames["eval_awareness"]
    values = aware["value"].apply(lambda v: int(v) if str(v).lstrip("-").isdigit() else 0)
    out["eval_awareness"] = int(aware[values > 0]["transcript_id"].nunique())
    return out
