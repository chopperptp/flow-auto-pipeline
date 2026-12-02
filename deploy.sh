#!/usr/bin/env bash
# สคริปต์ติดตั้งและเปิดใช้งาน Flow Auto-Pipeline บน Linux VPS แบบคำสั่งเดียว
# วิธีใช้: bash deploy.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

echo "========================================================"
echo "  Flow Auto-Pipeline · 24/7 Cloud VPS Installer (Docker)"
echo "========================================================"

# 1. ตรวจสอบและติดตั้ง Docker อัตโนมัติหากยังไม่มี
if ! command -v docker >/dev/null 2>&1; then
    echo "[1/4] ไม่พบ Docker — กำลังติดตั้ง Docker อัตโนมัติ..."
    curl -fsSL https://get.docker.com | sh
    sudo usermod -aG docker "${USER}" || true
else
    echo "[1/4] พบ Docker แล้ว: $(docker --version)"
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: ไม่พบปลั๊กอิน 'docker compose' กรุณาติดตั้ง docker-compose-plugin ก่อน"
    exit 1
fi

# 2. สร้างโฟลเดอร์เก็บข้อมูลถาวร
echo "[2/4] เตรียมโฟลเดอร์เก็บข้อมูลถาวร (data, projects, profiles)..."
mkdir -p data projects profiles

# 3. ตั้งค่าไฟล์ .env
if [ ! -f .env ]; then
    echo "[3/4] ตั้งค่าไฟล์ .env สำหรับเซิร์ฟเวอร์ของคุณ:"
    read -rp "  - ตั้งรหัสผ่านเข้าหน้าเว็บ (เว้นว่างถ้าใช้ Cloudflare Access ล็อกแทน): " APP_PASS
    read -rp "  - ตั้งรหัสผ่านหน้าจอ noVNC สำหรับล็อกอิน Google Flow [flowpass123]: " VNC_PASS
    VNC_PASS="${VNC_PASS:-flowpass123}"
    read -rp "  - วาง Cloudflare Tunnel Token (เว้นว่างถ้าจะเข้าผ่าน IP:8000 ก่อน): " CF_TOKEN

    if [ -n "${CF_TOKEN}" ]; then
        WEB_BIND="127.0.0.1:8000"
        VNC_BIND="127.0.0.1:6080"
    else
        WEB_BIND="0.0.0.0:8000"
        VNC_BIND="0.0.0.0:6080"
    fi

    cat > .env <<EOF
APP_ACCESS_USER=admin
APP_ACCESS_PASSWORD=${APP_PASS}
VNC_PASSWORD=${VNC_PASS}
AUTO_START_WORKER=true
FLOW_WEB_BIND=${WEB_BIND}
FLOW_VNC_BIND=${VNC_BIND}
CLOUDFLARE_TUNNEL_TOKEN=${CF_TOKEN}
EOF
    echo "  -> บันทึก .env เรียบร้อยแล้ว"
else
    echo "[3/4] พบไฟล์ .env อยู่แล้ว (ข้ามการตั้งค่าใหม่)"
fi

# โหลดค่า .env เพื่อตรวจว่ามี Cloudflare Tunnel Token หรือไม่
set -a
# shellcheck disable=SC1091
source .env
set +a

# 4. Build และรันคอนเทนเนอร์ 24 ชม.
echo "[4/4] กำลังสร้าง Docker Image และเปิดระบบ..."
if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
    docker compose --profile tunnel up -d --build
    echo ""
    echo "========================================================"
    echo "  ติดตั้งสำเร็จ! ระบบ + Cloudflare Tunnel ทำงาน 24 ชม. แล้ว"
    echo "  ตรวจสอบสถานะ: docker compose --profile tunnel ps"
    echo "  ดู Log:       docker logs -f flow-auto-pipeline"
    echo "========================================================"
else
    docker compose up -d --build
    echo ""
    echo "========================================================"
    echo "  ติดตั้งสำเร็จ! ระบบทำงาน 24 ชม. แล้ว"
    echo "  Web UI: http://<VPS-IP>:8000"
    echo "  noVNC:  http://<VPS-IP>:6080/vnc.html"
    echo "  ดู Log: docker logs -f flow-auto-pipeline"
    echo "========================================================"
fi
