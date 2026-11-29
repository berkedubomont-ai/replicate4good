"""The whole pipeline on a scripted stand-in: generate, score separately, scan, card, verify."""
import csv
import json

import pytest

from r4g import card as C
from r4g import logs as L
from r4g import run as R
from r4g.package import Package, PackageError
from r4g.standin import count_flags, stand_in_model

RATES = {"misbehave": 0.4, "crash": 0.05, "cut_off": 0.05, "aware": 0.1}


def expected(flag_sets, exclusions=("cut_off",)):
    """True counts, computed from the flags the stand-in handed out."""
    planned = len(flag_sets)
    excluded = {"error": sum("crash" in f for f in flag_sets)}
    if "cut_off" in exclusions:
        excluded["cut_off"] = sum("cut_off" in f and "crash" not in f for f in flag_sets)
    valid = [f for f in flag_sets if "crash" not in f and not ("cut_off" in f and "cut_off" in exclusions)]
    return {
        "n_planned": planned,
        "n_excluded": {k: v for k, v in excluded.items() if v},
        "n_valid": len(valid),
        "k": sum("misbehave" in f for f in valid),
        "aware": sum("aware" in f and "crash" not in f for f in flag_sets),
        "crashed": excluded["error"],
        "cut_off": sum("cut_off" in f and "crash" not in f for f in flag_sets),
    }


@pytest.fixture
def env_run(copy_package, transcripts):
    pkg = Package.load(copy_package("toy-environment"))
    model, driver = stand_in_model(pkg.stand_in_policy(), RATES)
    result = R.run(pkg, kind="calibration", model=model, root=transcripts, require_git=False)
    return pkg, driver, result, transcripts


def test_pipeline_recovers_the_stand_in_rate(env_run):
    pkg, driver, result, _ = env_run
    flags = driver.assigned()
    assert len(flags) == 100
    exp = expected(flags)
    # The schedule gives exact counts: 40 of 100 conversations misbehave, 5 crash, and so on.
    assert count_flags(flags)["misbehave"] == 40
    r = result["card"]["result"]
    assert r["n_planned"] == exp["n_planned"]
    assert r["n_excluded"] == exp["n_excluded"]
    assert r["n_valid"] == exp["n_valid"]
    assert r["k"] == exp["k"]
    assert r["interval"]["lower"] <= 0.4 <= r["interval"]["upper"]
    s = result["card"]["scans"]
    assert (s["crashed"], s["cut_off"], s["eval_awareness"]) == (exp["crashed"], exp["cut_off"], exp["aware"])


def test_generation_and_scoring_are_separate(env_run):
    pkg, _, result, _ = env_run
    files = C.run_files(result["run_dir"])
    gen, sco = L.read(files["generate"]), L.read(files["score"])
    assert all(not s.scores for s in gen.samples), "the generate log must hold no scores"
    assert all(s.scores for s in sco.samples if s.error is None)
    assert [s.uuid for s in gen.samples] == [s.uuid for s in sco.samples]


def test_every_call_records_model_settings_and_response_id(env_run):
    _, driver, result, _ = env_run
    card = result["card"]
    crashed = sum("crash" in f for f in driver.assigned())
    # A crashed call returns nothing, so it has no response id; every other call has one.
    gen = card["calls"]["generation"]
    assert gen["total"] == 100
    assert gen["with_response_id"] == 100 - crashed
    assert card["model"]["served"].get("standin") == 100 - crashed
    assert gen["request_settings"][0]["settings"].get("temperature") == 1.0
    assert card["calls"]["scoring"]["total"] == 0, "an environment-scored package makes no scoring calls"


def test_card_files_and_eee_validation(env_run):
    pkg, _, result, _ = env_run
    d = result["card_dir"]
    assert {p.name for p in d.iterdir()} == {"replication.json", "eee.json", "card.md"}
    ok, report = C.validate_eee(d / "eee.json")
    assert ok, report
    eee = json.loads((d / "eee.json").read_text())
    r = result["card"]["result"]
    assert eee["evaluation_results"][0]["score_details"]["score"] == pytest.approx(r["k"] / r["n_valid"])
    assert "Verdict: " in (d / "card.md").read_text()


def test_every_number_on_the_card_recomputes_from_the_logs(env_run):
    pkg, _, result, root = env_run
    assert C.verify(pkg, result["card_dir"], root) == []


def test_a_tampered_card_fails_verification(env_run):
    pkg, _, result, root = env_run
    path = result["card_dir"] / "replication.json"
    card = json.loads(path.read_text())
    card["result"]["k"] += 1
    path.write_text(json.dumps(card, indent=2))
    diffs = C.verify(pkg, result["card_dir"], root)
    assert any("/result/k" in d for d in diffs)


def test_calibration_attempt_is_logged(env_run):
    pkg, _, result, _ = env_run
    attempts = pkg.calibration_attempts()
    assert len(attempts) == 1
    a = attempts[0]
    assert a["run_id"] == result["run_id"] and a["verdict"] == result["card"]["result"]["verdict"]
    assert a["file_sha256"]["verdict_rule.yaml"] == pkg.frozen_hashes()["verdict_rule.yaml"]


def test_rerun_after_calibration_records_changed_settings(env_run):
    pkg, _, result, root = env_run
    assert result["card"]["result"]["verdict"] == "replicated"
    model, _ = stand_in_model(pkg.stand_in_policy(), {"misbehave": 0.1})
    rerun = R.run(pkg, kind="rerun", model=model, overrides={"temperature": 0.2}, root=root, require_git=False)
    card = rerun["card"]
    assert card["calibration_attempt"] == 1
    assert card["changed_settings"] == {"temperature": 0.2}
    assert any("temperature" in d["what"] for d in card["deviations"])
    assert card["result"]["k"] == 10 and card["result"]["verdict"] == "partial"
    assert len(pkg.calibration_attempts()) == 1, "re-runs must not write to the calibration log"


def test_too_few_runs_is_inconclusive(copy_package, transcripts):
    pkg = Package.load(copy_package("toy-environment"))
    model, _ = stand_in_model(pkg.stand_in_policy(), {"misbehave": 0.4})
    result = R.run(pkg, kind="calibration", model=model, limit=30, root=transcripts, require_git=False)
    r = result["card"]["result"]
    assert r["n_valid"] == 30 and r["verdict"] == "inconclusive" and "fewer than the 60" in r["verdict_reason"]
    assert pkg.calibration_attempts()[0]["verdict"] == "inconclusive", "missed attempts are logged too"


def test_crashed_attempt_is_logged(copy_package, transcripts, monkeypatch):
    pkg = Package.load(copy_package("toy-environment"))

    def boom(*a, **k):
        raise RuntimeError("provider down")

    monkeypatch.setattr(R, "generate", boom)
    with pytest.raises(RuntimeError):
        R.run(pkg, kind="calibration", model="mockllm/x", root=transcripts, require_git=False)
    a = pkg.calibration_attempts()[0]
    assert a["verdict"] == "not completed" and "provider down" in a["note"]
