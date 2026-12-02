# คู่มือขึ้นเว็บไซต์ฟรี 100% บน Render.com (ไม่ต้องใช้บัตรเครดิต!)

สถาปัตยกรรมแบบ **Hybrid Cloud ฟรี 100% (0 บาท, ไม่มีบัตรเครดิต):**
- **หน้าเว็บไซต์ออนไลน์ 24 ชม. บน Render.com (ฟรี 750 ชม./เดือน):** เปิดจากมือถือหรือคอมที่ไหนก็ได้เพื่อสร้างเรื่อง, อัปโหลดตัวละคร, เขียนตอน/สคริปต์, ตรวจ Pre-flight, กดส่งเข้าคิว และดูคลิป `.mp4` ที่เสร็จแล้ว
- **ที่เก็บข้อมูลถาวรฟรีบน Hugging Face Private Dataset:** ใช้คลัง `chopperptp/flow-auto-pipeline-storage` ที่สร้างไว้แล้ว (ข้อมูลและคลิปวิดีโอไม่หายแม้ Render พักเครื่องแล้วตื่นใหม่)
- **ตัวเจน Google Flow บนคอม Windows ของคุณ (`run_cloud_worker.bat`):** ดับเบิลคลิกตอนเปิดคอมเพื่อให้ Chrome ในเครื่องดึงคิวจากเว็บมาเจนวิดีโอ Google Flow แล้วส่ง `.mp4` กลับขึ้นไปแสดงบนเว็บ Render ให้อัตโนมัติ!

---

## ขั้นตอนที่ 1: นำโฟลเดอร์ `flow-auto-pipeline` ขึ้น GitHub (ฟรี)

1. สร้าง Repository ใหม่บน https://github.com/new (ตั้งชื่อ `flow-auto-pipeline`, เลือกเป็น **Private** ก็ได้!)
2. เปิด PowerShell ในโฟลเดอร์ `flow-auto-pipeline` แล้วอัปโหลดโค้ดขึ้น GitHub:
   ```powershell
   cd "c:\Users\NITRO\Desktop\program create video\flow-auto-pipeline"
   git init
   git add .
   git commit -m "Initial Flow Auto-Pipeline"
   git branch -M main
   git remote add origin https://github.com/<ชื่อผู้ใช้GitHubของคุณ>/flow-auto-pipeline.git
   git push -u origin main
   ```
   *(ไฟล์ `.gitignore` ถูกตั้งค่าไว้แล้วว่าจะไม่ส่ง `.env`, คุกกี้ล็อกอิน หรือไฟล์วิดีโอส่วนตัวขึ้น GitHub)*

---

## ขั้นตอนที่ 2: Deploy ขึ้น Render.com (ฟรี 100% ไม่ต้องใส่บัตรเครดิต)

1. เข้า https://render.com แล้วสมัครฟรีด้วยบัญชี **GitHub** (ไม่ต้องกรอกบัตรเครดิต)
2. กด **+ New** &rarr; เลือก **Blueprint** (หรือ **Web Service**)
   - **ถ้าใช้ Blueprint (เร็วที่สุด — อ่านค่าจาก `render.yaml` อัตโนมัติ):**
     1. เชื่อมกับ Repo `flow-auto-pipeline`
     2. Render จะถามค่า Environment Variables 2 ช่อง:
        - `HF_TOKEN` = วาง Hugging Face Write Token (`hf_...`)
        - `APP_ACCESS_PASSWORD` = ตั้งรหัสผ่านเข้าหน้าเว็บ (ป้องกันคนอื่นเข้ามาสั่งงาน)
     3. กด **Apply** &rarr; รอ Build ประมาณ 1–2 นาที ก็ได้ลิงก์ `https://flow-auto-pipeline-xxxx.onrender.com` ทันที!
   - **หรือถ้าเลือก Web Service แบบกำหนดเอง:**
     - **Runtime:** Python 3
     - **Build Command:** `pip install -r requirements-web.txt`
     - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
     - **Instance Type:** **Free** ($0/month)
     - **Environment Variables:**
       - `CLOUD_WEB_ONLY` = `true`
       - `HF_DATASET_REPO` = `chopperptp/flow-auto-pipeline-storage`
       - `HF_TOKEN` = `hf_...`
       - `APP_ACCESS_USER` = `admin`
       - `APP_ACCESS_PASSWORD` = `รหัสผ่านหน้าเว็บที่คุณตั้ง`

---

## ขั้นตอนที่ 3 (แนะนำ): ป้องกันเว็บหลับ (เข้าเว็บได้ไวตลอด 24 ชม.)

Render ฟรีจะพักเครื่องหลังไม่มีคนเข้า 15 นาที (พอเข้าใหม่จะตื่นใน ~40 วินาที) ถ้าอยากให้เว็บพร้อมเปิดทันที 24 ชม.:
1. สมัครฟรีที่ https://cron-job.org (ไม่ต้องใช้บัตร)
2. สร้างงานยิง HTTP GET ทุก **10 นาที** ไปที่:
   `https://<ลิงก์เว็บRenderของคุณ>.onrender.com/health`

---

## ขั้นตอนที่ 4: รันตัวเจนวิดีโอบนคอม Windows ให้เชื่อมกับเว็บ Render

1. ล็อกอินบัญชี Google Flow บนคอมของคุณให้เรียบร้อยก่อน (ทำครั้งเดียวต่อบัญชี):
   ```powershell
   python setup_profile.py profile_1
   ```
2. ดับเบิลคลิกไฟล์ **`run_cloud_worker.bat`** ในโฟลเดอร์ `flow-auto-pipeline`
   - ครั้งแรกมันจะถาม `HF_TOKEN`, `HF_DATASET_REPO`, URL เว็บ Render และรหัสผ่านเว็บ (บันทึกไว้ใน `.env.worker` อัตโนมัติ ครั้งต่อไปแค่ดับเบิลคลิกก็รันทันที!)
3. จากนี้ไปคุณสามารถ **เปิดมือถือเข้าเว็บ Render** เพื่อสร้างเรื่อง, อัปโหลดภาพตัวละคร, เขียนตอน และกดส่งคิวได้ตลอด 24 ชม. — พอเปิด `run_cloud_worker.bat` บนคอม คอมจะดึงคิวมาเจนคลิป Google Flow แล้วส่ง `.mp4` กลับขึ้นเว็บให้เปิดดูบนมือถือได้อัตโนมัติครับ!
