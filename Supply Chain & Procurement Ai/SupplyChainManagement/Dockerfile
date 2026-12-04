# syntax=docker/dockerfile:1.7
# One image, several roles (api | orchestrator | poller | workers) selected by the container command.
FROM python:3.12-slim AS base

ARG WITH_OCR=true
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# OCR engine for scanned PDF purchase orders (on by default; --build-arg WITH_OCR=false omits it,
# in which case OCR reports ocr_unavailable and scanned orders go to human review)
RUN if [ "$WITH_OCR" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
        && rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src ./src
COPY migrations ./migrations
COPY scripts ./scripts
COPY evals ./evals

RUN useradd --create-home --uid 10001 app && mkdir -p /app/cache && chown -R app:app /app/cache
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')" || exit 1

# Default role: API. Override `command` for orchestrator / poller / workers.
CMD ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
