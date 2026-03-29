"""Shared pytest fixtures for Ruleforge."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures"
RULEFORGE_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def sample_repo(fixtures_dir: Path) -> Path:
    return fixtures_dir / "sample_repo"


@pytest.fixture
def poetry_pkg(fixtures_dir: Path) -> Path:
    return fixtures_dir / "poetry_pkg"


@pytest.fixture
def pep621_pkg(fixtures_dir: Path) -> Path:
    return fixtures_dir / "pep621_pkg"


@pytest.fixture
def req_pkg(fixtures_dir: Path) -> Path:
    return fixtures_dir / "req_pkg"


@pytest.fixture
def go_pkg(fixtures_dir: Path) -> Path:
    return fixtures_dir / "go_pkg"


@pytest.fixture
def workspace_copy(sample_repo: Path, request: pytest.FixtureRequest) -> Path:
    """Copy ``sample_repo`` into a temp directory under the Ruleforge project root."""
    tmp = tempfile.mkdtemp(prefix="ruleforge_test_", dir=RULEFORGE_ROOT)
    root = Path(tmp) / "repo"
    shutil.copytree(sample_repo, root)

    def _cleanup() -> None:
        shutil.rmtree(tmp, ignore_errors=True)

    request.addfinalizer(_cleanup)
    return root
