import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def copy_package(tmp_path):
    """Copy a fixture package into a temporary folder so tests can write logs and cards."""

    def _copy(name: str) -> Path:
        dest = tmp_path / "packages" / name
        shutil.copytree(FIXTURES / name, dest)
        return dest

    return _copy


@pytest.fixture
def transcripts(tmp_path):
    root = tmp_path / "transcripts"
    root.mkdir()
    return root
