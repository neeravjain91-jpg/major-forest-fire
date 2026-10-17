# Production Dockerfile for India Forest Fire Intelligence Platform
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=5000

WORKDIR /app

# Install system dependencies (including OpenMP for LightGBM)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code and necessary runtime assets
COPY application.py firms_service.py app.py ./
COPY src/ ./src/
COPY data/processed/ ./data/processed/
COPY data/events/ ./data/events/
COPY data/features/ ./data/features/
COPY results/ ./results/
COPY static/ ./static/
COPY templates/ ./templates/

# Expose default port
EXPOSE 5000

# Healthcheck
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:5000/api/firms-status || exit 1

# Launch production WSGI server
CMD exec gunicorn --bind 0.0.0.0:${PORT:-5000} --workers 2 --threads 4 --timeout 120 application:app
