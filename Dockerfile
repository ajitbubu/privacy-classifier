# syntax=docker/dockerfile:1
#
# One image for the scanner CLI (`privacy-scan`), the API and the upload worker.
#
#   docker build -t privacy-classifier .                          # model-backed (default)
#   docker build --build-arg EXTRAS="postgres" -t ... .           # rules only, no torch
#   docker build --build-arg EXTRAS="gliner2 postgres s3 sftp" ...  # + S3 and SFTP sources
#   ... use "opf" in place of "gliner2" for openai/privacy-filter
#   ... add "columnar msg" for Parquet, Avro and Outlook .msg files
# SQL (SQLite, PostgreSQL) and SharePoint sources need no extra.
#
# EXTRAS is a space-separated list of the extras in pyproject.toml. The model itself is
# never in the image: mount it and point PII_MODEL_PATH at it. Scanning never downloads.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
ARG EXTRAS="gliner2 postgres"
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/venv
RUN pip install --no-cache-dir uv==0.11.7
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY src ./src
# Exactly the locked versions; the project itself is installed, not linked.
RUN uv sync --frozen --no-dev --no-editable \
      $(for extra in ${EXTRAS}; do printf -- '--extra %s ' "${extra}"; done)

FROM ${PYTHON_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin \
 && rm -rf /var/lib/apt/lists/*
# A fixed numeric id, so Kubernetes can check runAsNonRoot and volumes can be owned by it.
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /nonexistent scanner \
 && install -d -o 10001 -g 10001 -m 0700 /var/lib/pii /var/lib/pii/data
COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
USER 10001:10001
WORKDIR /var/lib/pii
ENTRYPOINT ["privacy-scan"]
