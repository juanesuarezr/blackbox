FROM node:24.24.0-slim AS web
WORKDIR /web
RUN npm install -g pnpm@11.22.0
COPY apps/dashboard/web/package.json apps/dashboard/web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/dashboard/web ./
RUN pnpm build

FROM python:3.13.18-slim-trixie AS python
COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /usr/local/bin/
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-workspace --package blackbox-demo
COPY . .
RUN uv sync --frozen --no-dev --package blackbox-demo

FROM python:3.13.18-slim-trixie
RUN useradd --no-create-home blackbox
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH
COPY --from=python /app/.venv .venv
# The packages are installed as links to these, and the API finds the web build next to its own.
COPY packages packages
COPY apps apps
COPY benchmarks benchmarks
COPY --from=web /web/dist apps/dashboard/web/dist
USER blackbox
# All interfaces of the container. docker-compose.yml publishes the port on 127.0.0.1 only.
CMD ["python", "-m", "blackbox_demo.controller", "--host", "0.0.0.0"]
