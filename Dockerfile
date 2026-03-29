# Ruleforge MCP over HTTP (FastMCP + uvicorn). Use with Railway, Render, Fly.io, etc.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY detectors.py writers.py server.py github_remote.py ./

ENV RULEFORGE_TRANSPORT=http
ENV RULEFORGE_HOST=0.0.0.0

# Platforms (Railway, Render) set PORT at runtime.
EXPOSE 8000

CMD ["uv", "run", "python", "server.py"]
