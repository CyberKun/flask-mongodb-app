# ---------------------------------------------------------------------------
# Dockerfile for the Flask + MongoDB application
# ---------------------------------------------------------------------------
# Python 3.9 is used because pymongo==3.12.0 (pinned by the assignment) ships
# prebuilt wheels only up to CPython 3.9. On newer Pythons pip has to compile
# it from source, which needs a compiler and makes the build slower and less
# predictable.
FROM python:3.9-slim

# PYTHONDONTWRITEBYTECODE: do not write .pyc files into the image
# PYTHONUNBUFFERED:        send logs straight to stdout (visible in kubectl logs)
# PIP_NO_CACHE_DIR:        keep the image small
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Run as an unprivileged user instead of root
RUN useradd --create-home --uid 10001 appuser

# Copy requirements first so this layer is cached until requirements change
COPY requirements.txt .
RUN pip install -r requirements.txt

# Copy the application code
COPY app.py .

USER 10001

EXPOSE 5000

# Gunicorn is a production WSGI server. The Flask dev server is single-process
# and not meant for load, which matters when testing the autoscaler.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--timeout", "60", "--access-logfile", "-", "app:app"]
