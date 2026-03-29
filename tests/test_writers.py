"""Tests for .mdc builders and writing rules to disk."""

from __future__ import annotations

from pathlib import Path

import pytest

from detectors import run_full_scan
from writers import (
    build_architecture_mdc,
    build_coding_style_mdc,
    build_tech_stack_mdc,
    render_rule_bundle,
    write_rule_files,
)


def _parse_frontmatter_block(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    assert lines[0] == "---"
    meta: dict[str, str] = {}
    i = 1
    while i < len(lines) and lines[i] != "---":
        line = lines[i]
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"')
        i += 1
    assert lines[i] == "---"
    body = "\n".join(lines[i + 1 :])
    return meta, body


def test_render_rule_bundle_keys(sample_repo: Path) -> None:
    r = run_full_scan(sample_repo, seed=1)
    bundle = render_rule_bundle(r)
    assert set(bundle) == {"tech-stack.mdc", "architecture.mdc", "coding-style.mdc"}
    for body in bundle.values():
        assert body.startswith("---")


def test_tech_stack_mdc_frontmatter_and_sections(sample_repo: Path) -> None:
    r = run_full_scan(sample_repo, seed=1)
    text = build_tech_stack_mdc(r)
    meta, body = _parse_frontmatter_block(text)
    assert meta.get("alwaysApply") == "true"
    assert "description" in meta
    assert "Node / frontend signals" in body
    assert "Python signals" in body
    assert "Ruleforge" in body


def test_architecture_mdc_lists_observed_folders(sample_repo: Path) -> None:
    r = run_full_scan(sample_repo, seed=1)
    text = build_architecture_mdc(r)
    meta, body = _parse_frontmatter_block(text)
    assert meta.get("alwaysApply") == "true"
    assert "`domain/`" in body or "`services/`" in body


def test_coding_style_mdc_globs_and_not_always_apply(sample_repo: Path) -> None:
    r = run_full_scan(sample_repo, seed=1)
    text = build_coding_style_mdc(r)
    meta, body = _parse_frontmatter_block(text)
    assert meta.get("alwaysApply") == "false"
    assert "globs" in meta
    assert "**/*." in meta["globs"]
    assert "Observed patterns" in body


def test_style_globs_js_only(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"dependencies":{}}\n', encoding="utf-8")
    r = run_full_scan(tmp_path, seed=0)
    text = build_coding_style_mdc(r)
    meta, _ = _parse_frontmatter_block(text)
    assert meta["globs"] == "**/*.{ts,tsx,js,jsx,mjs,cjs}"


def test_style_globs_python_only(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("flask\n", encoding="utf-8")
    r = run_full_scan(tmp_path, seed=0)
    text = build_coding_style_mdc(r)
    meta, _ = _parse_frontmatter_block(text)
    assert meta["globs"] == "**/*.{py,pyi}"


def test_write_rule_files_writes_three_mdc(workspace_copy: Path) -> None:
    r = run_full_scan(workspace_copy, seed=7)
    try:
        paths = write_rule_files(r)
    except PermissionError:
        pytest.skip("Cannot create .cursor/ in this environment.")
    assert len(paths) == 3
    names = {p.name for p in paths}
    assert names == {"tech-stack.mdc", "architecture.mdc", "coding-style.mdc"}
    for p in paths:
        assert p.read_text(encoding="utf-8").startswith("---")


def test_write_rule_files_overwrites_on_second_run(workspace_copy: Path) -> None:
    r = run_full_scan(workspace_copy, seed=3)
    try:
        write_rule_files(r)
        p = workspace_copy / ".cursor" / "rules" / "tech-stack.mdc"
        first = p.read_text(encoding="utf-8")
        r2 = run_full_scan(workspace_copy, seed=9)
        write_rule_files(r2)
        second = p.read_text(encoding="utf-8")
    except PermissionError:
        pytest.skip("Cannot create .cursor/ in this environment.")
    assert first.startswith("---") and second.startswith("---")
