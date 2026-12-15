# syntax=docker/dockerfile:1
# Multi-arch image (linux/amd64, linux/arm64): python:3.12-slim and all
# dependencies ship wheels for these platforms, so no compiler is needed.
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MEXDATA_TEMPLATE_DIR=/app/templates/asset_dictionaries \
    MONGODB_URI=mongodb://mongo:27017

WORKDIR /app

# dependencies first (better layer caching); requirements.txt pins the tested versions
COPY requirements.txt pyproject.toml README.md LICENSE ./
COPY mexdata ./mexdata
# Behind a TLS-intercepting proxy (common in university / company networks) pass its CA:
#   docker build --secret id=ca_cert,src=/path/to/ca.crt --build-arg HTTPS_PROXY=... .
RUN --mount=type=secret,id=ca_cert,required=false \
    if [ -f /run/secrets/ca_cert ]; then export PIP_CERT=/run/secrets/ca_cert; fi; \
    pip install -c requirements.txt ".[all]"

COPY templates ./templates
COPY data ./data
COPY tests ./tests

RUN useradd --create-home --uid 10001 mex && chown -R mex /app
USER mex

EXPOSE 8000 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import mexdata.db as d; d.get_client().admin.command('ping')" || exit 1

CMD ["mexdata", "--help"]
