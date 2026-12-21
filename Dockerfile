FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY servidor/requirements.txt servidor/requirements.txt
RUN pip install --no-cache-dir -r servidor/requirements.txt

COPY servidor servidor
COPY extension_src extension_src

ENV TESSERACT_CMD=/usr/bin/tesseract \
    EXT_DIR=/app/extension_src \
    PYTHONUNBUFFERED=1
WORKDIR /app/servidor

# 1 proceso + hilos: los trabajos viven en memoria. Render pasa $PORT.
CMD ["sh", "-c", "gunicorn app:app --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 8 --timeout 120"]
