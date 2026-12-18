FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-calc libreoffice-writer tesseract-ocr tesseract-ocr-hin \
      fonts-crosextra-carlito fonts-crosextra-caladea fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml .
COPY app ./app
RUN pip install --no-cache-dir -e ".[dev]"
COPY . .
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
