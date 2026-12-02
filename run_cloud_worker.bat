@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   Flow Auto-Pipeline · Local PC Render Worker (Cloud Sync)
echo ============================================================
echo.

if not exist ".env.worker" (
    echo กรุณาตั้งค่าครั้งแรก:
    set /p HF_TOKEN="วาง Hugging Face Token (hf_...): "
    set /p HF_DATASET_REPO="ชื่อ HF Dataset [chopperptp/flow-auto-pipeline-storage]: "
    if "%HF_DATASET_REPO%"=="" set HF_DATASET_REPO=chopperptp/flow-auto-pipeline-storage
    set /p RENDER_APP_URL="วาง URL เว็บ Render ของคุณ (เช่น https://flow-auto-pipeline.onrender.com): "
    set /p APP_ACCESS_PASSWORD="รหัสผ่านหน้าเว็บ Render (ถ้าตั้งไว้, ไม่มีให้กด Enter): "
    (
        echo HF_TOKEN=%HF_TOKEN%
        echo HF_DATASET_REPO=%HF_DATASET_REPO%
        echo RENDER_APP_URL=%RENDER_APP_URL%
        echo APP_ACCESS_USER=admin
        echo APP_ACCESS_PASSWORD=%APP_ACCESS_PASSWORD%
    ) > .env.worker
    echo บันทึก .env.worker เรียบร้อยแล้ว!
    echo.
)

for /f "usebackq tokens=1,* delims==" %%A in (".env.worker") do (
    if not "%%A"=="" set "%%A=%%B"
)

echo กำลังเชื่อมต่อกับ Cloud Dataset: %HF_DATASET_REPO%
echo กด Ctrl+C เพื่อหยุดการทำงาน
echo.
python worker.py --cloud-sync
pause
