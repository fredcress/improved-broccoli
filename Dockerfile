FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
RUN useradd -r -u 1000 app
USER app
WORKDIR /data
ENTRYPOINT ["cryptop"]
CMD ["--help"]
