# Slim: every dependency installs from a wheel that bundles its own libraries, so the full image's compilers,
# headers and tools went unused. 3.13 runs the pages 10-20% faster than 3.11.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies from uv.lock, exactly as locked, into the image's Python (no virtualenv, so flask and gunicorn
# are on PATH as before). The dev group (tests, linters) stays out.
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/usr/local UV_LINK_MODE=copy
COPY pyproject.toml uv.lock /app/
RUN uv sync --frozen --no-dev --no-cache

# Python's compiled files are made here, its own library's too (the base image comes without), or each container would
# make them at its first start. 2: without docstrings, 7 MB less in every worker; `flask ... --help` says less.
ENV PYTHONOPTIMIZE=2
RUN python -m compileall -q -j 0 /usr/local/lib/python3.*

COPY . /app/

# So are the app's, and its stylesheets.
RUN python -m compileall -q -j 0 /app
RUN python -c "from pathlib import Path; from app.assets import compile_stylesheets as go; go(Path('app/static'))"

RUN mkdir -p /app/instance
RUN chmod +x /app/entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/bin/bash", "/app/entrypoint.sh"]
