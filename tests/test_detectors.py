"""Tests for stack, architecture, lint detection, file walking, and style heuristics."""

from __future__ import annotations

from pathlib import Path

import pytest

from detectors import (
    detect_architecture,
    detect_lint_configs,
    detect_stack,
    iter_code_files,
    run_full_scan,
    sample_and_analyze_styles,
)


def test_detect_architecture_finds_common_folders(sample_repo: Path) -> None:
    found = detect_architecture(sample_repo)
    assert "domain" in found
    assert "services" in found
    assert "src" in found


def test_package_json_peer_dependency_scoped(sample_repo: Path) -> None:
    r = detect_stack(sample_repo)
    assert "React" in r.node_packages
    assert "Tailwind CSS" in r.node_packages
    assert "TypeScript" in r.node_packages


def test_poetry_pyproject_maps_dependencies(poetry_pkg: Path) -> None:
    r = run_full_scan(poetry_pkg, seed=0)
    assert "FastAPI" in r.python_tools
    assert "Uvicorn" in r.python_tools


def test_pep621_pyproject_and_ruff(pep621_pkg: Path) -> None:
    r = run_full_scan(pep621_pkg, seed=0)
    assert "Django" in r.python_tools
    assert "Black" in r.python_tools
    lint, _ = detect_lint_configs(pep621_pkg)
    assert any("Ruff" in x for x in lint)


def test_requirements_txt_scan(req_pkg: Path) -> None:
    r = run_full_scan(req_pkg, seed=0)
    assert "Flask" in r.python_tools
    assert "pytest" in r.python_tools
    assert "mypy" in r.python_tools


def test_go_mod_signal(go_pkg: Path) -> None:
    r = run_full_scan(go_pkg, seed=0)
    assert any("Go" in x for x in r.other_stack)


def test_dockerfile_python_signal(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    r = run_full_scan(tmp_path, seed=0)
    assert any("Python" in x and "Docker" in x for x in r.other_stack)


def test_gemfile_signal(tmp_path: Path) -> None:
    (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\n', encoding="utf-8")
    r = run_full_scan(tmp_path, seed=0)
    assert any("Ruby" in x for x in r.other_stack)


def test_lint_and_editorconfig(tmp_path: Path) -> None:
    (tmp_path / ".eslintrc.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "prettier.config.mjs").write_text("export default {}\n", encoding="utf-8")
    (tmp_path / "ruff.toml").write_text("[lint]\n", encoding="utf-8")
    (tmp_path / ".editorconfig").write_text(
        "root = true\n[*]\nindent_style = space\nindent_size = 2\n",
        encoding="utf-8",
    )
    lint, hints = detect_lint_configs(tmp_path)
    assert "ESLint config present" in lint
    assert "Prettier config present" in lint
    assert "ruff.toml present" in lint
    assert any("indent_style=space" in h for h in hints)
    assert any("indent_size=2" in h for h in hints)


def test_iter_code_files_skips_node_modules(tmp_path: Path) -> None:
    (tmp_path / "ok.ts").write_text("export const x = 1;\n", encoding="utf-8")
    nested = tmp_path / "node_modules" / "pkg"
    nested.mkdir(parents=True)
    (nested / "hidden.ts").write_text("export const y = 2;\n", encoding="utf-8")
    files = iter_code_files(tmp_path)
    rels = {p.relative_to(tmp_path).as_posix() for p in files}
    assert "ok.ts" in rels
    assert not any("node_modules" in r for r in rels)


def test_iter_code_files_max_files_cap(tmp_path: Path) -> None:
    for i in range(5):
        (tmp_path / f"f{i}.js").write_text("// x\n", encoding="utf-8")
    files = iter_code_files(tmp_path, max_files=3)
    assert len(files) == 3


def test_sample_styles_reproducible_with_seed(sample_repo: Path) -> None:
    a = sample_and_analyze_styles(sample_repo, seed=12345, k=3)
    b = sample_and_analyze_styles(sample_repo, seed=12345, k=3)
    assert a.files_sampled == b.files_sampled


def test_empty_tree_style_report(tmp_path: Path) -> None:
    rep = sample_and_analyze_styles(tmp_path, seed=1, k=3)
    assert rep.files_sampled == []
    assert any("No source files" in n for n in rep.notes)


def test_python_async_heuristic(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text(
        "async def foo():\n    await bar()\n\nasync def baz():\n    pass\n",
        encoding="utf-8",
    )
    rep = sample_and_analyze_styles(tmp_path, seed=0, k=1)
    assert rep.files_sampled == ["main.py"]
    assert "async" in rep.async_note.lower()


def test_css_tailwind_heuristic(tmp_path: Path) -> None:
    (tmp_path / "a.css").write_text(
        "@tailwind base;\n.btn { @apply flex p-2; }\n",
        encoding="utf-8",
    )
    rep = sample_and_analyze_styles(tmp_path, seed=0, k=1)
    assert rep.tailwind is True


def test_run_full_scan_wires_lint_into_result(sample_repo: Path) -> None:
    r = run_full_scan(sample_repo, seed=42)
    assert isinstance(r.lint_configs, list)
    assert isinstance(r.editorconfig_hints, list)
    assert r.style.indent != "unknown" or r.style.files_sampled
