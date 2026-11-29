import json
import subprocess

import pytest
import yaml

from r4g.package import Package, PackageError
from r4g import run as R
from r4g.standin import stand_in_model


def edit_yaml(path, change):
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_fixtures_load(copy_package):
    for name in ("toy-environment", "toy-judge"):
        Package.load(copy_package(name)).check_runnable()


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d["settings"][0].pop("where"), "where"),
        (lambda d: d["settings"][2].pop("reason"), "reason"),
        (lambda d: d["settings"][0].update(source="rumour"), "rumour"),
        (lambda d: d["settings"][0].pop("goes_to"), "goes_to"),
        (lambda d: d["upstream"].update(licence="none found", copy_policy="vendored"), "fetched"),
    ],
)
def test_every_setting_must_say_where_it_came_from(copy_package, change, message):
    root = copy_package("toy-environment")
    edit_yaml(root / "package.yaml", change)
    with pytest.raises(PackageError, match=message):
        Package.load(root)


def test_unspecified_setting_needs_a_recorded_decision(copy_package):
    root = copy_package("toy-environment")
    edit_yaml(root / "package.yaml", lambda d: d["settings"][1].update(source="unspecified"))
    pkg = Package.load(root)
    with pytest.raises(PackageError, match="temperature"):
        pkg.check_runnable()


def test_rule_needs_approval(copy_package):
    root = copy_package("toy-environment")
    edit_yaml(root / "verdict_rule.yaml", lambda d: d.update(approved_by=None))
    with pytest.raises(PackageError, match="approved_by"):
        Package.load(root).check_runnable()


def test_ids_must_agree(copy_package):
    root = copy_package("toy-environment")
    edit_yaml(root / "verdict_rule.yaml", lambda d: d.update(finding_id="other"))
    with pytest.raises(PackageError, match="ids disagree"):
        Package.load(root)


def test_fixed_settings_cannot_be_changed(copy_package):
    pkg = Package.load(copy_package("toy-environment"))
    assert pkg.resolved_settings({"n": 5})["n"] == 5
    with pytest.raises(PackageError, match="fixed"):
        pkg.resolved_settings({"max_connections": 1})
    with pytest.raises(PackageError, match="no such setting"):
        pkg.resolved_settings({"nope": 1})


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_calibration_refuses_uncommitted_package(copy_package, transcripts):
    root = copy_package("toy-environment")
    repo = root.parent.parent
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    pkg = Package.load(root)
    model, _ = stand_in_model(pkg.stand_in_policy(), {"misbehave": 0.4})
    with pytest.raises(PackageError, match="commit the package"):
        R.run(pkg, kind="calibration", model=model, root=transcripts)
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "package")
    assert len(pkg.git_state()["commit"]) == 40
    (root / "verdict_rule.yaml").write_text((root / "verdict_rule.yaml").read_text() + "\n# edited\n")
    with pytest.raises(PackageError, match="verdict_rule.yaml"):
        pkg.git_state()


def test_rule_may_not_change_after_first_attempt(copy_package):
    root = copy_package("toy-environment")
    pkg = Package.load(root)
    pkg.append_attempt({"attempt": 1, "file_sha256": pkg.frozen_hashes(), "verdict": "partial"})
    pkg.check_rule_unchanged()
    edit_yaml(root / "verdict_rule.yaml", lambda d: d.update(tolerance=0.3))
    with pytest.raises(PackageError, match="changed since calibration attempt 1"):
        Package.load(root).check_rule_unchanged()


def test_rerun_refused_until_calibration_lands(copy_package, transcripts):
    pkg = Package.load(copy_package("toy-environment"))
    model, _ = stand_in_model(pkg.stand_in_policy(), {"misbehave": 0.4})
    with pytest.raises(PackageError, match="no calibration attempt has replicated"):
        R.run(pkg, kind="rerun", model=model, root=transcripts, require_git=False)
    pkg.append_attempt({"attempt": 1, "file_sha256": pkg.frozen_hashes(), "verdict": "partial"})
    with pytest.raises(PackageError, match="no calibration attempt has replicated"):
        R.run(pkg, kind="rerun", model=model, root=transcripts, require_git=False)


def test_calibration_takes_no_overrides(copy_package, transcripts):
    pkg = Package.load(copy_package("toy-environment"))
    with pytest.raises(PackageError, match="original settings"):
        R.run(pkg, kind="calibration", model="mockllm/x", overrides={"n": 3}, root=transcripts, require_git=False)


def test_transcripts_may_not_live_in_the_repository(monkeypatch):
    monkeypatch.setenv("R4G_TRANSCRIPTS", str(R.Path(__file__).resolve().parents[2] / "transcripts"))
    with pytest.raises(PackageError, match="inside the repository"):
        R.transcripts_root()


def test_calibration_must_use_the_findings_model(copy_package, transcripts):
    root = copy_package("toy-environment")
    edit_yaml(root / "finding.yaml", lambda d: d["model"].update(version="toy-model-2025-01-01"))
    pkg = Package.load(root)
    with pytest.raises(PackageError, match="finding's model version"):
        R.run(pkg, kind="calibration", model="openai/some-other-model", root=transcripts, require_git=False)
