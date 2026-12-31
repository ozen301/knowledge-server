FROM python:3.14-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --locked --no-dev --no-editable --no-python-downloads --python /usr/local/bin/python3.14

FROM python:3.14-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git ripgrep libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 1777 /cache
COPY --from=build /app/.venv /app/.venv
COPY tests/fixtures/vault/ /sample/
ENV PATH="/app/.venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1
USER 65532:65532
CMD ["knowledge-server-http", "--config", "/etc/knowledge-server/config.toml"]
