# Official Playwright Python image (includes Chromium + Linux graphics dependencies)
# Compatible with Hugging Face Spaces (Docker SDK, uid 1000, port 7860) AND Cloud VPS
FROM mcr.microsoft.com/playwright/python:v1.49.0-noble

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    DISPLAY=:99 \
    PORT=7860 \
    FLOW_DB_PATH=/app/data/pipeline.db \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Install virtual X11 display, Fluxbox WM, x11vnc, noVNC client files, and Thai fonts
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    fluxbox \
    x11vnc \
    novnc \
    websockify \
    fonts-noto-core \
    fonts-thai-tlwg \
    && rm -rf /var/lib/apt/lists/*

# Ensure non-root UID 1000 exists (required by Hugging Face Spaces)
RUN id -u 1000 >/dev/null 2>&1 || useradd -m -u 1000 user

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && playwright install chromium \
    && chmod -R a+rX /ms-playwright

COPY . /app

# Normalize CRLF line endings and grant full permissions to UID 1000
RUN sed -i 's/\r$//' /app/docker/start.sh \
    && chmod +x /app/docker/start.sh \
    && mkdir -p /app/data /app/projects /app/profiles /tmp/.X11-unix \
    && chown -R 1000:1000 /app \
    && chmod 1777 /tmp /tmp/.X11-unix

USER 1000

EXPOSE 7860 8000 6080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"7860\")}/health', timeout=3)" || exit 1

ENTRYPOINT ["/app/docker/start.sh"]
