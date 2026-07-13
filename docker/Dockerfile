FROM python:3.12-slim-bookworm

# libgomp1 is needed by onnxruntime; libglib2.0-0 by opencv-headless.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# Downloaded ONNX models land in the cache; point it at the config volume
# so first-run downloads survive container recreation.
ENV XDG_CACHE_HOME=/config/.cache
VOLUME /config

CMD ["lumiolpr", "run", "--config", "/config/config.yaml"]
