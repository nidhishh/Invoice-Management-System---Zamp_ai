FROM python:3.12-slim
# Expose src/ on PYTHONPATH so the container imports zamp_ap.* directly.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home ap && chown ap:ap /app
COPY . .
USER ap
EXPOSE 8000
# Launch the ASGI app from the zamp_ap package under src/.
CMD ["sh", "-c", "exec uvicorn zamp_ap.app:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]

