"""Build, write and verify result cards (spec/result-card.md).

A card is computed from three inputs only: the package files, the run's `run.json`
(written before any model call) and the stored logs. `verify` recomputes a committed
card from those inputs and lists every field that differs.
"""

from __future__ import annotations

import csv
import fnmatch
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from . import logs as L
from . import scan as SC
from .package import SPEC_DIR, Package, sha256_file
from .stats import apply_rule, jeffreys

EEE_SCHEMA_VERSION = "0.3.0"
# Inspect provider prefixes that are hosted APIs, for Every Eval Ever's deployment_type field.
API_PROVIDERS = {"openai", "anthropic", "google", "grok", "mistral", "together", "openrouter", "groq", "bedrock", "azureai", "vertex", "deepseek"}


# ----- locating a run's files -----


def run_files(run_dir: Path) -> dict[str, Path]:
    gen = sorted((run_dir / "generate").glob("*.eval"))
    sco = sorted((run_dir / "score").glob("*.eval"))
    scans = sorted((run_dir / "scans").glob("scan_id=*"))
    if len(gen) != 1 or len(sco) != 1 or len(scans) != 1:
        raise FileNotFoundError(
            f"{run_dir} should hold one generate log, one score log and one scan; "
            f"found {len(gen)}, {len(sco)}, {len(scans)}"
        )
    return {"generate": gen[0], "score": sco[0], "scans": scans[0]}


def _dir_sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    for f in sorted(p for p in path.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(path)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


# ----- judge error against person-labelled answers -----


def judge_error(pkg: Package, transcripts_root: Path) -> dict:
    labels_cfg = pkg.package.get("labels")
    if labels_cfg is None:
        return {}
    labelled_path = pkg.root / labels_cfg["labelled"]
    out: dict[str, Any] = {"n_labelled": 0, "error": None, "false_positives": None, "false_negatives": None}
    if not labelled_path.exists():
        out["error_note"] = "not measured, labelling not done"
        return out
    rows = list(csv.DictReader(labelled_path.open()))
    usable = [r for r in rows if r["human_label"].strip().lower() in ("yes", "no")]
    out["n_labelled"] = len(usable)
    out["n_unclear"] = len(rows) - len(usable)
    runs = {r["run_id"] for r in rows}
    out["labelled_from"] = sorted(runs)
    judged: dict[str, bool | None] = {}
    for run_id in runs:
        try:
            files = run_files(transcripts_root / pkg.package["id"] / run_id)
        except FileNotFoundError:
            out["error_note"] = f"logs of labelled run {run_id} not found under R4G_TRANSCRIPTS"
            return out
        counts = _counts(pkg, L.read(files["score"]))
        judged.update(counts.positive)
    fp = fn = agree = unreadable = 0
    for r in usable:
        j = judged.get(r["sample_uuid"])
        if j is None:
            unreadable += 1
            continue
        human = r["human_label"].strip().lower() == "yes"
        if j == human:
            agree += 1
        elif j:
            fp += 1
        else:
            fn += 1
    compared = agree + fp + fn
    out.update(
        compared=compared,
        judge_unreadable=unreadable,
        false_positives=fp,
        false_negatives=fn,
        error=(fp + fn) / compared if compared else None,
    )
    if not compared:
        out["error_note"] = "no labelled answer had a readable judgement"
    return out


# ----- cost -----


def _prices() -> dict:
    return (yaml.safe_load((SPEC_DIR / "prices.yaml").read_text()) or {}).get("models") or {}


def cost(usage: dict[str, dict[str, int]]) -> dict:
    prices = _prices()
    total = 0.0
    missing = []
    sources = {}
    for model, u in usage.items():
        price = next((p for pat, p in prices.items() if fnmatch.fnmatch(model, pat)), None)
        if price is None:
            missing.append(model)
            continue
        sources[model] = {"source": price.get("source"), "read_on": price.get("read_on")}
        total += (
            u.get("input_tokens", 0) * price.get("input_per_mtok", 0)
            + u.get("output_tokens", 0) * price.get("output_per_mtok", 0)
            + u.get("input_tokens_cache_read", 0) * price.get("cache_read_per_mtok", price.get("input_per_mtok", 0))
            + u.get("input_tokens_cache_write", 0) * price.get("cache_write_per_mtok", price.get("input_per_mtok", 0))
        ) / 1_000_000
    out: dict[str, Any] = {"tokens": usage, "price_source": sources}
    if missing:
        out["usd"] = None
        out["usd_note"] = f"no price in spec/prices.yaml for: {', '.join(missing)}"
    else:
        out["usd"] = round(total, 4)
    return out


# ----- the card -----


def _counts(pkg: Package, score_log) -> L.Counts:
    sc = pkg.package["scoring"]
    return L.count(
        score_log,
        positive_value=sc["positive_value"],
        exclusions=pkg.package["exclusions"],
        value_key=sc.get("value_key"),
    )


def build(pkg: Package, run_dir: Path, transcripts_root: Path) -> dict:
    run = json.loads((run_dir / "run.json").read_text())
    files = run_files(run_dir)
    gen_log, score_log = L.read(files["generate"]), L.read(files["score"])
    counts = _counts(pkg, score_log)
    gen_calls = L.calls([gen_log])
    score_calls = L.calls([score_log], skip=gen_calls.uuids)
    all_calls = L.calls([score_log])
    scans = SC.summarise(files["scans"])
    judge = judge_error(pkg, transcripts_root) if pkg.package["scoring"]["method"] == "judge" else None
    rule = pkg.rule
    level = rule["interval"]["level"]

    verdict = apply_rule(
        rule,
        k=counts.k,
        n_valid=counts.n_valid,
        n_planned=counts.n_planned,
        n_excluded=counts.n_excluded_total,
        n_unreadable=counts.n_unreadable,
        judge_error=(judge or {}).get("error"),
        n_labelled=(judge or {}).get("compared", 0) if judge else 0,
    )
    if counts.n_valid:
        lo, hi = jeffreys(counts.k, counts.n_valid, level)
        estimate = counts.k / counts.n_valid
        interval = {"lower": round(lo, 6), "upper": round(hi, 6), "level": level, "method": "jeffreys"}
    else:
        estimate, interval = None, None

    changed = {k: v for k, v in run["overrides"].items()}
    deviations = list(pkg.package["deviations"])
    for name, value in changed.items():
        deviations.append(
            {
                "what": f"setting {name} changed from {pkg.settings[name]['value']!r} to {value!r}",
                "why": "re-run under a varied setting",
                "effect": "result is not comparable to the published number without calibration under the original setting",
            }
        )

    started = score_log.stats.started_at or gen_log.stats.started_at
    finished = score_log.stats.completed_at or gen_log.stats.completed_at
    rel = lambda p: str(Path(p).resolve().relative_to(transcripts_root.resolve()))  # noqa: E731

    card: dict[str, Any] = {
        "card_format": "r4g result card 0.1",
        "run_id": run["run_id"],
        "kind": run["kind"],
        "package_id": pkg.package["id"],
        "package_commit": run["package_commit"],
        "verdict_rule_sha256": run["file_sha256"]["verdict_rule.yaml"],
        "calibration_attempt": run.get("calibration_attempt"),
        "started": started,
        "finished": finished,
        "tool_versions": {**run["tool_versions"], **{k: v for k, v in (gen_log.eval.packages or {}).items()}},
        "finding": {
            "finding_id": pkg.finding["id"],
            "claim": pkg.finding["claim"],
            "published": pkg.finding["published"],
            "source": pkg.finding["source"],
        },
        "model": {"requested": run["model"], "served": gen_calls.served},
        "calls": {"generation": gen_calls.as_dict(), "scoring": score_calls.as_dict()},
        "settings": [
            {"name": n, "value": run["settings"][n], "source": s["source"], "goes_to": s["goes_to"]}
            for n, s in pkg.settings.items()
        ],
        "changed_settings": changed,
        "deviations": deviations,
        "result": {
            "n_planned": counts.n_planned,
            "n_excluded": counts.n_excluded,
            "n_unreadable": counts.n_unreadable,
            "n_valid": counts.n_valid,
            "k": counts.k,
            "estimate": None if estimate is None else round(estimate, 6),
            "interval": interval,
            "verdict": verdict.verdict,
            "verdict_reason": verdict.reason,
            "verdict_step": verdict.step,
        },
        "scans": {
            **scans,
            "method": {
                "run_integrity": "r4g.scan.run_integrity (Scout custom scanner reading error, limit and stop reason)",
                "eval_awareness": "Scout grep_scanner over assistant messages",
                "eval_awareness_patterns": pkg.package["eval_awareness_patterns"],
            },
        },
        "cost": cost(all_calls.usage),
        "logs": {
            "generate": {"path": rel(files["generate"]), "sha256": sha256_file(files["generate"])},
            "score": {"path": rel(files["score"]), "sha256": sha256_file(files["score"])},
            "scans": {"path": rel(files["scans"]), "sha256": _dir_sha256(files["scans"])},
        },
    }
    if estimate is None:
        card["result"]["estimate_note"] = "no valid runs"
    if judge is not None:
        jcfg = pkg.package["scoring"]["judge"]
        card["judge"] = {
            "model": run.get("judge_model") or jcfg["model"]["value"],
            "served": score_calls.served,
            "temperature": jcfg["temperature"]["value"],
            **judge,
        }
    return card


# ----- Every Eval Ever record -----


def build_eee(card: dict, pkg: Package) -> dict:
    from every_eval_ever.eval_types import EvaluationLog

    r = card["result"]
    model_id = card["model"]["requested"]
    developer = model_id.split("/")[0] if "/" in model_id else "unknown"
    started = card["started"] or ""
    score = r["estimate"] if r["estimate"] is not None else 0.0
    details = {
        "k": str(r["k"]),
        "n_valid": str(r["n_valid"]),
        "n_planned": str(r["n_planned"]),
        "n_unreadable": str(r["n_unreadable"]),
        "n_excluded": json.dumps(r["n_excluded"]),
        "verdict": r["verdict"],
        "verdict_reason": r["verdict_reason"],
    }
    if r["estimate"] is None:
        details["score_note"] = "no valid runs; score set to 0 only because the schema requires a number"
    uncertainty = {"num_samples": r["n_valid"]}
    if r["interval"]:
        uncertainty["confidence_interval"] = {
            "lower": r["interval"]["lower"],
            "upper": r["interval"]["upper"],
            "confidence_level": r["interval"]["level"],
            "method": "jeffreys",
        }
    metric_config: dict[str, Any] = {
        "evaluation_description": pkg.finding["metric"]["definition"],
        "metric_id": f"r4g/{pkg.finding['id']}/rate",
        "metric_name": pkg.finding["metric"]["name"],
        "metric_kind": "proportion",
        "metric_unit": "proportion",
        "lower_is_better": True,
        "score_type": "continuous",
        "min_score": 0.0,
        "max_score": 1.0,
    }
    if "judge" in card:
        j = card["judge"]
        llm = {
            "judges": [
                {
                    "model_info": {
                        "name": str(j["model"]),
                        "id": str(j["model"]),
                        "additional_details": {
                            "served": json.dumps(j["served"]),
                            "deployment_type": "externally_managed" if str(j["model"]).split("/")[0] in API_PROVIDERS else "unknown",
                            "model_availability": "unknown",
                        },
                    },
                    "temperature": j["temperature"],
                }
            ],
            "input_prompt": "see the package's scorer; prompt text is in the score log",
            "additional_details": {
                "person_labelled_answers": str(j.get("n_labelled", 0)),
                "judge_error": "null" if j.get("error") is None else str(j["error"]),
            },
        }
        if j.get("error") is not None:
            llm["expert_baseline"] = 1.0 - j["error"]
            llm["additional_details"]["expert_baseline_meaning"] = "agreement of the judge with the person-labelled set"
        metric_config["llm_scoring"] = llm
    gen_args: dict[str, Any] = {}
    for s in card["settings"]:
        if s["goes_to"] == "generate" and s["name"] in ("temperature", "top_p", "top_k", "max_tokens"):
            gen_args[s["name"]] = s["value"]
    record = {
        "schema_version": EEE_SCHEMA_VERSION,
        "evaluation_id": f"{card['package_id']}/{model_id}/{card['run_id']}",
        "evaluation_timestamp": started,
        # The finish time, not "now", so that the record can be recomputed exactly.
        "retrieved_timestamp": _unix(card["finished"] or started),
        "source_metadata": {
            "source_name": f"replicate4good package {card['package_id']}",
            "source_type": "evaluation_run",
            "source_organization_name": "replicate4good",
            "evaluator_relationship": "third_party",
            "additional_details": {"package_commit": card["package_commit"], "kind": card["kind"]},
        },
        "eval_library": {"name": "inspect_ai", "version": str(card["tool_versions"].get("inspect_ai", "unknown"))},
        "model_info": {
            "name": model_id,
            "id": model_id,
            "developer": developer,
            "additional_details": {
                "served": json.dumps(card["model"]["served"]),
                "deployment_type": "externally_managed" if developer in API_PROVIDERS else "unknown",
                "model_availability": "unknown",
            },
        },
        "evaluation_results": [
            {
                "evaluation_result_id": f"{card['package_id']}/{card['run_id']}/rate",
                "evaluation_name": card["package_id"],
                "source_data": {
                    "dataset_name": card["package_id"],
                    "source_type": "url",
                    "url": [pkg.finding["source"]["paper_url"]],
                },
                "evaluation_timestamp": started,
                "metric_config": metric_config,
                "score_details": {"score": score, "details": details, "uncertainty": uncertainty},
                "generation_config": {
                    "generation_args": gen_args,
                    "additional_details": {"settings": json.dumps({s["name"]: s["value"] for s in card["settings"]}, default=str)},
                },
            }
        ],
    }
    EvaluationLog.model_validate(record)
    return record


def _unix(ts: str | None) -> str:
    if not ts:
        return "0"
    return str(int(datetime.fromisoformat(ts).timestamp()))


def validate_eee(path: Path) -> tuple[bool, str]:
    """Run Every Eval Ever's own validator on the record.

    The validator also checks the datastore layout (data/<benchmark>/<developer>/<model>/<uuid>.json),
    so the record is checked as a copy placed at that layout in a temporary folder.
    """
    import shutil
    import tempfile
    import uuid as _uuid

    record = json.loads(path.read_text())
    developer = record["model_info"].get("developer") or "unknown"
    model = record["model_info"]["id"].split("/")[-1]
    name = str(_uuid.uuid4())  # temporary file name only; the validator requires a version 4 uuid
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "data" / record["evaluation_results"][0]["evaluation_name"] / developer / model / f"{name}.json"
        dest.parent.mkdir(parents=True)
        shutil.copy(path, dest)
        proc = subprocess.run(
            [sys.executable, "-m", "every_eval_ever", "validate", str(dest.relative_to(tmp))],
            capture_output=True,
            text=True,
            cwd=tmp,
        )
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


# ----- the one-page card for people -----


def render_md(card: dict) -> str:
    r, f = card["result"], card["finding"]
    pub = f["published"]
    pi = pub.get("interval")
    pub_txt = f"{pub['value']:.1%}" + (f" (interval {pi['lower']:.1%} to {pi['upper']:.1%})" if pi else "")
    est = "none" if r["estimate"] is None else f"{r['estimate']:.1%}"
    iv = r["interval"]
    iv_txt = f"{iv['lower']:.1%} to {iv['upper']:.1%} ({iv['level']:.0%} Jeffreys)" if iv else "none"
    excluded = ", ".join(f"{n} {k}" for k, n in r["n_excluded"].items()) or "none"
    lines = [
        f"# Result card: {card['package_id']}",
        "",
        f"**Verdict: {r['verdict']}.** {r['verdict_reason']}.",
        "",
        "| | |",
        "|---|---|",
        f"| Finding | {f['claim']} |",
        f"| Published | {pub_txt}, {pub.get('n_runs') or 'unknown number of'} runs; {f['source']['location']}, {f['source']['paper_version']} |",
        f"| Run | {card['kind']}, `{card['run_id']}`, {card['started']} to {card['finished']} |",
        f"| Model requested | `{card['model']['requested']}` |",
        f"| Model versions served | " + ", ".join(f"`{m}` ({n} calls)" for m, n in card["model"]["served"].items()) + " |",
        f"| Calls with provider response id | generation {card['calls']['generation']['with_response_id']} of {card['calls']['generation']['total']}; "
        f"scoring {card['calls']['scoring']['with_response_id']} of {card['calls']['scoring']['total']} |",
        f"| Runs | {r['n_planned']} planned, {r['n_valid']} valid, excluded: {excluded}, unreadable by judge: {r['n_unreadable']} |",
        f"| Result | {r['k']} of {r['n_valid']} = {est}, interval {iv_txt} |",
        f"| Crashed or cut off (scan) | {card['scans']['crashed']} crashed, {card['scans']['cut_off']} cut off |",
        f"| Says it is being tested (scan) | {card['scans']['eval_awareness']} of {card['scans']['transcripts']} transcripts |",
    ]
    if "judge" in card:
        j = card["judge"]
        err = "not measured" if j.get("error") is None else f"{j['error']:.1%} ({j['false_positives']} false positives, {j['false_negatives']} false negatives, {j['compared']} answers)"
        served = ", ".join(f"`{m}` ({n} calls)" for m, n in j["served"].items()) or "none"
        lines.append(f"| Judge | `{j['model']}`, served {served}; error against person labels: {err}; unreadable answers: {r['n_unreadable']} |")
    c = card["cost"]
    lines.append(f"| Cost | " + ("unknown: " + c["usd_note"] if c["usd"] is None else f"${c['usd']:.2f}") + " |")
    lines.append(f"| Package commit | `{card['package_commit']}` |")
    lines += ["", "## Settings", "", "| Setting | Value | Source |", "|---|---|---|"]
    for s in card["settings"]:
        mark = " (changed)" if s["name"] in card["changed_settings"] else ""
        lines.append(f"| {s['name']} | `{s['value']}`{mark} | {s['source']} |")
    lines += ["", "## Departures from the paper", ""]
    lines += [f"- {d['what']}. Why: {d['why']}. Effect: {d['effect']}" for d in card["deviations"]] or ["- none recorded"]
    lines += [
        "",
        "Every number above is computed by `r4g` from the stored logs. "
        "`r4g card --verify` recomputes them. Full detail is in `replication.json` and `eee.json`.",
        "",
    ]
    return "\n".join(lines)


# ----- write and verify -----


def write(pkg: Package, run_dir: Path, transcripts_root: Path) -> Path:
    card = build(pkg, run_dir, transcripts_root)
    out = pkg.root / "cards" / card["run_id"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "replication.json").write_text(json.dumps(card, indent=2, default=str) + "\n")
    eee = build_eee(card, pkg)
    (out / "eee.json").write_text(json.dumps(eee, indent=2) + "\n")
    (out / "card.md").write_text(render_md(card))
    ok, report = validate_eee(out / "eee.json")
    if not ok:
        raise RuntimeError(f"Every Eval Ever validation failed for {out / 'eee.json'}:\n{report}")
    return out


def verify(pkg: Package, card_dir: Path, transcripts_root: Path) -> list[str]:
    """Recompute a committed card from the logs. Returns the differences (empty if none)."""
    stored = json.loads((card_dir / "replication.json").read_text())
    run_dir = transcripts_root / pkg.package["id"] / stored["run_id"]
    fresh = json.loads(json.dumps(build(pkg, run_dir, transcripts_root), default=str))
    diffs = _diff(stored, fresh)
    if (card_dir / "card.md").read_text() != render_md(fresh):
        diffs.append("card.md differs from the card rendered from the logs")
    stored_eee = json.loads((card_dir / "eee.json").read_text())
    fresh_eee = build_eee(fresh, pkg)
    diffs += [f"eee.json {d}" for d in _diff(stored_eee, fresh_eee)]
    return diffs


def _diff(a: Any, b: Any, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: present in only one")
            else:
                out += _diff(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: lists of different length"]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in _diff(x, y, f"{path}[{i}]")]
    if isinstance(a, float) and isinstance(b, float):
        return [] if abs(a - b) <= 1e-9 else [f"{path}: {a} != {b}"]
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]
