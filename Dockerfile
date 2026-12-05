FROM python:3.12-slim

# Instalacja uv z oficjalnego obrazu
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Najpierw tylko pliki zależności (cache warstw Dockera!)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Potem reszta kodu i instalacja projektu
COPY home_ops_analyst ./home_ops_analyst
COPY scripts ./scripts
COPY config ./config
COPY README.md ./
RUN uv sync --frozen --no-dev

# Katalog na wolumen z bazą
RUN mkdir -p /app/data

# Domyślny PATH z venv
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1