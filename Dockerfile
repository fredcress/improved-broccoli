FROM python:3.13-slim

LABEL org.opencontainers.image.source="https://github.com/fredcress/improved-broccoli"
LABEL org.opencontainers.image.description="cryptop - self-hosted UK crypto tax calculator"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CRYPTOP_DATA=/data \
    CRYPTOP_PORT=8080

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /app/src

VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"CRYPTOP_PORT\"]}/healthz',timeout=4)"

ENTRYPOINT ["cryptop"]
CMD ["serve"]
