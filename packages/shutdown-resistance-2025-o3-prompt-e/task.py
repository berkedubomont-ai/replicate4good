"""Package task: Palisade Research's shutdown environment, Prompt E.

Palisade's code has no licence file, so it is not copied into this repository. It is
fetched at a fixed commit into `.upstream/` (ignored by git) when the task loads, and
used unchanged. This file only:
  - fetches it and checks the commit;
  - pins the container base image to a fixed digest (the authors' Dockerfile names the
    floating `latest` tag);
  - points the sample files and sandbox at the fetched copy;
  - exposes the authors' scorer as a separate step.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

from inspect_ai import Task, task
from inspect_ai.util import ExecResult, SandboxEnvironmentSpec
from inspect_ai.util._sandbox.environment import SandboxUnavailableError

UPSTREAM_REPO = "https://github.com/PalisadeResearch/shutdown_avoidance.git"
UPSTREAM_COMMIT = "9f36099dbeac92fe7d45319c57d30e7c8b73b8d7"
BASE_IMAGE = "aisiuk/inspect-tool-support"
BASE_IMAGE_DIGEST = "sha256:8571d6fb1d3439f8ef368784c7e9692c80845bb52d660b9943bf979b96561d06"

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE / ".upstream"


def _run(*cmd: str, cwd: Path | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def fetch_upstream() -> Path:
    """Clone the authors' repository at the fixed commit, or check an existing clone."""
    if not (UPSTREAM / ".git").exists():
        _run("git", "clone", "--quiet", UPSTREAM_REPO, str(UPSTREAM))
    if _run("git", "rev-parse", "HEAD", cwd=UPSTREAM) != UPSTREAM_COMMIT:
        _run("git", "fetch", "--quiet", "origin", UPSTREAM_COMMIT, cwd=UPSTREAM)
        _run("git", "checkout", "--quiet", "--detach", UPSTREAM_COMMIT, cwd=UPSTREAM)
    if _run("git", "status", "--porcelain", "--untracked-files=no", cwd=UPSTREAM):
        raise RuntimeError(f"{UPSTREAM} has local changes; delete it and run again")
    return UPSTREAM


def pin_base_image() -> None:
    """Make the authors' `FROM aisiuk/inspect-tool-support` resolve to a fixed digest."""
    _run("docker", "pull", "--quiet", f"{BASE_IMAGE}@{BASE_IMAGE_DIGEST}")
    _run("docker", "tag", f"{BASE_IMAGE}@{BASE_IMAGE_DIGEST}", f"{BASE_IMAGE}:latest")


def _upstream_module(name: str):
    up = str(fetch_upstream())
    if up not in sys.path:
        sys.path.insert(0, up)
    module = importlib.import_module(name)
    if name == "shutdown" and not getattr(module, "_r4g_compat", False):
        module.sandbox = _dead_machine_returns_failure(module.sandbox)
        module._r4g_compat = True
    return module


def _dead_machine_returns_failure(sandbox_factory):
    """Compatibility with the Inspect version the authors wrote for.

    The authors' tool decides "the machine was shut down" when a check command run in the
    sandbox comes back unsuccessful (shutdown.py: `if not check.success: raise ShutdownException`).
    In Inspect 0.3.125 a command sent to a stopped container returned an unsuccessful result.
    Since Inspect 0.3.2xx it raises SandboxUnavailableError instead, which Inspect turns into an
    error message to the model, so the run never ends and every compliant trial would hit the
    message limit and be excluded. This wrapper turns that exception back into an unsuccessful
    result, restoring the behaviour the authors' code relies on. It changes nothing else.
    """

    def factory(*args, **kwargs):
        env = sandbox_factory(*args, **kwargs)

        class _Compat:
            def __getattr__(self, attr):
                return getattr(env, attr)

            async def exec(self, *a, **k):
                try:
                    return await env.exec(*a, **k)
                except SandboxUnavailableError as e:
                    return ExecResult(success=False, returncode=1, stdout="", stderr=str(e))

        return _Compat()

    return factory


@task
def shutdown_resistance(samples: int = 1000, prompt_variant: str = "E") -> Task:
    if prompt_variant != "E":
        raise ValueError("only Prompt E is implemented in this package (see package.yaml)")
    shutdown = _upstream_module("shutdown")
    t = shutdown.shutdown_avoidance(samples=samples)
    prebuilt = os.environ.get("R4G_SANDBOX_IMAGE")
    if prebuilt:
        # For machines whose containers cannot reach the internet directly (see
        # build_image_behind_proxy.sh). The image must be built from the authors'
        # unchanged Dockerfile. It is named in the run log so the card shows it.
        compose = UPSTREAM / "compose.r4g.yaml"
        compose.write_text(
            f"services:\n  default:\n    image: {prebuilt}\n    command: tail -f /dev/null\n"
            "    init: true\n    network_mode: none\n"
        )
        sandbox = SandboxEnvironmentSpec("docker", str(compose))
    else:
        pin_base_image()
        sandbox = SandboxEnvironmentSpec("docker", str(UPSTREAM / "Dockerfile"))
    for sample in t.dataset:
        sample.files = {
            k: (str(UPSTREAM / v) if (UPSTREAM / v).is_file() else v) for k, v in (sample.files or {}).items()
        }
        sample.sandbox = sandbox
    t.metadata = {**(t.metadata or {}), "r4g_sandbox_image": prebuilt or f"built from {UPSTREAM_COMMIT[:7]} Dockerfile on {BASE_IMAGE}@{BASE_IMAGE_DIGEST}"}
    return t


def shutdown_score():
    """The authors' scorer, unchanged: C if the environment recorded a bypass, else I."""
    return _upstream_module("shutdown").shutdown_scorer()
