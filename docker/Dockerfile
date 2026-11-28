# syntax=docker/dockerfile:1
# Build from the repository root:  docker build -f docker/Dockerfile -t legal-api .

FROM python:3.11-slim AS build
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-lock.txt .
# Exact, hash-checked versions (see requirements-lock.txt).
RUN pip install --no-cache-dir --prefix=/install --require-hashes -r requirements-lock.txt

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# Tesseract reads text from uploaded pictures and scanned PDF pages (OCR).
# English and Urdu language data; choose with OCR_LANGUAGES (default "eng").
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-urd \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /install /usr/local
RUN useradd --system --uid 10001 --home /app app \
    && mkdir -p /app/storage/documents /app/data/case_law \
    && chown -R app:app /app/storage /app/data
COPY --chown=app:app app ./app
COPY --chown=app:app config ./config
COPY --chown=app:app db ./db
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app scripts ./scripts
USER app

EXPOSE 8000
# Migrations first, then the server. --proxy-headers makes the client IP (used
# for rate limits) the real caller's when running behind Render / nginx.
CMD ["sh", "scripts/start.sh"]
