ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ARG PIP_INDEX_URL=""
ARG UV_DEFAULT_INDEX=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    HOME=/tmp \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

RUN if [ -n "${PIP_INDEX_URL}" ]; then \
      pip install --no-cache-dir -i "${PIP_INDEX_URL}" uv==0.11.28; \
    else \
      pip install --no-cache-dir uv==0.11.28; \
    fi

COPY pyproject.toml uv.lock .python-version alembic.ini ./
COPY migrations ./migrations
COPY src ./src

RUN if [ -n "${UV_DEFAULT_INDEX}" ]; then \
      UV_DEFAULT_INDEX="${UV_DEFAULT_INDEX}" uv sync --frozen --no-dev; \
    else \
      uv sync --locked --no-dev; \
    fi && chmod -R a+rX /app

EXPOSE 8000

CMD ["xixi-api"]
