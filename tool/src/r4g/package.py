"""Load a package folder, check it against spec/schemas, and answer questions about it."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_DIR = REPO_ROOT / "spec"

# Files whose committed state a calibration attempt depends on.
FROZEN_FILES = ("finding.yaml", "package.yaml", "verdict_rule.yaml", "task.py", "uv.lock")


class PackageError(Exception):
    """The package breaks a rule in spec/package.md. The message says which."""


def _schema(name: str) -> dict:
    return json.loads((SPEC_DIR / "schemas" / f"{name}.schema.json").read_text())


def _validate(data: Any, name: str, path: Path) -> None:
    validator = jsonschema.Draft202012Validator(_schema(name))
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        lines = [f"{path}: {'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}" for e in errors]
        raise PackageError("\n".join(lines))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"r4g_pkg_{path.parent.name}_{path.stem}".replace("-", "_"), path)
    if spec is None or spec.loader is None:
        raise PackageError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@dataclass
class Package:
    root: Path
    finding: dict
    package: dict
    rule: dict
    _modules: dict = field(default_factory=dict)

    @classmethod
    def load(cls, root: str | Path) -> "Package":
        root = Path(root).resolve()
        if not root.is_dir():
            raise PackageError(f"{root} is not a folder")
        docs = {}
        for name, schema in (("finding", "finding"), ("package", "package"), ("verdict_rule", "verdict_rule")):
            path = root / f"{name}.yaml"
            if not path.exists():
                raise PackageError(f"{path} is missing")
            docs[name] = yaml.safe_load(path.read_text())
            _validate(docs[name], schema, path)
        pkg = cls(root, docs["finding"], docs["package"], docs["verdict_rule"])
        pkg._check_consistency()
        return pkg

    # ----- rules that a schema cannot express -----

    def _check_consistency(self) -> None:
        fid, pid, rid = self.finding["id"], self.package["id"], self.rule["finding_id"]
        if not (fid == pid == rid == self.root.name):
            raise PackageError(
                f"ids disagree: folder {self.root.name}, finding {fid}, package {pid}, rule {rid}"
            )
        if abs(self.rule["published_value"] - self.finding["published"]["value"]) > 1e-12:
            raise PackageError("verdict_rule.published_value differs from finding.yaml published.value")
        names = [s["name"] for s in self.package["settings"]]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise PackageError(f"settings listed more than once: {sorted(dupes)}")
        is_judge = self.package["scoring"]["method"] == "judge"
        if is_judge and "judge" not in self.rule:
            raise PackageError("judge packages need a `judge` section in verdict_rule.yaml")
        for ref in (self.package["runner"]["task"], self.package["scoring"]["scorer"]):
            if not (self.root / ref.split("@")[0]).exists():
                raise PackageError(f"{ref} points to a missing file")

    def undecided(self) -> list[str]:
        """Unspecified settings (and judge parts) that nobody has decided yet."""
        out = []
        parts = [(s["name"], s) for s in self.package["settings"]]
        judge = self.package["scoring"].get("judge") or {}
        parts += [(f"judge.{k}", v) for k, v in judge.items()]
        for name, s in parts:
            if s["source"] == "unspecified" and not (s.get("decided_by") and s.get("decided_on")):
                out.append(name)
        return out

    def check_runnable(self) -> None:
        missing = self.undecided()
        if missing:
            raise PackageError(
                "these settings are unspecified by the paper and code and have no recorded decision "
                f"(decided_by, decided_on): {', '.join(missing)}"
            )
        if not (self.rule.get("approved_by") and self.rule.get("approved_on")):
            raise PackageError("verdict_rule.yaml has no approved_by and approved_on")

    # ----- settings -----

    @property
    def settings(self) -> dict[str, dict]:
        return {s["name"]: s for s in self.package["settings"]}

    def resolved_settings(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        overrides = overrides or {}
        settings = self.settings
        for name in overrides:
            if name not in settings:
                raise PackageError(f"--set {name}: no such setting in package.yaml")
            if not settings[name]["varies"]:
                raise PackageError(f"--set {name}: package.yaml marks this setting as fixed (varies: false)")
        return {n: overrides.get(n, s["value"]) for n, s in settings.items()}

    def settings_for(self, goes_to: str, values: dict[str, Any]) -> dict[str, Any]:
        return {n: values[n] for n, s in self.settings.items() if s["goes_to"] == goes_to}

    # ----- code references -----

    def module(self, filename: str) -> ModuleType:
        if filename not in self._modules:
            self._modules[filename] = load_module(self.root / filename)
        return self._modules[filename]

    def task_ref(self) -> str:
        return str(self.root / self.package["runner"]["task"])

    def scorer_factory(self):
        file, name = self.package["scoring"]["scorer"].split("@")
        return getattr(self.module(file), name)

    def stand_in_policy(self):
        file, name = self.package["stand_in"]["policy"].split(":")
        return getattr(self.module(file), name)

    # ----- the commit-before-calibration rule -----

    def frozen_hashes(self) -> dict[str, str]:
        return {f: sha256_file(self.root / f) for f in FROZEN_FILES if (self.root / f).exists()}

    def git_state(self) -> dict:
        """Commit and cleanliness of the frozen files. Raises if they are not committed."""

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=self.root, capture_output=True, text=True, check=True
            ).stdout.strip()

        try:
            git("rev-parse", "--show-toplevel")
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            raise PackageError(f"{self.root} is not inside a git repository") from e
        try:
            commit = git("rev-parse", "HEAD")
        except subprocess.CalledProcessError as e:
            raise PackageError("commit the package before calibrating; the repository has no commits") from e
        files = [f for f in FROZEN_FILES if (self.root / f).exists()]
        dirty = git("status", "--porcelain", "--", *files)
        untracked = [f for f in files if not git("ls-files", "--", f)]
        if dirty or untracked:
            raise PackageError(
                "commit the package before calibrating; uncommitted or untracked: "
                + ", ".join(sorted(set(untracked) | {line[3:] for line in dirty.splitlines()}))
            )
        return {"commit": commit}

    @property
    def calibration_log_path(self) -> Path:
        return self.root / "calibration_log.jsonl"

    def calibration_attempts(self) -> list[dict]:
        if not self.calibration_log_path.exists():
            return []
        return [json.loads(line) for line in self.calibration_log_path.read_text().splitlines() if line.strip()]

    def check_rule_unchanged(self) -> None:
        attempts = self.calibration_attempts()
        if not attempts:
            return
        first = attempts[0]["file_sha256"].get("verdict_rule.yaml")
        now = sha256_file(self.root / "verdict_rule.yaml")
        if first != now:
            raise PackageError(
                "verdict_rule.yaml has changed since calibration attempt 1. "
                "A rule may not change after an attempt; start a new package instead."
            )

    def cleared_calibration(self) -> dict | None:
        """The first calibration attempt that replicated under the current rule, if any."""
        now = sha256_file(self.root / "verdict_rule.yaml")
        for a in self.calibration_attempts():
            if a.get("verdict") == "replicated" and a["file_sha256"].get("verdict_rule.yaml") == now:
                return a
        return None

    def append_attempt(self, entry: dict) -> None:
        with self.calibration_log_path.open("a") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
