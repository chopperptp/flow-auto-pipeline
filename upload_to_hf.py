"""One-command uploader to deploy Flow Auto-Pipeline directly to a FREE Hugging Face Space
(No credit card required · 2 vCPU · 16 GB RAM · Private Space + Free Persistent Dataset).

Usage:
    python upload_to_hf.py
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

IGNORE_PATTERNS = [
    "__pycache__/**",
    "*.pyc",
    ".venv/**",
    "venv/**",
    ".env",
    "data/**",
    "pipeline.db*",
    "profiles/*/**",
    "projects/*/**",
    ".git/**",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy Flow Auto-Pipeline to Hugging Face Spaces.")
    parser.add_argument("--token", default="", help="Hugging Face Write token (or set HF_TOKEN env var)")
    parser.add_argument("--space-name", default="", help="Space name (default: flow-auto-pipeline)")
    parser.add_argument("--public", action="store_true", help="Create a public Space instead of private")
    parser.add_argument("--vnc-password", default="", help="Password for noVNC browser remote desktop")
    parser.add_argument("--app-password", default="", help="Optional Basic Auth password for Web UI")
    parser.add_argument("--non-interactive", action="store_true", help="Use flags/defaults without prompting")
    args = parser.parse_args()

    try:
        from huggingface_hub import HfApi
    except ImportError:
        print(
            "ยังไม่ได้ติดตั้ง huggingface-hub กรุณารันคำสั่งนี้ก่อน:\n"
            "  pip install huggingface-hub",
            file=sys.stderr,
        )
        sys.exit(1)

    print("============================================================")
    print("  Flow Auto-Pipeline -> Deploy ขึ้น Hugging Face Spaces ฟรี!")
    print("  (ไม่ต้องใช้บัตรเครดิต · RAM 16 GB · พร้อมระบบสำรองข้อมูลถาวร)")
    print("============================================================\n")

    token = (args.token or os.environ.get("HF_TOKEN", "")).strip()
    if not token:
        if args.non_interactive:
            print("ERROR: ต้องระบุ --token หรือ HF_TOKEN", file=sys.stderr)
            sys.exit(1)
        token = getpass.getpass("1) วาง Hugging Face Token (พิมพ์/วางแล้วกด Enter ได้เลย ตัวอักษรจะซ่อนไว้): ").strip()
    if not token:
        print("ยกเลิก: ไม่ได้ใส่ HF Token")
        sys.exit(1)

    api = HfApi(token=token)
    try:
        who = api.whoami()
        username = who["name"]
        print(f"   ✓ เข้าสู่ระบบสำเร็จในชื่อ: {username}")
    except Exception as exc:
        print(f"Token ไม่ถูกต้องหรือเชื่อมต่อไม่ได้: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.non_interactive:
        space_name = args.space_name.strip() or "flow-auto-pipeline"
        is_private = not args.public
        vnc_password = args.vnc_password.strip() or "flowpass123"
        app_password = args.app_password.strip()
    else:
        space_name = args.space_name.strip() or input("2) ตั้งชื่อ Space [flow-auto-pipeline]: ").strip() or "flow-auto-pipeline"
        private_ans = input("3) ตั้งเป็น Private Space (เข้าได้เฉพาะคุณ)? [Y/n]: ").strip().lower()
        is_private = private_ans != "n"
        vnc_password = args.vnc_password.strip() or input("4) ตั้งรหัสผ่านหน้าจอ Chrome (noVNC) [flowpass123]: ").strip() or "flowpass123"
        app_password = args.app_password.strip() or input("5) ตั้งรหัสผ่านเข้าหน้าเว็บ (เว้นว่างได้ถ้าใช้ Private Space): ").strip()

    space_repo = f"{username}/{space_name}"
    dataset_repo = f"{username}/{space_name}-storage"

    print(f"\n[1/4] สร้าง Private Dataset สำหรับเก็บข้อมูลถาวร: {dataset_repo} ...")
    api.create_repo(repo_id=dataset_repo, repo_type="dataset", private=True, exist_ok=True)

    print(f"[2/4] สร้าง Docker Space: {space_repo} (private={is_private}) ...")
    api.create_repo(
        repo_id=space_repo,
        repo_type="space",
        space_sdk="docker",
        private=is_private,
        exist_ok=True,
    )

    print("[3/4] ตั้งค่า Space Secrets (HF_TOKEN, HF_DATASET_REPO, VNC_PASSWORD) ...")
    api.add_space_secret(repo_id=space_repo, key="HF_TOKEN", value=token)
    api.add_space_secret(repo_id=space_repo, key="HF_DATASET_REPO", value=dataset_repo)
    api.add_space_secret(repo_id=space_repo, key="VNC_PASSWORD", value=vnc_password)
    api.add_space_secret(repo_id=space_repo, key="AUTO_START_WORKER", value="true")
    if app_password:
        api.add_space_secret(repo_id=space_repo, key="APP_ACCESS_PASSWORD", value=app_password)

    print("[4/4] กำลังอัปโหลดไฟล์โปรเจกต์ขึ้น Hugging Face Space ...")
    api.upload_folder(
        folder_path=str(BASE_DIR),
        repo_id=space_repo,
        repo_type="space",
        ignore_patterns=IGNORE_PATTERNS,
        commit_message="Deploy Flow Auto-Pipeline to Hugging Face Spaces",
    )

    space_url = f"https://huggingface.co/spaces/{space_repo}"
    direct_url = f"https://{username.lower().replace('_', '-')}-{space_name.lower().replace('_', '-')}.hf.space"
    print("\n============================================================")
    print("  อัปโหลดสำเร็จ! Hugging Face กำลัง Build Docker (ใช้เวลา ~3-5 นาที)")
    print(f"  หน้าควบคุม Space : {space_url}")
    print(f"  URL เว็บไซต์ตรง   : {direct_url}")
    print(f"  คลังสำรองข้อมูล   : https://huggingface.co/datasets/{dataset_repo}")
    print("============================================================")


if __name__ == "__main__":
    main()
