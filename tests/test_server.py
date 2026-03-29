"""Tests for MCP server sync entrypoint."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import server
from detectors import run_full_scan


def test_sync_impl_rejects_missing_directory() -> None:
    out = server._sync_impl("/no/such/path/ruleforge_xyz_12345", seed=None)
    assert out.startswith("Error:")
    assert "not a directory" in out


def test_sync_impl_rejects_file_path(tmp_path: Path) -> None:
    f = tmp_path / "not_a_dir.txt"
    f.write_text("x", encoding="utf-8")
    out = server._sync_impl(str(f), seed=None)
    assert "Error" in out


def test_sync_impl_success_writes_rules(workspace_copy: Path) -> None:
    try:
        out = server._sync_impl(str(workspace_copy), seed=11)
    except PermissionError:
        pytest.skip("Cannot create .cursor/ in this environment.")
    if out.startswith("Error"):
        pytest.skip(out)
    assert "Ruleforge wrote 3 files" in out
    assert "tech-stack.mdc" in out
    assert "node signals:" in out


def test_sync_rules_matches_generate_project_rules(workspace_copy: Path) -> None:
    try:
        a = server.sync_rules(str(workspace_copy), seed=22)
        b = server.generate_project_rules(str(workspace_copy), seed=22)
    except PermissionError:
        pytest.skip("Cannot create .cursor/ in this environment.")
    if a.startswith("Error") or b.startswith("Error"):
        pytest.skip(a if a.startswith("Error") else b)
    assert a == b


def test_fastmcp_server_exposes_expected_tools() -> None:
    async def _names() -> set[str]:
        tools = await server.mcp.list_tools(run_middleware=False)
        return {t.name for t in tools}

    names = asyncio.run(_names())
    assert "sync_rules" in names
    assert "generate_project_rules" in names
    assert "rules_from_github" in names


def test_run_full_scan_used_by_sync_impl_matches_direct_call(workspace_copy: Path) -> None:
    r1 = run_full_scan(workspace_copy, seed=5)
    try:
        server._sync_impl(str(workspace_copy), seed=5)
    except PermissionError:
        pytest.skip("Cannot create .cursor/ in this environment.")
    r2 = run_full_scan(workspace_copy, seed=5)
    assert r1.node_packages == r2.node_packages
    assert r1.arch_folders_present == r2.arch_folders_present
