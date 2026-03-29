"""Scan a project tree for stack, architecture, lint config, and style signals."""

from __future__ import annotations

import fnmatch
import json
import os
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SKIP_DIR_NAMES = frozenset(
    {
        "node_modules",
        ".git",
        ".venv",
        "venv",
        "dist",
        "build",
        "__pycache__",
        ".next",
        ".mypy_cache",
        ".pytest_cache",
        ".tox",
        "target",
        "coverage",
    }
)

CODE_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".vue",
        ".svelte",
        ".mjs",
        ".cjs",
        ".css",
        ".go",
        ".rs",
    }
)

ARCH_DIRS = ("services", "components", "domain", "app", "src", "packages")

ROOT_MANIFEST_FILES = frozenset(
    {
        "package.json",
        "requirements.txt",
        "Pipfile",
        "pyproject.toml",
        "go.mod",
        "Cargo.toml",
        "Gemfile",
        "Dockerfile",
    }
)

KEYWORD_DEPS = {
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "@angular/core": "Angular",
    "svelte": "Svelte",
    "tailwindcss": "Tailwind CSS",
    "eslint": "ESLint",
    "prettier": "Prettier",
    "typescript": "TypeScript",
    "vite": "Vite",
    "webpack": "Webpack",
}

PY_KEYWORDS = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "pytest": "pytest",
    "ruff": "Ruff",
    "black": "Black",
    "mypy": "mypy",
    "pydantic": "Pydantic",
    "uvicorn": "Uvicorn",
}


@dataclass
class ScanFlags:
    """Manifest presence for glob hints (avoids disk checks for virtual/GitHub scans)."""

    has_package_json: bool = False
    has_pyproject_toml: bool = False
    has_requirements_txt: bool = False
    has_pipfile: bool = False


@dataclass
class StyleReport:
    files_sampled: list[str] = field(default_factory=list)
    functional_vs_class: str = "unknown"
    async_note: str = ""
    indent: str = "unknown"
    tailwind: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class ScanResult:
    root: Path
    node_packages: list[str] = field(default_factory=list)
    python_tools: list[str] = field(default_factory=list)
    other_stack: list[str] = field(default_factory=list)
    arch_folders_present: list[str] = field(default_factory=list)
    lint_configs: list[str] = field(default_factory=list)
    editorconfig_hints: list[str] = field(default_factory=list)
    style: StyleReport = field(default_factory=StyleReport)
    flags: ScanFlags = field(default_factory=ScanFlags)


def _deps_from_package_json(data: dict[str, Any]) -> list[str]:
    found: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        block = data.get(key)
        if isinstance(block, dict):
            for name in block:
                k = name.lower()
                if k in KEYWORD_DEPS:
                    found.add(KEYWORD_DEPS[k])
                elif "/" in k:
                    base = k.split("/")[-1]
                    if base in KEYWORD_DEPS:
                        found.add(KEYWORD_DEPS[base])
    return sorted(found)


def _scan_requirements_txt(text: str) -> list[str]:
    found: set[str] = set()
    for line in text.splitlines():
        line = line.strip().split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[<>=~!\[]", line, maxsplit=1)[0].strip().lower().replace("_", "-")
        if not name:
            continue
        base = name.split("[", 1)[0]
        if base in PY_KEYWORDS:
            found.add(PY_KEYWORDS[base])
    return sorted(found)


def _pyproject_poetry_dep_names(text: str) -> list[str]:
    """Package names from Poetry dependency tables (avoids whole-file substring false positives)."""
    names: list[str] = []
    for header in (
        "[tool.poetry.dependencies]",
        "[tool.poetry.group.dev.dependencies]",
        "[tool.poetry.group.main.dependencies]",
    ):
        idx = text.find(header)
        if idx < 0:
            continue
        chunk = text[idx + len(header) :]
        for line in chunk.splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                break
            if not stripped or stripped.startswith("#"):
                continue
            m = re.match(r"^([A-Za-z0-9_.-]+)\s*=", stripped)
            if m:
                names.append(m.group(1).lower().replace("_", "-"))
    return names


def scan_pyproject_text(text: str) -> tuple[list[str], bool]:
    found: set[str] = set()
    if re.search(r"\[tool\.ruff\]", text):
        found.add("Ruff")
    if re.search(r"\[tool\.black\]", text):
        found.add("Black")
    if re.search(r"\[tool\.pytest", text):
        found.add("pytest")
    low = text.lower()
    deps_block = re.search(
        r"(?:\[project\]\s*\n(?:[^\[]*\n)*?dependencies\s*=\s*\[)([^\]]+)\]",
        text,
        re.MULTILINE,
    )
    if deps_block:
        for m in re.finditer(r'"([^"]+)"', deps_block.group(1)):
            found.update(_scan_requirements_txt(m.group(1)))
    for name in _pyproject_poetry_dep_names(text):
        if name in PY_KEYWORDS:
            found.add(PY_KEYWORDS[name])
    return sorted(found), "ruff" in low or "[tool.ruff]" in text


def _detect_go_cargo_from_map(file_map: dict[str, str]) -> list[str]:
    out: list[str] = []
    if _get_root_or_nested(file_map, "go.mod"):
        out.append("Go (go.mod present)")
    if _get_root_or_nested(file_map, "Cargo.toml"):
        out.append("Rust (Cargo.toml present)")
    return out


def _detect_dockerfile_from_map(file_map: dict[str, str]) -> list[str]:
    text = _get_root_or_nested(file_map, "Dockerfile")
    if not text:
        return []
    head = text[:2000].lower()
    if "node" in head:
        return ["Docker: Node base image likely"]
    if "python" in head:
        return ["Docker: Python base image likely"]
    return []


def _get_root_or_nested(file_map: dict[str, str], basename: str) -> str | None:
    if basename in file_map:
        return file_map[basename]
    for k, v in file_map.items():
        if k.endswith(f"/{basename}"):
            return v
    return None


def flags_from_file_map(file_map: dict[str, str]) -> ScanFlags:
    def has_at_root(name: str) -> bool:
        return name in file_map

    def has_anywhere(name: str) -> bool:
        if name in file_map:
            return True
        return any(k.endswith(f"/{name}") for k in file_map)

    return ScanFlags(
        has_package_json=has_anywhere("package.json"),
        has_pyproject_toml=has_anywhere("pyproject.toml"),
        has_requirements_txt=has_at_root("requirements.txt") or has_anywhere("requirements.txt"),
        has_pipfile=has_at_root("Pipfile") or has_anywhere("Pipfile"),
    )


def detect_stack_from_file_map(file_map: dict[str, str]) -> ScanResult:
    """Stack signals from path→content map (posix relative paths)."""
    result = ScanResult(root=Path("."))
    pj = _get_root_or_nested(file_map, "package.json")
    if pj:
        try:
            data = json.loads(pj)
            if isinstance(data, dict):
                result.node_packages = _deps_from_package_json(data)
        except json.JSONDecodeError:
            pass
    req = _get_root_or_nested(file_map, "requirements.txt")
    if req:
        result.python_tools.extend(_scan_requirements_txt(req))
    pip = _get_root_or_nested(file_map, "Pipfile")
    if pip:
        result.python_tools.extend(_scan_requirements_txt(pip))
    ptp = _get_root_or_nested(file_map, "pyproject.toml")
    if ptp:
        extra, _ = scan_pyproject_text(ptp)
        result.python_tools = sorted(set(result.python_tools) | set(extra))
    result.other_stack.extend(_detect_go_cargo_from_map(file_map))
    result.other_stack.extend(_detect_dockerfile_from_map(file_map))
    if _get_root_or_nested(file_map, "Gemfile"):
        result.other_stack.append("Ruby (Gemfile present)")
    result.flags = flags_from_file_map(file_map)
    return result


def detect_architecture_from_root_dirs(root_level_dirs: frozenset[str]) -> list[str]:
    return [name for name in ARCH_DIRS if name in root_level_dirs]


def _path_segments_skipped(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    for p in parts[:-1]:
        if p in SKIP_DIR_NAMES:
            return True
        if p.startswith(".") and p not in (".", ".."):
            return True
    return False


def detect_lint_from_file_map(file_map: dict[str, str]) -> tuple[list[str], list[str]]:
    lint: list[str] = []
    path_keys = list(file_map.keys())

    def rootish(k: str) -> bool:
        return "/" not in k.replace("\\", "/")

    for k in path_keys:
        if not rootish(k):
            continue
        bn = Path(k).name
        if fnmatch.fnmatch(bn, ".eslintrc*") or fnmatch.fnmatch(bn, "eslint.config.*"):
            lint.append("ESLint config present")
            break
    for k in path_keys:
        if not rootish(k):
            continue
        bn = Path(k).name
        if fnmatch.fnmatch(bn, ".prettierrc*") or fnmatch.fnmatch(bn, "prettier.config.*"):
            lint.append("Prettier config present")
            break
    if any(Path(k).name == "ruff.toml" and rootish(k) for k in path_keys):
        lint.append("ruff.toml present")
    ptp = _get_root_or_nested(file_map, "pyproject.toml")
    if ptp and "[tool.ruff]" in ptp:
        lint.append("Ruff in pyproject.toml")
    hints: list[str] = []
    ec = _get_root_or_nested(file_map, ".editorconfig")
    if ec:
        m = re.search(r"indent_style\s*=\s*(\w+)", ec)
        if m:
            hints.append(f"EditorConfig indent_style={m.group(1)}")
        m = re.search(r"indent_size\s*=\s*(\d+)", ec)
        if m:
            hints.append(f"EditorConfig indent_size={m.group(1)}")
    return lint, hints


def sample_and_analyze_styles_from_file_map(
    file_map: dict[str, str],
    seed: int | None,
    k: int = 3,
) -> StyleReport:
    report = StyleReport()
    candidates = [
        rel
        for rel in file_map
        if not _path_segments_skipped(rel)
        and Path(rel).suffix.lower() in CODE_SUFFIXES
    ]
    if not candidates:
        report.notes.append("No source files found for style sampling.")
        return report
    rng = random.Random(seed)
    take = min(k, len(candidates))
    picked = rng.sample(candidates, k=take)
    max_bytes = 16_384
    for rel in picked:
        report.files_sampled.append(rel)
        text = file_map[rel][:max_bytes]
        _analyze_snippet(Path(rel), text, report)
    combined = [file_map[r][:max_bytes] for r in picked]
    if combined:
        report.indent = _indent_stats("\n".join(combined))
    return report


def run_full_scan_from_file_map(
    file_map: dict[str, str],
    root_level_dirs: frozenset[str],
    root: Path,
    seed: int | None = None,
) -> ScanResult:
    """Unified scan used by local disk and GitHub virtual trees."""
    stack = detect_stack_from_file_map(file_map)
    result = ScanResult(
        root=root,
        node_packages=stack.node_packages,
        python_tools=stack.python_tools,
        other_stack=stack.other_stack,
        flags=stack.flags,
    )
    result.arch_folders_present = detect_architecture_from_root_dirs(root_level_dirs)
    lint, ec = detect_lint_from_file_map(file_map)
    result.lint_configs = lint
    result.editorconfig_hints = ec
    result.style = sample_and_analyze_styles_from_file_map(file_map, seed=seed, k=3)
    return result


def _build_local_file_map(root: Path, seed: int | None) -> tuple[dict[str, str], frozenset[str]]:
    root = root.resolve()
    file_map: dict[str, str] = {}
    root_level_dirs = frozenset(
        p.name for p in root.iterdir() if p.is_dir() and not (p.name.startswith(".") and p.name != ".")
    )
    max_text = 512_000
    for name in ROOT_MANIFEST_FILES:
        p = root / name
        if p.is_file():
            try:
                file_map[name] = p.read_text(encoding="utf-8", errors="replace")[:max_text]
            except OSError:
                pass
    for pattern in (".eslintrc*", "eslint.config.*", ".prettierrc*", "prettier.config.*"):
        for p in root.glob(pattern):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                try:
                    file_map[rel] = p.read_text(encoding="utf-8", errors="replace")[:max_text]
                except OSError:
                    pass
    for extra in ("ruff.toml", ".editorconfig"):
        p = root / extra
        if p.is_file():
            try:
                file_map[extra] = p.read_text(encoding="utf-8", errors="replace")[:max_text]
            except OSError:
                pass
    candidates = iter_code_files(root)
    if candidates:
        rng = random.Random(seed)
        k = min(3, len(candidates))
        for p in rng.sample(candidates, k=k):
            rel = p.relative_to(root).as_posix()
            try:
                file_map[rel] = p.read_bytes()[:16_384].decode("utf-8", errors="replace")
            except OSError:
                pass
    return file_map, root_level_dirs


def sample_and_analyze_styles(root: Path, seed: int | None = None, k: int = 3) -> StyleReport:
    root = root.resolve()
    fm, _ = _build_local_file_map(root, seed)
    return sample_and_analyze_styles_from_file_map(fm, seed=seed, k=k)


def iter_code_files(root: Path, max_files: int = 8000) -> list[Path]:
    out: list[Path] = []
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_DIR_NAMES and not (d.startswith(".") and d not in (".", ".."))
        ]
        for fn in filenames:
            suf = Path(fn).suffix.lower()
            if suf not in CODE_SUFFIXES:
                continue
            p = Path(dirpath) / fn
            try:
                if p.is_file() and p.stat().st_size <= 512_000:
                    out.append(p)
            except OSError:
                continue
            if len(out) >= max_files:
                return out
    return out


def _analyze_snippet(path: Path, text: str, report: StyleReport) -> None:
    suf = path.suffix.lower()
    if suf in (".tsx", ".ts", ".jsx", ".js", ".vue", ".svelte", ".mjs", ".cjs"):
        classes = len(re.findall(r"\bclass\s+\w+", text))
        funcs = len(re.findall(r"\bfunction\s+", text)) + text.count("=>")
        if "extends Component" in text or "extends React.Component" in text:
            report.functional_vs_class = "class components seen (React)"
            report.notes.append(f"{path.name}: React class component pattern")
        elif classes > funcs + 2:
            report.functional_vs_class = "class-style JS/TS more common in sample"
        elif funcs > 0:
            report.functional_vs_class = "functional / function-style JS/TS in sample"
        if re.search(r"\b(async\s+function|async\s*\()", text):
            report.async_note = "async/await used in JS/TS sample"
        tw = (
            "tailwind" in text.lower()
            or "@apply" in text
            or re.search(
                r"className\s*=\s*[\"'][\w\[\]:\s/-]*(?:flex|grid|p-|m-|text-|bg-)",
                text,
            )
        )
        if tw:
            report.tailwind = True
    if suf == ".css":
        if "tailwind" in text.lower() or "@apply" in text:
            report.tailwind = True
    if suf in (".py", ".pyi"):
        defs = len(re.findall(r"^\s*def\s+", text, re.MULTILINE))
        asyncdefs = len(re.findall(r"^\s*async\s+def\s+", text, re.MULTILINE))
        classes = len(re.findall(r"^\s*class\s+", text, re.MULTILINE))
        if asyncdefs > defs // 2 and asyncdefs > 0:
            report.async_note = "heavy use of async def in Python sample"
        elif asyncdefs > 0:
            report.async_note = "async def present in Python sample"
        if classes > defs:
            report.functional_vs_class = "more classes than top-level defs in Python sample"
        elif defs > 0:
            report.functional_vs_class = "function-oriented Python in sample"


def _indent_stats(text: str) -> str:
    tab_lines = 0
    space_lines = 0
    widths: list[int] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.match(r"^(\s+)", line)
        if not m:
            continue
        ws = m.group(1)
        if "\t" in ws:
            tab_lines += 1
        else:
            space_lines += 1
            widths.append(len(ws))
    if tab_lines > space_lines * 2:
        return "tabs dominant in sample"
    if space_lines == 0:
        return "no clear indent in sample"
    if widths:
        from collections import Counter

        c = Counter(w % 8 or w for w in widths if w > 0)
        common = c.most_common(1)[0][0] if c else 4
        return f"spaces dominant (~{common}-space indent in sample)"
    return "spaces dominant in sample"


def detect_architecture(root: Path) -> list[str]:
    root = root.resolve()
    root_level_dirs = frozenset(
        p.name for p in root.iterdir() if p.is_dir() and not (p.name.startswith(".") and p.name != ".")
    )
    return detect_architecture_from_root_dirs(root_level_dirs)


def detect_stack(root: Path) -> ScanResult:
    root = root.resolve()
    fm, _ = _build_local_file_map(root, None)
    r = detect_stack_from_file_map(fm)
    r.root = root
    return r


def detect_lint_configs(root: Path) -> tuple[list[str], list[str]]:
    root = root.resolve()
    fm, _ = _build_local_file_map(root, None)
    return detect_lint_from_file_map(fm)


def run_full_scan(root: Path, seed: int | None = None) -> ScanResult:
    root = root.resolve()
    file_map, root_dirs = _build_local_file_map(root, seed)
    return run_full_scan_from_file_map(file_map, root_dirs, root, seed=seed)
