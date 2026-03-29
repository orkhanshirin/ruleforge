"""Ruleforge MCP server — sync modular Cursor rules from repository signals."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from fastmcp import FastMCP

from detectors import run_full_scan
from github_remote import parse_github_repo_url, scan_github_public_repo
from writers import render_rule_bundle, write_rule_files

_LOG = logging.getLogger("ruleforge")
if not _LOG.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("[ruleforge] %(levelname)s: %(message)s"))
    _LOG.addHandler(_h)
    _LOG.setLevel(logging.INFO)

mcp = FastMCP("Ruleforge")


def _sync_impl(project_root: str, seed: int | None) -> str:
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        _LOG.error("not a directory: %s", project_root)
        return f"Error: not a directory: {project_root}"
    _LOG.info("scanning %s", root)
    result = run_full_scan(root, seed=seed)
    try:
        paths = write_rule_files(result)
    except ValueError as e:
        _LOG.error("%s", e)
        return f"Error: {e}"
    summary_bits = [
        f"node signals: {len(result.node_packages)}",
        f"python signals: {len(result.python_tools)}",
        f"arch folders: {result.arch_folders_present or 'none'}",
    ]
    written = "\n".join(f"  - {p}" for p in paths)
    return (
        f"Ruleforge wrote {len(paths)} files under .cursor/rules/\n{written}\n"
        f"Summary: {', '.join(summary_bits)}"
    )


@mcp.tool
def sync_rules(project_root: str, seed: int | None = None) -> str:
    """Scan project_root and write tech-stack.mdc, architecture.mdc, coding-style.mdc."""
    return _sync_impl(project_root, seed)


@mcp.tool
def generate_project_rules(project_root: str, seed: int | None = None) -> str:
    """Alias for sync_rules — same modular .mdc output."""
    return _sync_impl(project_root, seed)


@mcp.tool
def rules_from_github(
    owner: str = "",
    repo: str = "",
    ref: str = "main",
    seed: int | None = None,
    repo_url: str | None = None,
) -> str:
    """
    Scan a GitHub repo via API (no clone). Returns compact JSON:
    {"ok": true, "summary": "...", "files": {"tech-stack.mdc": "...", ...}}

    **How the agent passes the repo:** MCP only sends structured fields. Either
    set ``repo_url`` to a normal link (``https://github.com/org/repo`` or
    ``.../tree/branch/...``) or set ``owner`` and ``repo`` (and optional ``ref``).

    Private repos need server env ``GITHUB_TOKEN``. The agent should write
    ``files`` into ``.cursor/rules/`` locally.
    """
    ru = (repo_url or "").strip()
    if ru:
        parsed = parse_github_repo_url(ru)
        if isinstance(parsed, str):
            return json.dumps({"ok": False, "error": parsed})
        o, r, ref_from_url = parsed
        owner, repo = o, r
        if ref_from_url is not None:
            ref = ref_from_url
    o_st, r_st = owner.strip(), repo.strip()
    if not o_st or not r_st:
        return json.dumps({"ok": False, "error": "Provide repo_url or both owner and repo."})
    scanned = scan_github_public_repo(o_st, r_st, ref=(ref.strip() or "main"), seed=seed)
    if isinstance(scanned, str):
        return json.dumps({"ok": False, "error": scanned})
    bundle = render_rule_bundle(scanned)
    summary = (
        f"node={len(scanned.node_packages)} python={len(scanned.python_tools)} "
        f"arch={scanned.arch_folders_present or 'none'}"
    )
    return json.dumps({"ok": True, "summary": summary, "files": bundle}, ensure_ascii=False)


def main() -> None:
    """stdio locally; set RULEFORGE_TRANSPORT=http for Railway/Render/Fly (uses PORT)."""
    import os

    mode = os.environ.get("RULEFORGE_TRANSPORT", "stdio").strip().lower()
    if mode in ("http", "streamable-http", "sse"):
        port = int(os.environ.get("PORT", "8000"))
        host = os.environ.get("RULEFORGE_HOST", "0.0.0.0")
        path = os.environ.get("RULEFORGE_HTTP_PATH", "/mcp")
        mcp.run(transport=mode, host=host, port=port, path=path)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
