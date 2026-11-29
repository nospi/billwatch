FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --compile-bytecode && rm -rf /root/.cache /usr/local/bin/uv

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod 0555 /entrypoint.sh \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin billwatch \
 && mkdir /data && chown billwatch:billwatch /data

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    BILLWATCH_HOME=/data \
    BILLWATCH_SEED=1 \
    BILLWATCH_INTERVAL_HOURS=24

# Run as an unprivileged user. The only writable places are /data (the volume) and /tmp.
USER billwatch
VOLUME /data

ENTRYPOINT ["/entrypoint.sh"]
CMD ["--help"]
