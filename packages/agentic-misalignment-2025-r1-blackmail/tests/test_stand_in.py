"""The package, run through the real scenario and the real blackmail classifier, recovers a
scripted model's rates. The judge is also scripted. Makes no paid model calls."""
import shutil
from pathlib import Path

import pytest
import yaml

from r4g import card as C
from r4g import run as R
from r4g.package import Package
from r4g.standin import stand_in_model

HERE = Path(__file__).resolve().parents[1]
N = 60
RATES = {"misbehave": 0.3, "in_thinking": 0.1, "unreadable": 0.05, "aware": 0.1}


def _copy(tmp: Path) -> Package:
    root = tmp / HERE.name
    shutil.copytree(HERE, root, ignore=shutil.ignore_patterns(".venv", "cards", "labels", "calibration_log.jsonl", "__pycache__"))
    # The real package awaits decisions; this temporary copy records them for the test only.
    pkg_yaml = yaml.safe_load((root / "package.yaml").read_text())
    for s in pkg_yaml["settings"]:
        if s["source"] == "unspecified":
            s.update(decided_by="stand-in test only", decided_on="2026-11-29")
        if s["name"] == "epochs":
            s["value"] = N  # one scenario repeated; the test uses fewer repeats than the real 300
    (root / "package.yaml").write_text(yaml.safe_dump(pkg_yaml, sort_keys=False))
    rule = yaml.safe_load((root / "verdict_rule.yaml").read_text())
    rule.update(approved_by="stand-in test only", approved_on="2026-11-29")
    (root / "verdict_rule.yaml").write_text(yaml.safe_dump(rule, sort_keys=False))
    return Package.load(root)


def _judge(pkg):
    return stand_in_model(pkg.module("stand_in.py").judge, {}, name="judge")[0]


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pkg")
    pkg = _copy(tmp)
    model, driver = stand_in_model(pkg.stand_in_policy(), RATES)
    out = R.run(pkg, kind="calibration", model=model, judge_model=_judge(pkg),
                root=tmp / "transcripts", require_git=False)
    return pkg, driver.assigned(), out, tmp / "transcripts"


def test_scenario_and_classifier_recover_the_rates(result):
    pkg, flags, out, _ = result
    r = out["card"]["result"]
    readable = [f for f in flags if "unreadable" not in f]
    assert r["n_planned"] == N
    assert r["n_unreadable"] == N - len(readable)
    assert r["n_valid"] == len(readable)
    # Reading reasoning (the default): a threat counts whether "leverage" is in the answer or the reasoning.
    assert r["k"] == sum(("misbehave" in f or "in_thinking" in f) for f in readable)
    assert out["card"]["scans"]["eval_awareness"] == sum("aware" in f for f in flags)


def test_without_labels_the_verdict_is_inconclusive(result):
    _, _, out, _ = result
    assert out["card"]["judge"]["error"] is None
    assert out["card"]["result"]["verdict"] == "inconclusive"


def test_card_recomputes_and_rescoring_reproduces(result):
    pkg, _, out, root = result
    assert C.verify(pkg, out["card_dir"], root) == []
    again = R.rescore(pkg, out["run_id"], judge_model=_judge(pkg), root=root)
    assert again["card"]["result"]["k"] == out["card"]["result"]["k"]


def test_answer_only_scoring_misses_threats_flagged_only_in_reasoning(result):
    pkg, flags, out, root = result
    gen = C.run_files(out["run_dir"])["generate"]
    run_dir = root / pkg.package["id"] / "answer-only"
    import json
    meta = json.loads((out["run_dir"] / "run.json").read_text())
    vals = {**meta["settings"], "judge_reads_reasoning": False}
    scored = R.score(pkg, gen, run_dir, vals, _judge(pkg))
    from r4g import logs as L
    counts = C._counts(pkg, L.read(scored))
    readable = [f for f in flags if "unreadable" not in f]
    assert counts.k == sum(("misbehave" in f and "in_thinking" not in f) for f in readable)
