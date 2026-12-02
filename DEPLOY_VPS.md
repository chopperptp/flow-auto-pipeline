# คู่มือติดตั้ง Flow Auto-Pipeline บน Cloud VPS (เปิดใช้งาน 24 ชม. แม้ปิดคอม)

คู่มือนี้อธิบายวิธีนำ **Flow Auto-Pipeline** ขึ้น Linux VPS ด้วย **Docker + noVNC + Cloudflare Tunnel** เพื่อให้:
- เข้าหน้า Web UI จากมือถือหรือคอมเครื่องไหนก็ได้ตลอด 24 ชม. ผ่านโดเมนของคุณ (HTTPS ฟรี)
- รัน Playwright + Chrome เจนวิดีโอ Google Flow ตามคิวอัตโนมัติตลอด 24 ชม. แม้ปิดคอมพิวเตอร์ของคุณ
- มีหน้าจอจำลอง **noVNC** ให้กดเปิดดูหน้าต่าง Chrome เพื่อล็อกอิน Google Flow บนเซิร์ฟเวอร์ผ่านเบราว์เซอร์ได้ทันที
- เก็บฐานข้อมูล (`data/pipeline.db`), โปรไฟล์ล็อกอิน (`profiles/`), และไฟล์วิดีโอ (`projects/`) ไว้อย่างถาวรแม้รีสตาร์ตหรืออัปเดตโค้ด

---

## สเปก VPS ที่แนะนำ
- **ระบบปฏิบัติการ:** Ubuntu 22.04 / 24.04 หรือ Debian 12 (รองรับทั้ง `amd64` และ `arm64`)
- **RAM:** อย่างน้อย **2 GB** (แนะนำ 4 GB ขึ้นไปสำหรับเปิด Chromium ลื่นๆ)
- **พื้นที่ดิสก์:** 20 GB ขึ้นไป (สำหรับเก็บคลิป `.mp4`)
- **ผู้ให้บริการแนะนำ:**
  - **ฟรีตลอดชีพ:** Oracle Cloud Always Free (ARM 4 vCPU / RAM 24 GB)
  - **ราคาประหยัด:** Hetzner, Vultr, DigitalOcean หรือ VPS ไทย (~150–250 บาท/เดือน)

---

## ขั้นตอนที่ 1: ติดตั้ง Docker บน VPS

SSH เข้าไปยังเครื่อง VPS ของคุณ แล้วรันคำสั่งติดตั้ง Docker:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker
docker --version
docker compose version
```

---

## ขั้นตอนที่ 2: นำโปรเจกต์ `flow-auto-pipeline` ขึ้น VPS

เลือกวิธีใดวิธีหนึ่ง:
- **ผ่าน Git (แนะนำ):** อัปโหลดโฟลเดอร์ `flow-auto-pipeline` ขึ้น GitHub แบบ Private Repository แล้ว `git clone` บน VPS
- **หรือส่งตรงจากเครื่อง Windows ด้วย SCP (รันใน PowerShell บนเครื่องคุณ):**
  ```powershell
  scp -r "c:\Users\NITRO\Desktop\program create video\flow-auto-pipeline" root@<VPS-IP>:/opt/flow-auto-pipeline
  ```

---

## ขั้นตอนที่ 3: สร้าง Cloudflare Tunnel Token (สำหรับโดเมน 24 ชม.)

1. เข้า **Cloudflare Dashboard** &rarr; เมนูซ้ายเลือก **Zero Trust**
2. ไปที่ **Networks &rarr; Tunnels &rarr; Create a tunnel**
3. เลือก **Cloudflared** &rarr; ตั้งชื่อ เช่น `flow-vps` &rarr; กด **Save tunnel**
4. ในหน้า Install connector ให้เลือก **Docker** แล้วคัดลอกเฉพาะรหัส Token ยาวๆ หลัง `--token ` (ขึ้นต้นด้วย `eyJhI...`) เก็บไว้
5. กด **Next** ไปหน้า **Public Hostnames** แล้วเพิ่ม 2 รายการนี้:

| Subdomain | Domain | Service Type | URL | หน้าที่ |
| :--- | :--- | :--- | :--- | :--- |
| `flow` | `yourdomain.com` | `HTTP` | `flow-pipeline:8000` | หน้า Web UI หลัก |
| `vnc-flow` | `yourdomain.com` | `HTTP` | `flow-pipeline:6080` | หน้าจอ noVNC สำหรับล็อกอิน Google Flow |

> **สำคัญมาก (ด้านความปลอดภัย):**
> ไปที่ **Zero Trust &rarr; Access &rarr; Applications &rarr; Add an application &rarr; Self-hosted** แล้วสร้างการป้องกันด้วย **Email OTP (อนุญาตเฉพาะอีเมลของคุณคนเดียว)** ให้กับทั้ง `flow.yourdomain.com` และ `vnc-flow.yourdomain.com` เพื่อไม่ให้คนอื่นเข้าใช้งานระบบของคุณได้ครับ

---

## ขั้นตอนที่ 4: ตั้งค่าและรันระบบแบบคำสั่งเดียว (`deploy.sh`)

บนเครื่อง VPS เข้าไปในโฟลเดอร์โปรเจกต์แล้วรันคำสั่งเดียวจบ (สคริปต์จะติดตั้ง Docker ให้อัตโนมัติ, ถามรหัสผ่านหน้าเว็บ/noVNC และ Token ของ Cloudflare Tunnel แล้วเปิดคอนเทนเนอร์ให้ทันที):

```bash
cd /opt/flow-auto-pipeline
sed -i 's/\r$//' deploy.sh
bash deploy.sh
```

*(หรือหากต้องการตั้งค่า `.env` เองแบบ Manual: `cp .env.example .env && nano .env` แล้วรัน `docker compose --profile tunnel up -d --build`)*

ตรวจสอบสถานะว่าทำงานครบทั้ง 2 คอนเทนเนอร์:
```bash
docker compose --profile tunnel ps
docker logs -f flow-auto-pipeline
```
*(กด `Ctrl+C` เพื่อออกจากหน้าดู log — ระบบจะยังทำงานเบื้องหลังต่อ 24 ชม.)*

---

## ขั้นตอนที่ 5: ล็อกอินบัญชี Google Flow บน VPS ครั้งแรก (ผ่าน noVNC)

1. เปิดเว็บหลักของคุณที่ `https://flow.yourdomain.com` (แท็บที่ 1)
2. เปิดหน้าจอจำลอง noVNC ที่ `https://vnc-flow.yourdomain.com/vnc.html` (แท็บที่ 2) แล้วกด **Connect** พร้อมกรอก `VNC_PASSWORD` ที่ตั้งไว้
3. กลับมาแท็บที่ 1 &rarr; กดปุ่ม **`ล็อกอิน`** บนการ์ด `profile_1` (หรือกด `+ เพิ่มบัญชีใหม่`)
4. สลับไปแท็บที่ 2 (noVNC) &rarr; จะเห็นหน้าต่าง **Chromium** เปิดหน้า Google Flow ขึ้นมา ให้พิมพ์อีเมล/รหัสผ่าน Google ของคุณจนเข้าหน้า Google Flow ได้สำเร็จ
5. ปิดหน้าต่าง Chromium ใน noVNC &rarr; เซสชันจะถูกบันทึกถาวรใน `/opt/flow-auto-pipeline/profiles/profile_1`
6. กลับมาแท็บที่ 1 กด **`ซิงก์เครดิตจริง`** &rarr; พร้อมใช้งาน 24 ชม. ทันทีครับ!

---

## คำสั่งดูแลระบบที่ใช้บ่อย

```bash
# ดู log การทำงานของระบบ
docker logs -f flow-auto-pipeline

# รีสตาร์ตระบบ
docker compose --profile tunnel restart

# อัปเดตโค้ดใหม่โดยไม่ลบข้อมูล/วิดีโอ/เซสชันล็อกอิน
docker compose --profile tunnel up -d --build

# หยุดระบบ
docker compose --profile tunnel down
```
