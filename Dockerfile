# syntax=docker/dockerfile:1
#
# One image for the scanner CLI (`privacy-scan`), the API, the upload worker and the built
# web UI (/opt/pii-ui, served by pii_app.server; serve S5). No Node at runtime.
#
#   docker build -t privacy-classifier .                          # model-backed (default)
#   docker build --build-arg EXTRAS="postgres" -t ... .           # rules only, no torch
#   docker build --build-arg EXTRAS="gliner2 postgres s3 sftp" ...  # + S3 and SFTP sources
#   ... add "columnar msg" for Parquet, Avro and Outlook .msg files
#   ... add "ibmi" for DB2 for i sources (gap T53): also a Java runtime and JTOpen
#   ... add "mysql" for MySQL and MariaDB sources (gap T57), "mongodb" for MongoDB (gap T56)
#   ... add "oracle" for Oracle sources (gap T61; thin mode, no Oracle Client in the image)
#   ... add "mssql" for SQL Server sources (gap T62; pymssql, FreeTDS inside its wheel)
#   ... add "hana" for SAP HANA sources (gap T104; hdbcli is under SAP's developer licence)
#   ... add "spserver" for SharePoint Server (on-premises) sources (gap T64; NTLM)
# SQL (SQLite, PostgreSQL) and SharePoint sources need no extra.
#
# EXTRAS is a space-separated list of the extras in pyproject.toml. The model itself is
# never in the image: mount it and point PII_MODEL_PATH at it. Scanning never downloads.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG NODE_IMAGE=node:22-bookworm-slim

FROM ${NODE_IMAGE} AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/tsconfig.json web/vite.config.ts web/index.html ./
COPY web/public ./public
COPY web/src ./src
COPY scripts/check-bundle.mjs /src/scripts/
# The production CSP runs no inline script: refuse a build that has one (serve S4). The
# key is invented: no UI key exists here, so none can reach the bundle.
RUN npm run build \
 && PII_UI_API_KEY=image-build-has-no-ui-key-0123456789abcdef npm run check:bundle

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
ARG EXTRAS="gliner2 postgres"
# gap T53: with "ibmi" in EXTRAS, a headless Java runtime and JTOpen, the open-source DB2 for
# i JDBC driver, at a pinned version whose SHA-256 is checked here, with its licence beside
# it (deploy/third_party/jtopen). Not in the default image. Scanning never downloads.
ARG JTOPEN_VERSION=21.0.7
ARG JTOPEN_SHA256=d2c06bba78d20b4733a3fabc9fe6ccabac337f7298bea95c6766108fa0b420f8
COPY deploy/third_party/jtopen /tmp/jtopen
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin \
 && case " ${EXTRAS} " in *" ibmi "*) \
      apt-get install -y --no-install-recommends default-jre-headless curl ca-certificates \
      && install -d -m 0755 /opt/jtopen \
      && curl -fsSL -o /opt/jtopen/jt400.jar \
         "https://repo1.maven.org/maven2/net/sf/jt400/jt400/${JTOPEN_VERSION}/jt400-${JTOPEN_VERSION}.jar" \
      && echo "${JTOPEN_SHA256}  /opt/jtopen/jt400.jar" | sha256sum -c - \
      && install -m 0644 /tmp/jtopen/LICENSE /tmp/jtopen/NOTICE /opt/jtopen/ \
      && chmod 0644 /opt/jtopen/jt400.jar \
      && apt-get purge -y curl && apt-get autoremove -y ;; \
    esac \
 && rm -rf /tmp/jtopen /var/lib/apt/lists/*
# A fixed numeric id, so Kubernetes can check runAsNonRoot and volumes can be owned by it.
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /nonexistent scanner \
 && install -d -o 10001 -g 10001 -m 0700 /var/lib/pii /var/lib/pii/data
COPY --from=build /opt/venv /opt/venv
COPY --from=web /src/web/dist /opt/pii-ui
ENV PATH=/opt/venv/bin:$PATH \
    PII_UI_DIR=/opt/pii-ui \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
USER 10001:10001
WORKDIR /var/lib/pii
ENTRYPOINT ["privacy-scan"]
