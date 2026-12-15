# Build context is the repository root: docker build -f targets/buggy_shop/Dockerfile .
FROM python:3.12-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /usr/local/bin/uv
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-hashes --no-emit-project --only-group shop -o requirements.txt \
    && uv pip install --system --no-cache -r requirements.txt --target /deps

FROM python:3.12-slim
RUN useradd --system --create-home --uid 10001 shop
ENV PYTHONPATH=/deps:/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=deps /deps /deps
COPY targets/buggy_shop/shop /app/shop
WORKDIR /app
USER shop
ENV BUG_FLAGS=none BUG_SEED=0
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=10 \
    CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
CMD ["python", "-m", "uvicorn", "shop.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
