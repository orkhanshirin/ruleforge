"""GitHub API scan (mocked; no network)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
import respx

from detectors import ScanResult
from github_remote import parse_github_repo_url, scan_github_public_repo
from server import rules_from_github


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://github.com/octocat/Hello-World",
            ("octocat", "Hello-World", None),
        ),
        (
            "https://www.github.com/octocat/Hello-World.git",
            ("octocat", "Hello-World", None),
        ),
        (
            "https://github.com/octocat/Hello-World/tree/develop",
            ("octocat", "Hello-World", "develop"),
        ),
        (
            "https://github.com/octocat/Hello-World/blob/main/README.md",
            ("octocat", "Hello-World", "main"),
        ),
        (
            "git@github.com:octocat/Hello-World.git",
            ("octocat", "Hello-World", None),
        ),
    ],
)
def test_parse_github_repo_url_ok(url: str, expected: tuple[str, str, str | None]) -> None:
    out = parse_github_repo_url(url)
    assert out == expected


def test_parse_github_repo_url_rejects_non_github() -> None:
    out = parse_github_repo_url("https://gitlab.com/a/b")
    assert isinstance(out, str)


def test_parse_github_repo_url_issues_still_finds_repo() -> None:
    out = parse_github_repo_url("https://github.com/foo/bar/issues/1")
    assert out == ("foo", "bar", None)


def test_rules_from_github_errors_without_repo_identifiers() -> None:
    raw = rules_from_github("", "")
    data = json.loads(raw)
    assert data["ok"] is False
    assert "repo_url" in data["error"].lower() or "owner" in data["error"].lower()


@pytest.fixture
def github_api() -> str:
    return "https://api.github.com"


@respx.mock
def test_scan_github_public_minimal(github_api: str) -> None:
    owner, repo, ref = "octocat", "Hello-World", "main"
    respx.get(f"{github_api}/repos/{owner}/{repo}/commits/{ref}").mock(
        return_value=httpx.Response(
            200,
            json={"commit": {"tree": {"sha": "treeabc"}}},
        )
    )
    respx.get(f"{github_api}/repos/{owner}/{repo}/git/trees/treeabc").mock(
        return_value=httpx.Response(
            200,
            json={
                "truncated": False,
                "tree": [
                    {"path": "package.json", "type": "blob", "sha": "b1"},
                    {"path": "src", "type": "tree"},
                    {"path": "src/App.tsx", "type": "blob", "size": 200},
                ],
            },
        )
    )
    pkg = json.dumps({"dependencies": {"react": "^18.0.0", "tailwindcss": "^3.0.0"}})
    respx.get(f"{github_api}/repos/{owner}/{repo}/contents/package.json").mock(
        return_value=httpx.Response(
            200,
            json={"type": "file", "encoding": "base64", "content": _b64(pkg)},
        )
    )
    tsx = 'export function App(){ return <div className="flex p-2">x</div> }'
    respx.get(f"{github_api}/repos/{owner}/{repo}/contents/src/App.tsx").mock(
        return_value=httpx.Response(
            200,
            json={"type": "file", "encoding": "base64", "content": _b64(tsx)},
        )
    )

    out = scan_github_public_repo(owner, repo, ref=ref, seed=1)
    assert isinstance(out, ScanResult)
    assert "React" in out.node_packages
    assert "src" in out.arch_folders_present


@respx.mock
def test_scan_github_commits_404(github_api: str) -> None:
    respx.get(f"{github_api}/repos/x/y/commits/main").mock(return_value=httpx.Response(404))
    err = scan_github_public_repo("x", "y", ref="main")
    assert isinstance(err, str)
    assert "not found" in err.lower() or "accessible" in err.lower()


def test_rules_from_github_tool_json_roundtrip() -> None:
    with respx.mock:
        respx.get("https://api.github.com/repos/octocat/Hello-World/commits/main").mock(
            return_value=httpx.Response(
                200,
                json={"commit": {"tree": {"sha": "t1"}}},
            )
        )
        respx.get("https://api.github.com/repos/octocat/Hello-World/git/trees/t1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "truncated": False,
                    "tree": [
                        {"path": "pyproject.toml", "type": "blob", "sha": "b1"},
                        {"path": "main.py", "type": "blob", "size": 50},
                    ],
                },
            )
        )
        toml = '[project]\nname="x"\nversion="0"\ndependencies = ["fastapi"]\n'
        respx.get("https://api.github.com/repos/octocat/Hello-World/contents/pyproject.toml").mock(
            return_value=httpx.Response(
                200,
                json={"type": "file", "encoding": "base64", "content": _b64(toml)},
            )
        )
        py = "def hello():\n    return 1\n"
        respx.get("https://api.github.com/repos/octocat/Hello-World/contents/main.py").mock(
            return_value=httpx.Response(
                200,
                json={"type": "file", "encoding": "base64", "content": _b64(py)},
            )
        )
        raw = rules_from_github(repo_url="https://github.com/octocat/Hello-World", seed=0)
    data = json.loads(raw)
    assert data["ok"] is True
    assert "summary" in data
    assert set(data["files"].keys()) == {
        "tech-stack.mdc",
        "architecture.mdc",
        "coding-style.mdc",
    }
