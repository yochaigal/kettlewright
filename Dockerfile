FROM python:3.11

ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies from uv.lock, exactly as locked, into the image's Python (no virtualenv, so flask and gunicorn
# are on PATH as before). The dev group (tests, linters) stays out.
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/usr/local UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock /app/
RUN uv sync --frozen --no-dev --no-cache

COPY . /app/

RUN mkdir -p /app/instance
RUN chmod +x /app/entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/bin/bash", "/app/entrypoint.sh"]
