#################################################
#                                               #
#   DOCKERFILE – Watcher                        #
#                                               #
#################################################

#################################################
#               BUILD ARGS                      #
#################################################
ARG PYTHON_VERSION=3.12.10
ARG DEBIAN_SUITE=bookworm
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

#################################################
#                FRONTEND BUILD                #
#################################################
FROM node:22-bookworm-slim AS frontend-builder

WORKDIR /frontend

COPY package*.json .npmrc ./
# Cypress downloads its test browser (250 MB) when it installs: the image only builds the bundle
RUN CYPRESS_INSTALL_BINARY=0 npm ci

COPY . .

# Build the React bundle (Vite)
RUN npm run build

#################################################
#                BACKEND BUILD                 #
#################################################
FROM python:3.12-slim-bookworm AS backend-builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

# A slow network must not fail the build of the dependencies (the default timeout is 30 s)
ENV UV_HTTP_TIMEOUT=300

# Build-time dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        pkg-config \
        libssl-dev \
        libldap2-dev \
        libsasl2-dev \
        libmariadb-dev \
        curl \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install uv (pinned)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

COPY requirements.txt .

# Install dependencies directly into system python
RUN uv pip install --system --no-cache -r requirements.txt

# PyTorch (CPU pinned)
RUN uv pip install --system --extra-index-url https://download.pytorch.org/whl/cpu torch==2.13.0 torchvision==0.28.0 torchaudio==2.11.0

# Entity model in the image (PRELOAD_HF_MODELS=false: downloaded at first use). The fallback language model (988 MB)
# only with PRELOAD_LOCAL_LLM=true; without it the summaries use the first sentences of the articles.
ARG PRELOAD_HF_MODELS=true
ARG PRELOAD_LOCAL_LLM=false
ARG HF_LOCAL_MODEL=Qwen/Qwen2.5-0.5B-Instruct
ENV HF_HOME=/opt/huggingface
RUN if [ "$PRELOAD_HF_MODELS" = "true" ]; then \
        python -c "from huggingface_hub import snapshot_download; snapshot_download('dslim/bert-base-NER', allow_patterns=['*.json','*.safetensors','*.txt','*.model'])"; \
        if [ "$PRELOAD_LOCAL_LLM" = "true" ]; then \
            python -c "from huggingface_hub import snapshot_download; snapshot_download('$HF_LOCAL_MODEL', allow_patterns=['*.json','*.safetensors','*.txt','*.model'])"; \
        fi; \
    else mkdir -p "$HF_HOME"; fi

# Not needed at run time: package tests (not django/test), torch headers and tests, hf-xet
RUN find /usr/local/lib/python3.12/site-packages -type d -name tests -prune -exec rm -rf {} + \
    && rm -rf /usr/local/lib/python3.12/site-packages/torch/test /usr/local/lib/python3.12/site-packages/torch/include \
    && (uv pip uninstall --system hf-xet || true)


#################################################
#                   RUNTIME                    #
#################################################
FROM python:3.12-slim-bookworm

LABEL title='Watcher' \
        description='Watcher is a Django & React JS automated platform for discovering new potentially cybersecurity threats targeting your organisation.' \
        documentation='https://thalesgroup-cert.github.io/Watcher/' \
        source='https://github.com/thalesgroup-cert/Watcher'

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Runtime-only libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
        libldap-common \
        libsasl2-2 \
        libmariadb3 \
        libssl3 \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy Python environment from builder
COPY --from=backend-builder /usr/local /usr/local

# Local models, offline (HF_HUB_OFFLINE=0 in the .env if built with PRELOAD_HF_MODELS=false)
ENV HF_HOME=/opt/huggingface \
    HF_HUB_OFFLINE=1
COPY --from=backend-builder /opt/huggingface /opt/huggingface

# Copy application code
COPY . .

# The React bundle (main.js, main.css) is not committed: this build is the only place it comes from. It goes where the
# frontend app keeps its static files, so that collectstatic below picks it up and Django serves it as
# /static/frontend/main.js. Only that folder is copied, not the whole build folder (node_modules, sources...).
COPY --from=frontend-builder /frontend/Watcher/frontend/static/frontend/ /app/Watcher/frontend/static/frontend/

WORKDIR /app/Watcher

# Collect static files for production purpose
RUN python manage.py collectstatic --noinput


EXPOSE 9002

CMD ["gunicorn", "watcher.wsgi:application"]
