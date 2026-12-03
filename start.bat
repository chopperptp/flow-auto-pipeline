@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Flow Auto-Pipeline · Local Studio (http://localhost:8000)
echo ============================================================
echo.
echo [1/2] กำลังปิดเซิร์ฟเวอร์เก่าบนพอร์ต 8000 (ถ้ามี)...
powershell -NoProfile -Command "$conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue; foreach ($c in $conns) { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $c.OwningProcess) -ErrorAction SilentlyContinue; if ($p -and $p.ParentProcessId) { $pp = Get-Process -Id $p.ParentProcessId -ErrorAction SilentlyContinue; if ($pp -and $pp.ProcessName -like 'python*') { Stop-Process -Id $pp.Id -Force -ErrorAction SilentlyContinue } }; Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul
echo [2/2] กำลังเปิดเซิร์ฟเวอร์เวอร์ชันล่าสุด (Auto-Reload)...
start "" http://localhost:8000
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload
pause
