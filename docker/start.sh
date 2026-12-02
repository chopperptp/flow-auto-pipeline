#!/usr/bin/env bash
set -euo pipefail

export DISPLAY="${DISPLAY:-:99}"
export PORT="${PORT:-7860}"
VNC_PORT="${VNC_PORT:-5900}"
NOVNC_PORT="${NOVNC_PORT:-6080}"
VNC_PASSWORD="${VNC_PASSWORD:-}"
AUTO_START_WORKER="${AUTO_START_WORKER:-false}"
HF_BACKUP_INTERVAL="${HF_BACKUP_INTERVAL:-600}"

# 1. Restore persistent DB, Chrome profiles & projects from Private Hugging Face Dataset (if configured)
if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_DATASET_REPO:-}" ]; then
    echo "[start.sh] Restoring persistent state from Hugging Face Dataset (${HF_DATASET_REPO})..."
    python /app/hf_sync.py restore || echo "[start.sh] Warning: initial HF restore failed, starting fresh."
fi

# 2. Start virtual X11 display (allows non-headless Chromium inside cloud containers)
echo "[start.sh] Starting virtual X11 display on ${DISPLAY} (1366x860x24)..."
rm -f /tmp/.X99-lock
Xvfb "${DISPLAY}" -screen 0 1366x860x24 -ac +extension GLX +render -noreset >/tmp/xvfb.log 2>&1 &
sleep 1

echo "[start.sh] Starting Fluxbox window manager..."
fluxbox >/dev/null 2>&1 &
sleep 1

# 3. Start x11vnc on localhost:5900 (bridged directly by FastAPI /vnc/websockify on the same port!)
echo "[start.sh] Starting x11vnc on 127.0.0.1:${VNC_PORT}..."
if [ -n "${VNC_PASSWORD}" ]; then
    x11vnc -storepasswd "${VNC_PASSWORD}" /tmp/vncpass >/dev/null 2>&1
    x11vnc -display "${DISPLAY}" -rfbport "${VNC_PORT}" -rfbauth /tmp/vncpass -localhost -forever -shared -bg -o /tmp/x11vnc.log
else
    x11vnc -display "${DISPLAY}" -rfbport "${VNC_PORT}" -nopw -localhost -forever -shared -bg -o /tmp/x11vnc.log
fi

# Also keep standalone websockify on 6080 for VPS users who tunnel port 6080 directly
websockify --web=/usr/share/novnc "${NOVNC_PORT}" "127.0.0.1:${VNC_PORT}" >/tmp/novnc.log 2>&1 &

# 4. Periodic cloud backup loop (for Hugging Face Spaces free ephemeral disk)
if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_DATASET_REPO:-}" ]; then
    (
        while true; do
            sleep "${HF_BACKUP_INTERVAL}"
            python /app/hf_sync.py backup >/tmp/hf_backup.log 2>&1 || true
        done
    ) &
fi

# Graceful shutdown hook: save final backup before container stops
cleanup() {
    echo "[start.sh] Shutdown signal received..."
    if [ -n "${HF_TOKEN:-}" ] && [ -n "${HF_DATASET_REPO:-}" ]; then
        echo "[start.sh] Running final Hugging Face Dataset backup..."
        python /app/hf_sync.py backup || true
    fi
    exit 0
}
trap cleanup SIGTERM SIGINT

# 5. Optional auto-start of background queue worker
if [ "${AUTO_START_WORKER}" = "true" ]; then
    echo "[start.sh] AUTO_START_WORKER=true -> launching worker.py in background..."
    python /app/worker.py &
fi

# 6. Start FastAPI Web UI & single-port noVNC gateway
echo "[start.sh] Starting Flow Auto-Pipeline FastAPI server on 0.0.0.0:${PORT}..."
uvicorn main:app --host 0.0.0.0 --port "${PORT}" &
UVICORN_PID=$!
wait "${UVICORN_PID}"
