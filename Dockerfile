FROM python:3.12.13-alpine3.23 AS builder
RUN python -m pip install --no-cache-dir uv==0.11.26
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN UV_PROJECT_ENVIRONMENT=/app/.venv uv sync --frozen --no-dev --no-install-project

FROM python:3.12.13-alpine3.23 AS runtime
RUN for attempt in 1 2 3 4 5; do \
        apk upgrade --no-cache && break; \
        [ "$attempt" -eq 5 ] && exit 1; \
        sleep 2; \
    done
RUN printf '%s\n' \
        'https://dl-cdn.alpinelinux.org/alpine/edge/main' \
        'https://dl-cdn.alpinelinux.org/alpine/edge/community' \
        >> /etc/apk/repositories \
    && for attempt in 1 2 3 4 5; do \
        apk add --no-cache \
            ffmpeg=8.1.2-r1 \
            ffmpeg-libs=8.1.2-r1 \
            libsndfile=1.2.2-r3 \
            sqlite-libs=3.53.4-r0 \
        && break; \
        [ "$attempt" -eq 5 ] && exit 1; \
        sleep 2; \
    done \
    && addgroup -S -g 10001 seedance \
    && adduser -S -D -H -u 10001 -G seedance seedance
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --chown=seedance:seedance . /app
RUN mkdir -p /app/outputs/videos /app/outputs/thumbnails /app/outputs/tmp \
    && chown -R seedance:seedance /app/outputs
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER seedance
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health/live', timeout=3)"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
