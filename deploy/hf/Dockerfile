# All-in-one public demo image (e.g. a Hugging Face Docker Space): ChaiCart's systems + Veridel in ONE container.
# Self-hosting uses docker-compose.yml instead (one service per container). Everything here is synthetic.
#
# Base: the official MongoDB 7 image (Ubuntu 22.04), so mongod runs with its own libraries.
FROM docker.io/library/mongo:7.0

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
      postgresql libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b fonts-dejavu-core ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

# Static binaries from the same images the compose stack uses.
COPY --from=docker.io/chrislusf/seaweedfs:3.80 /usr/bin/weed /usr/local/bin/weed
COPY --from=docker.io/axllent/mailpit:v1.21 /mailpit /usr/local/bin/mailpit
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /usr/local/bin/uv

# Hugging Face runs Spaces as uid 1000.
RUN useradd -m -u 1000 user
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY vendor ./vendor
RUN uv python install 3.12 && uv sync --frozen --no-dev --no-install-project --python 3.12
COPY veridel ./veridel
COPY demo ./demo
COPY deploy ./deploy
RUN uv sync --frozen --no-dev --python 3.12 && chmod +x deploy/hf/start.sh && chown -R user:user /app

USER user
ENV HOME=/home/user PATH=/app/.venv/bin:$PATH \
    VERIDEL_HOSTED_DEMO=1 VERIDEL_LLM_PROVIDER=rules-only VERIDEL_INLINE_WORKER=1 \
    DATA_DIR=/home/user/data \
    VERIDEL_DB_DSN=postgresql+psycopg://veridel:veridel@127.0.0.1:5432/veridel \
    CHAICART_PG_DSN=postgresql://veridel:veridel@127.0.0.1:5432/chaicart \
    CHAICART_MONGO_URL=mongodb://127.0.0.1:27017 CHAICART_S3_URL=http://127.0.0.1:8333 \
    CRM_URL=http://127.0.0.1:58101 HELPDESK_URL=http://127.0.0.1:58102 \
    SMTP_HOST=127.0.0.1 SMTP_PORT=1025 \
    MAILPIT_INTERNAL_URL=http://127.0.0.1:8025 MAILPIT_PUBLIC_URL=/mailbox/
EXPOSE 7860
ENTRYPOINT []
CMD ["/app/deploy/hf/start.sh"]
