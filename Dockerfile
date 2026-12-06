# texclaim web app with pandoc (Markdown and Word manuscripts).
#   docker build -t texclaim .
#   docker run --rm -p 8765:8765 -v texclaim-data:/data --env-file .env texclaim
# Agent CLIs (cli:claude, cli:codex, ...) are not installed in the image: use a provider key,
# a local server reachable from the container, or the demo model.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends pandoc \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml constraints.txt README.md ./
COPY src ./src
RUN pip install --no-cache-dir -c constraints.txt . \
 && useradd --create-home --uid 1000 texclaim \
 && mkdir -p /data && chown texclaim /data

USER texclaim
ENV TEXCLAIM_HOST=0.0.0.0 \
    TEXCLAIM_PORT=8765 \
    TEXCLAIM_DATA_DIR=/data/projects \
    TEXCLAIM_CONFIG_DIR=/data/config \
    TEXCLAIM_CACHE_DIR=/data/cache
VOLUME /data
EXPOSE 8765
CMD ["texclaim", "serve"]
