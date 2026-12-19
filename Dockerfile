FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser \
    && mkdir -p /data && chown appuser:appgroup /data

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip && pip install .

USER appuser

CMD ["uvicorn", "--factory", "engine.interfaces.api.runtime:create_production_app", "--host", "0.0.0.0", "--port", "8000"]
