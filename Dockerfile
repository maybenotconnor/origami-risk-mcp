FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --no-cache \
 && useradd --system --uid 10001 --home-dir /data --create-home app

# /data holds FastMCP's encrypted sign-in records, and nothing from Origami.
ENV PATH=/app/.venv/bin:$PATH \
    MCP_TRANSPORT=http \
    FASTMCP_HOME=/data
VOLUME /data
USER app
EXPOSE 8000
CMD ["origami-risk-mcp"]
