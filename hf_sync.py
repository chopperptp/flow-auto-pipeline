"""Free persistent cloud storage sync for Hugging Face Spaces (and ephemeral containers).

Uses a Private Hugging Face Dataset repository (100% free, no credit card required)
to persist:
- SQLite database (pipeline.db) via safe online backup
- Persistent Chrome login profiles (profiles.tar.gz, excluding bloated browser caches)
- Story character images & rendered MP4 videos (projects/)

Configure via environment variables (Hugging Face Space Secrets):
    HF_TOKEN         = hf_xxxxxxxxxxxxxxxxxxxxxxxxx (Write access token)
    HF_DATASET_REPO  = your-username/flow-pipeline-storage

CLI Usage:
    python hf_sync.py restore
    python hf_sync.py backup
"""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import Any

import database as db

_sync_lock = threading.Lock()
_pending_backup = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [hf-sync] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("hf-sync")

# Skip heavy/ephemeral Chromium cache folders so profile backups stay small & fast
# while preserving all Google login cookies, Local Storage, and IndexedDB sessions.
EXCLUDED_PROFILE_DIRS = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "ShaderCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "Crashpad",
    "BrowserMetrics",
    "OptimizationGuidePredictionModels",
    "Safe Browsing",
    "component_crx_cache",
    "extensions_crx_cache",
}


def get_hf_config() -> tuple[str, str]:
    """Return (hf_token, hf_dataset_repo) from environment variables."""
    token = os.environ.get("HF_TOKEN", "").strip()
    repo = os.environ.get("HF_DATASET_REPO", "").strip()
    return token, repo


def is_hf_sync_enabled() -> bool:
    """Return True when both HF_TOKEN and HF_DATASET_REPO are configured."""
    token, repo = get_hf_config()
    return bool(token and repo)


def _archive_profiles(profiles_dir: Path, dest_tar: Path) -> bool:
    """Pack ./profiles/ into a compact .tar.gz archive excluding browser caches."""
    if not profiles_dir.exists():
        return False
    added_any = False
    with tarfile.open(dest_tar, "w:gz") as tar:
        for root, dirs, files in os.walk(profiles_dir):
            # Prune excluded cache directories in-place
            dirs[:] = [d for d in dirs if d not in EXCLUDED_PROFILE_DIRS]
            root_path = Path(root)
            for fname in files:
                if fname.startswith("Singleton") or fname.endswith(".tmp") or fname.endswith(".lock"):
                    continue
                fpath = root_path / fname
                rel = fpath.relative_to(profiles_dir).as_posix()
                try:
                    tar.add(fpath, arcname=rel)
                    added_any = True
                except OSError:
                    # Skip locked files if Chromium is currently open
                    continue
    return added_any


def _extract_profiles(src_tar: Path, profiles_dir: Path) -> None:
    """Safely extract profiles.tar.gz into ./profiles/."""
    profiles_dir.mkdir(parents=True, exist_ok=True)
    base_resolved = profiles_dir.resolve()
    with tarfile.open(src_tar, "r:gz") as tar:
        for member in tar.getmembers():
            target = (profiles_dir / member.name).resolve()
            try:
                target.relative_to(base_resolved)
            except ValueError:
                continue
            tar.extract(member, path=profiles_dir)


def _safe_sqlite_snapshot(db_path: Path, dest_db: Path) -> bool:
    """Create a consistent SQLite snapshot (flushing WAL cleanly)."""
    if not db_path.is_file():
        return False
    src = sqlite3.connect(db_path, timeout=30.0)
    dst = sqlite3.connect(dest_db)
    try:
        src.backup(dst)
        return True
    finally:
        dst.close()
        src.close()


def restore_from_hf(include_profiles: bool = True) -> dict[str, Any]:
    """Restore pipeline.db, projects/, and optionally Chrome profiles from Private HF Dataset."""
    token, repo_id = get_hf_config()
    if not token or not repo_id:
        return {"enabled": False, "restored": False, "message": "HF_TOKEN / HF_DATASET_REPO not set"}

    from huggingface_hub import HfApi, snapshot_download

    with _sync_lock:
        api = HfApi(token=token)
        api.create_repo(repo_id=repo_id, repo_type="dataset", private=True, exist_ok=True)

        logger.info("Restoring persistent state from Hugging Face Dataset '%s'...", repo_id)
        with tempfile.TemporaryDirectory() as tmp:
            local_dl = Path(
                snapshot_download(
                    repo_id=repo_id,
                    repo_type="dataset",
                    token=token,
                    local_dir=tmp,
                )
            )

            restored_items: list[str] = []

            # 1. Restore SQLite database
            db_src = local_dl / "pipeline.db"
            if db_src.is_file():
                db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
                for suffix in ("-wal", "-shm"):
                    stale = Path(f"{db.DB_PATH}{suffix}")
                    if stale.exists():
                        stale.unlink()
                db.DB_PATH.write_bytes(db_src.read_bytes())
                restored_items.append("pipeline.db")

            # 2. Restore Chrome profiles archive (skipped in Hybrid PC-worker / Render web-only mode)
            if include_profiles:
                tar_src = local_dl / "profiles.tar.gz"
                if tar_src.is_file():
                    _extract_profiles(tar_src, db.PROFILES_DIR)
                    restored_items.append("profiles/")

            # 3. Restore projects/ (character images + rendered .mp4 clips)
            proj_src = local_dl / "projects"
            if proj_src.is_dir():
                import shutil

                shutil.copytree(proj_src, db.PROJECTS_DIR, dirs_exist_ok=True)
                restored_items.append("projects/")

        logger.info("Restore finished: %s", restored_items or "empty dataset (fresh start)")
        return {
            "enabled": True,
            "restored": True,
            "items": restored_items,
            "repo_id": repo_id,
            "message": f"ดึงข้อมูลล่าสุดจาก Cloud ({repo_id}) เรียบร้อยแล้ว",
        }


def backup_to_hf(include_profiles: bool = True) -> dict[str, Any]:
    """Back up pipeline.db, projects/, and optionally Chrome profiles to Private HF Dataset."""
    token, repo_id = get_hf_config()
    if not token or not repo_id:
        return {"enabled": False, "backed_up": False, "message": "ยังไม่ได้ตั้งค่า HF_TOKEN และ HF_DATASET_REPO"}

    from huggingface_hub import HfApi

    with _sync_lock:
        api = HfApi(token=token)
        api.create_repo(repo_id=repo_id, repo_type="dataset", private=True, exist_ok=True)

        uploaded: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Safe SQLite backup
            snap_db = tmp_path / "pipeline.db"
            if _safe_sqlite_snapshot(db.DB_PATH, snap_db):
                api.upload_file(
                    path_or_fileobj=str(snap_db),
                    path_in_repo="pipeline.db",
                    repo_id=repo_id,
                    repo_type="dataset",
                    commit_message="Sync pipeline.db",
                )
                uploaded.append("pipeline.db")

            # 2. Compact Chrome profiles archive (optional)
            if include_profiles:
                tar_path = tmp_path / "profiles.tar.gz"
                if _archive_profiles(db.PROFILES_DIR, tar_path):
                    api.upload_file(
                        path_or_fileobj=str(tar_path),
                        path_in_repo="profiles.tar.gz",
                        repo_id=repo_id,
                        repo_type="dataset",
                        commit_message="Sync Chrome profiles",
                    )
                    uploaded.append("profiles.tar.gz")

        # 3. Projects folder (character reference sheets + MP4 outputs)
        if db.PROJECTS_DIR.is_dir():
            has_files = any(p.is_file() and p.name != ".gitkeep" for p in db.PROJECTS_DIR.rglob("*"))
            if has_files:
                api.upload_folder(
                    folder_path=str(db.PROJECTS_DIR),
                    path_in_repo="projects",
                    repo_id=repo_id,
                    repo_type="dataset",
                    commit_message="Sync projects assets",
                )
                uploaded.append("projects/")

        logger.info("Backed up to '%s': %s", repo_id, uploaded)
        return {
            "enabled": True,
            "backed_up": True,
            "repo_id": repo_id,
            "items": uploaded,
            "message": f"สำรองข้อมูลขึ้น Cloud ({repo_id}) เรียบร้อยแล้ว",
        }


def schedule_background_backup(include_profiles: bool = False) -> None:
    """Trigger an asynchronous background cloud backup without blocking HTTP requests."""
    global _pending_backup
    if not is_hf_sync_enabled() or _pending_backup:
        return
    _pending_backup = True

    def _run() -> None:
        global _pending_backup
        try:
            backup_to_hf(include_profiles=include_profiles)
        except Exception as exc:
            logger.warning("Background cloud backup failed: %s", exc)
        finally:
            _pending_backup = False

    threading.Thread(target=_run, daemon=True).start()


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "backup"
    if action == "restore":
        res = restore_from_hf()
    elif action == "backup":
        res = backup_to_hf()
    else:
        print("Usage: python hf_sync.py [restore|backup]", file=sys.stderr)
        sys.exit(2)
    print(res)


if __name__ == "__main__":
    main()
