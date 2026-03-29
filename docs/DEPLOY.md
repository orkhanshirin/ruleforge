# Deploying Ruleforge (HTTP MCP)

Your **local** setup uses **stdio** (Cursor runs `python server.py` as a subprocess). Hosted platforms need a **long‑running HTTP** server instead.

FastMCP supports that. This repo runs HTTP when **`RULEFORGE_TRANSPORT=http`** is set; **`PORT`** is read from the environment (Railway/Render inject it).

---

## Important: where files are written

Tools **`sync_rules`** / **`generate_project_rules`** write under **`project_root/.cursor/rules/` on the machine that runs the server**.

- **Local stdio:** that is your laptop → rules land in your repo. Good.
- **Remote HTTP:** that is the **container’s disk** → rules are created **on the server**, not in your local Cursor workspace, unless that path is a clone/mount you control.

Tool **`rules_from_github`** does **not** write to disk. It returns JSON with `files` (the three `.mdc` bodies). From **remote HTTP**, the Cursor agent can still materialize rules in **your** open workspace by writing those strings under `.cursor/rules/`. From **local stdio**, you can use either disk tools or `rules_from_github` depending on whether the project is already on disk.

A hosted instance is useful if you:

- scan repos **already present on the server** (pass their path to `sync_rules`), or  
- use **`rules_from_github`** so responses carry rule text without cloning on the server, or  
- treat the deployment as a **demo / integration test** of the MCP HTTP endpoint.

For day‑to‑day “rules in my checkout,” **local stdio** plus `sync_rules` remains the simplest path.

---

## Why not Vercel?

**Vercel** is optimized for **short serverless** requests. An MCP server is a **long‑lived** process (uvicorn + streaming HTTP). It does not map cleanly to Vercel functions. Prefer **Railway**, **Render**, **Fly.io**, or a small **VPS**.

---

## Option 1: Railway (good free tier to try)

### 1) Prepare the repo

- Ensure [`Dockerfile`](../Dockerfile), [`pyproject.toml`](../pyproject.toml), and [`uv.lock`](../uv.lock) are committed.
- If Ruleforge lives in a **monorepo**, set the Railway **root directory** to `hackcafe_project/ruleforge` (or your path).

### 2) Create the service

1. Go to [railway.app](https://railway.app) → **New project** → **Deploy from GitHub** (or empty project + connect repo).
2. Railway detects the **Dockerfile** and builds the image.
3. In the service **Settings → Networking**, generate a **public URL** (HTTPS).

### 3) Environment variables

| Variable | Value |
|----------|--------|
| `RULEFORGE_TRANSPORT` | `http` |
| `PORT` | Usually **set automatically** by Railway; do not hardcode in the Dockerfile. |

Optional:

| Variable | Purpose |
|----------|---------|
| `RULEFORGE_HOST` | Default `0.0.0.0` (listen on all interfaces). |
| `RULEFORGE_HTTP_PATH` | Default `/mcp` (FastMCP streamable HTTP path). |
| `GITHUB_TOKEN` | **Bearer** token for `api.github.com`. Improves rate limits for **`rules_from_github`** and is **required** for private repositories. Do not commit it; set it in the platform’s secret store. Classic PAT needs `repo` (private) or public read scope; fine-grained tokens need **Contents: read** on the target repo. |

### 4) Health check

After deploy, your MCP base URL is:

`https://<your-service>.up.railway.app/mcp`

(path is `/mcp` unless you changed `RULEFORGE_HTTP_PATH`).

### 5) Connect Cursor (remote MCP)

In **Cursor Settings → MCP** or **`~/.cursor/mcp.json`**, add a **URL**-based server (exact shape can vary slightly by Cursor version; if the UI offers **Streamable HTTP** / **HTTP**, use that):

```json
{
  "mcpServers": {
    "ruleforge-remote": {
      "url": "https://YOUR-RAILWAY-HOST/mcp"
    }
  }
}
```

Restart Cursor. Confirm the server shows as connected.

### 6) Call the tools

- **`sync_rules`:** pass `project_root` that **exists inside the container** (e.g. clone or mount at `/app/repo`). A path on **your laptop** will **not** work from a remote server.
- **`rules_from_github`:** pass **`repo_url`** (browser or `git@github.com:…` link) or `owner` + `repo` (+ optional `ref`). No clone on the server; the response includes `.mdc` text for the agent to write locally. Set **`GITHUB_TOKEN`** if you hit rate limits or need private repos.

---

## Option 2: Render

1. **New → Web Service** → connect the repo.
2. **Runtime:** Docker (or use **Native** with build command `curl -LsSf https://astral.sh/uv/install.sh | sh` and start `RULEFORGE_TRANSPORT=http uv run python server.py` — Docker is simpler).
3. Set **public** HTTP port to the one Render assigns; map it to **`PORT`** (Render sets `PORT` automatically).
4. Use the same **`url`** in Cursor as above, e.g. `https://your-service.onrender.com/mcp`.

---

## Option 3: Fly.io

1. Install `flyctl`, run `fly launch` in the Ruleforge directory (with Dockerfile present).
2. Ensure `fly.toml` exposes the internal port that matches **`PORT`** (often `8080` on Fly; set `PORT=8080` or align Fly’s `internal_port` with what the app reads).
3. Deploy; use `https://your-app.fly.dev/mcp` in Cursor.

---

## Run HTTP locally (smoke test)

```bash
cd hackcafe_project/ruleforge
RULEFORGE_TRANSPORT=http PORT=8765 uv run python server.py
```

Open another terminal:

```bash
curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8765/mcp
```

You should get a non‑connection error response from the MCP route (exact status depends on method); the point is the server is listening.

---

## Security

A public MCP URL with **no authentication** lets anyone who guesses the URL invoke your tools. For anything beyond experiments, put the service **behind auth** (platform IP allowlist, reverse proxy + token, or FastMCP’s auth features if you enable them) before sharing the URL.

---

## Summary

| Platform | Fits Ruleforge HTTP? |
|----------|----------------------|
| Railway / Render / Fly / VPS | Yes |
| Vercel | No (wrong model) |
| Local Cursor (stdio) | Best for **`sync_rules`** straight into your checkout |
| **`rules_from_github`** | Works over HTTP or stdio; returns rule text for the agent to save locally |
