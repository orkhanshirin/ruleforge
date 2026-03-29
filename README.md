# Ruleforge

Local MCP server (Python + [FastMCP](https://gofastmcp.com/)) that infers stack, layout, lint, and style signals, then emits modular Cursor rules:

- `tech-stack.mdc` — `alwaysApply: true`
- `architecture.mdc` — `alwaysApply: true`
- `coding-style.mdc` — file globs from detected languages

You can scan a **directory on disk** (writes `.cursor/rules/` there) or a **public GitHub repo** over the REST API (no clone; the tool returns JSON so the agent can write rules into the open workspace).

**Tools**

| Tool | Purpose |
|------|---------|
| **`sync_rules`** | Scan `project_root` and write the three `.mdc` files under `project_root/.cursor/rules/`. |
| **`generate_project_rules`** | Alias of `sync_rules`. |
| **`rules_from_github`** | Resolve repo via **`repo_url`** or **`owner`** + **`repo`** (+ optional `ref`, `seed`). Returns JSON with a `files` map. Intended for the agent to create `.cursor/rules/` locally. |

Optional **`seed`** (integer) makes style sampling reproducible where applicable.

Logs go to **stderr** only so stdio MCP stays clean.

## Setup ([uv](https://docs.astral.sh/uv/))

Dependencies live in [`pyproject.toml`](pyproject.toml). Install the environment (runtime + dev tools such as pytest):

```bash
cd hackcafe_project/ruleforge
uv sync --group dev
```

If your default index cannot resolve `fastmcp`, point uv at PyPI for this project:

```bash
UV_INDEX_URL=https://pypi.org/simple uv sync --group dev
```

## Run locally

```bash
cd hackcafe_project/ruleforge
uv run python server.py
```

Uses stdio transport by default (suitable for Cursor).

### HTTP mode (hosted deploy)

For Railway, Render, Fly.io, etc., set **`RULEFORGE_TRANSPORT=http`** and **`PORT`** (the platform usually sets `PORT`). See **[docs/DEPLOY.md](docs/DEPLOY.md)** for step-by-step hosting and Cursor **`url`** configuration.

## Cursor `mcp.json`

**Important:** `uv run` only sees [`pyproject.toml`](pyproject.toml) when it knows which **project directory** to use. If Cursor does not set `cwd` correctly, you get `ModuleNotFoundError: No module named 'fastmcp'` because `uv` runs a plain interpreter with no project deps.

Do this once so `.venv` exists:

```bash
cd hackcafe_project/ruleforge
uv sync
```

### Recommended: `uv run --directory` (works even if `cwd` is wrong)

Replace `RF` with your absolute Ruleforge path (the folder that contains `pyproject.toml` and `server.py`).

```json
{
  "mcpServers": {
    "ruleforge": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/ABSOLUTE/PATH/TO/hackcafe_project/ruleforge",
        "python",
        "/ABSOLUTE/PATH/TO/hackcafe_project/ruleforge/server.py"
      ]
    }
  }
}
```

`--directory` pins the project so dependencies resolve the same way as in your terminal.

### Alternative: call the venv Python directly

After `uv sync`, this avoids `uv` entirely:

```json
{
  "mcpServers": {
    "ruleforge": {
      "command": "/ABSOLUTE/PATH/TO/hackcafe_project/ruleforge/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/hackcafe_project/ruleforge/server.py"],
      "cwd": "/ABSOLUTE/PATH/TO/hackcafe_project/ruleforge"
    }
  }
}
```

### Using the tools (local disk)

Pass the **directory to scan** as `project_root` (absolute path). Example: `/Users/you/projects/my-app`.

### Using `rules_from_github`

**How the agent “sends a URL”:** MCP tools only receive **structured arguments**—there is no separate URL field in the protocol. The model reads what the user wrote (or the open repo link) and fills tool parameters. Ruleforge supports that in two ways:

1. **`repo_url`** — paste a normal browser or `git@github.com:…` URL. Branch/ref is taken from `/tree/…`, `/blob/…`, or `/commits/…` when present; otherwise **`ref`** applies (default `main`).
2. **`owner`** + **`repo`** (+ optional **`ref`**, **`seed`**) — same as calling the GitHub API manually.

You can document in Cursor rules that the agent should prefer `repo_url` when the user drops a link.

Successful response (stringified JSON):

```json
{
  "ok": true,
  "summary": "node=… python=… arch=…",
  "files": {
    "tech-stack.mdc": "…",
    "architecture.mdc": "…",
    "coding-style.mdc": "…"
  }
}
```

On failure: `{"ok": false, "error": "…"}` (e.g. repo not found, rate limit, tree too large).

- **Public repos** work without a token; unauthenticated GitHub rate limits are low—set **`GITHUB_TOKEN`** on the server (classic PAT or fine-grained with **Contents: read**) for higher limits or **private** repositories.
- The server calls `https://api.github.com` only; no git binary or full clone.

### Library use

For custom pipelines, `writers.render_rule_bundle(scan_result)` returns the same `dict[str, str]` as the `files` field. `detectors.run_full_scan_from_file_map` plus `github_remote.scan_github_public_repo` mirror the server logic. Use `github_remote.parse_github_repo_url` if you need the same URL parsing outside the MCP tool.

## Scan limits (large monorepos)

### Local disk (`sync_rules`)

Walk and sampling are intentionally bounded:

- At most **8000** source files are collected for random sampling (`detectors.iter_code_files`).
- Only files **≤ 512 KiB** are considered as candidates.
- Each sampled file reads at most **16 KiB** for heuristics.

### GitHub (`rules_from_github`)

- Recursive **git tree** must not be truncated by GitHub and must stay under **50,000** entries (otherwise the tool returns an error).
- At most **30** content fetches per scan; manifests and a small random sample of source files (same spirit as local sampling).
- Each fetched blob is capped at **512 KiB** text (UTF-8, replacement on errors).

## Tests

```bash
cd hackcafe_project/ruleforge
uv run pytest
```

Verbose: `uv run pytest -v`. After editing `detectors.py`, `writers.py`, or `server.py`, this is the main regression check.

`workspace_copy` tests use a temp directory under this repo (`ruleforge_test_*`; see `.gitignore`). If your environment blocks creating `.cursor/`, tests that call `write_rule_files` / `_sync_impl` will **skip** with a clear reason.
