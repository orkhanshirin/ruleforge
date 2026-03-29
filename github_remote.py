"""Fetch public GitHub repository metadata + file contents without git clone."""

from __future__ import annotations

import base64
import fnmatch
import os
import random
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx

from detectors import (
    ROOT_MANIFEST_FILES,
    CODE_SUFFIXES,
    SKIP_DIR_NAMES,
    run_full_scan_from_file_map,
    ScanResult,
    _path_segments_skipped,
)

GITHUB_API = "https://api.github.com"
MAX_TREE_ENTRIES = 50_000
MAX_CONTENT_FETCHES = 30
MAX_FILE_BYTES = 512_000


def parse_github_repo_url(url: str) -> tuple[str, str, str | None] | str:
    """
    Parse common ``github.com`` (or ``www.github.com``) URLs into
    ``(owner, repo, ref_or_none)``.

    * ``ref_or_none`` is set from ``/tree/{ref}/…``, ``/blob/{ref}/…``, or
      ``/commits/{ref}``. If the URL is only ``/owner/repo``, returns
      ``(owner, repo, None)`` so the caller can apply a default ref (e.g. ``main``).
    * Supports optional ``.git`` suffix on the repo segment.
    * ``git@github.com:owner/repo.git`` is accepted.

    Returns an error string if the URL cannot be interpreted.
    """
    raw = (url or "").strip()
    if not raw:
        return "Empty repository URL."

    if raw.startswith("git@github.com:"):
        path_part = raw.split(":", 1)[1].strip()
        path_part = path_part.removesuffix(".git")
        parts = [p for p in path_part.split("/") if p]
        if len(parts) != 2:
            return "Expected git@github.com:owner/repo"
        return parts[0], parts[1], None

    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower().split("@")[-1]
    if host not in ("github.com", "www.github.com"):
        return "Only github.com repository URLs are supported."

    segs = [p for p in parsed.path.strip("/").split("/") if p]
    if len(segs) < 2:
        return "URL must include owner and repository (e.g. https://github.com/org/repo)."

    owner, repo = segs[0], segs[1]
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]

    if len(segs) == 2:
        return owner, repo, None

    kind = segs[2].lower()
    if kind == "tree" and len(segs) >= 4:
        return owner, repo, unquote(segs[3])
    if kind == "blob" and len(segs) >= 4:
        return owner, repo, unquote(segs[3])
    if kind == "commits" and len(segs) >= 4:
        return owner, repo, unquote(segs[3])

    # e.g. /issues, /pulls, /settings — still identify the repo
    return owner, repo, None


def _client() -> httpx.Client:
    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ruleforge-mcp",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=GITHUB_API, headers=headers, timeout=45.0)


def _github_error_message(status_code: int, body: str) -> str:
    if status_code == 403:
        if "rate limit" in body.lower():
            return "GitHub API rate limit exceeded. Try again later or set GITHUB_TOKEN on the server."
        return "GitHub API forbidden (private repo or token scope). Public repos only without token."
    if status_code == 404:
        return "Repository or ref not found, or not accessible (private repos require server GITHUB_TOKEN)."
    return f"GitHub API error HTTP {status_code}."


def _resolve_tree_sha(client: httpx.Client, owner: str, repo: str, ref: str) -> str | None:
    r = client.get(f"/repos/{owner}/{repo}/commits/{quote(ref, safe='')}")
    if r.status_code != 200:
        return None
    return str(r.json()["commit"]["tree"]["sha"])


def _fetch_tree(client: httpx.Client, owner: str, repo: str, tree_sha: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    r = client.get(
        f"/repos/{owner}/{repo}/git/trees/{tree_sha}",
        params={"recursive": "1"},
    )
    if r.status_code != 200:
        return None, _github_error_message(r.status_code, r.text)
    data = r.json()
    if data.get("truncated"):
        return None, "GitHub tree too large (truncated). Try a smaller repo or shallow path."
    entries = data.get("tree", [])
    if len(entries) > MAX_TREE_ENTRIES:
        return None, f"GitHub tree exceeds entry cap ({MAX_TREE_ENTRIES})."
    return entries, None


def _root_level_dirs_from_tree(entries: list[dict[str, Any]]) -> frozenset[str]:
    out: set[str] = set()
    for e in entries:
        if e.get("type") != "tree":
            continue
        p = e.get("path", "")
        if "/" not in p.replace("\\", "/"):
            out.add(p)
    return frozenset(out)


def _should_skip_blob_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    for p in parts[:-1]:
        if p in SKIP_DIR_NAMES:
            return True
        if p.startswith(".") and p not in (".", ".."):
            return True
    return False


def _fetch_file_text(client: httpx.Client, owner: str, repo: str, path: str, ref: str) -> str | None:
    enc = quote(path, safe="/")
    r = client.get(f"/repos/{owner}/{repo}/contents/{enc}", params={"ref": ref})
    if r.status_code != 200:
        return None
    data = r.json()
    if not isinstance(data, dict):
        return None
    if data.get("type") != "file":
        return None
    enc_type = data.get("encoding")
    raw = data.get("content")
    if enc_type != "base64" or not isinstance(raw, str):
        return None
    try:
        decoded = base64.b64decode(raw.replace("\n", "")).decode("utf-8", errors="replace")
    except (ValueError, OSError):
        return None
    return decoded[:MAX_FILE_BYTES]


def scan_github_public_repo(
    owner: str,
    repo: str,
    ref: str = "main",
    seed: int | None = None,
) -> ScanResult | str:
    """
    Build a ScanResult from a **public** GitHub repo (no clone).

    Private repos return an error unless the server sets ``GITHUB_TOKEN``.

    Returns an error string on failure.
    """
    owner, repo, ref = owner.strip(), repo.strip(), ref.strip() or "main"
    if not owner or not repo:
        return "owner and repo are required."

    with _client() as client:
        tree_sha = _resolve_tree_sha(client, owner, repo, ref)
        if not tree_sha:
            r = client.get(f"/repos/{owner}/{repo}/commits/{quote(ref, safe='')}")
            return _github_error_message(r.status_code, r.text)

        entries, err = _fetch_tree(client, owner, repo, tree_sha)
        if err or entries is None:
            return err or "Failed to load repository tree."

        paths = {e["path"] for e in entries if isinstance(e.get("path"), str)}
        root_dirs = _root_level_dirs_from_tree(entries)

        to_fetch: list[str] = []
        for name in ROOT_MANIFEST_FILES:
            if name in paths:
                to_fetch.append(name)

        for e in entries:
            if e.get("type") != "blob":
                continue
            path = e.get("path", "")
            if not isinstance(path, str) or _should_skip_blob_path(path):
                continue
            bn = Path(path).name
            if _fnmatch_root_lint(bn, path):
                to_fetch.append(path)

        code_candidates: list[str] = []
        for e in entries:
            if e.get("type") != "blob":
                continue
            path = e.get("path", "")
            if not isinstance(path, str) or _should_skip_blob_path(path):
                continue
            if _path_segments_skipped(path):
                continue
            suf = Path(path).suffix.lower()
            if suf not in CODE_SUFFIXES:
                continue
            sz = e.get("size")
            if isinstance(sz, int) and sz > MAX_FILE_BYTES:
                continue
            code_candidates.append(path)

        rng = random.Random(seed)
        sample_n = min(3, len(code_candidates))
        if sample_n > 0:
            sampled = rng.sample(code_candidates, k=sample_n)
            for p in sampled:
                if p not in to_fetch:
                    to_fetch.append(p)

        seen: set[str] = set()
        ordered: list[str] = []
        for p in to_fetch:
            if p not in seen:
                seen.add(p)
                ordered.append(p)

        file_map: dict[str, str] = {}
        fetches = 0
        for rel in ordered:
            if fetches >= MAX_CONTENT_FETCHES:
                break
            text = _fetch_file_text(client, owner, repo, rel, ref)
            fetches += 1
            if text is not None:
                file_map[rel] = text

        logical_root = Path("/__github__") / owner / repo
        return run_full_scan_from_file_map(file_map, root_dirs, logical_root, seed=seed)


def _fnmatch_root_lint(basename: str, fullpath: str) -> bool:
    """Root-level lint config filenames."""
    if "/" in fullpath.replace("\\", "/"):
        return False
    if fnmatch.fnmatch(basename, ".eslintrc*"):
        return True
    if fnmatch.fnmatch(basename, "eslint.config.*"):
        return True
    if fnmatch.fnmatch(basename, ".prettierrc*"):
        return True
    if fnmatch.fnmatch(basename, "prettier.config.*"):
        return True
    if basename == "ruff.toml":
        return True
    if basename == ".editorconfig":
        return True
    return False
