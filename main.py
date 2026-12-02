"""FastAPI Web UI and REST API for Flow Auto-Pipeline."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

import database as db
import hf_sync

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
WORKER_SCRIPT = BASE_DIR / "worker.py"
SETUP_PROFILE_SCRIPT = BASE_DIR / "setup_profile.py"
NOVNC_DIR = Path("/usr/share/novnc")
CLOUD_WEB_ONLY = os.environ.get("CLOUD_WEB_ONLY", "false").strip().lower() == "true"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

# Track an in-app worker subprocess if launched via Web UI / API
_worker_process: subprocess.Popen[Any] | None = None


def _is_managed_worker_running() -> bool:
    global _worker_process
    return _worker_process is not None and _worker_process.poll() is None


def start_worker_subprocess(dry_run: bool = False) -> dict[str, Any]:
    """Launch worker.py as a background process if not already running."""
    global _worker_process
    if _is_managed_worker_running():
        return {"started": False, "running": True, "pid": _worker_process.pid, "message": "Worker is already running."}

    cmd = [sys.executable, str(WORKER_SCRIPT)]
    if dry_run:
        cmd.append("--dry-run")

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    _worker_process = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        creationflags=creationflags,
    )
    db.set_worker_state(status="running", message=f"Worker started (PID {_worker_process.pid})")
    return {"started": True, "running": True, "pid": _worker_process.pid, "message": "Worker started."}


def stop_worker_subprocess() -> dict[str, Any]:
    """Stop the managed worker.py subprocess if running."""
    global _worker_process
    if not _is_managed_worker_running():
        _worker_process = None
        db.set_worker_state(status="stopped", message="Worker stopped")
        return {"stopped": False, "running": False, "message": "No managed worker process was running."}

    assert _worker_process is not None
    pid = _worker_process.pid
    _worker_process.terminate()
    try:
        _worker_process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _worker_process.kill()
    _worker_process = None
    db.set_worker_state(status="stopped", message=f"Worker stopped (PID {pid})")
    return {"stopped": True, "running": False, "message": f"Stopped worker process {pid}."}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if hf_sync.is_hf_sync_enabled():
        try:
            await asyncio.to_thread(hf_sync.restore_from_hf, not CLOUD_WEB_ONLY)
        except Exception as exc:
            print(f"[startup] Cloud restore skipped: {exc}")
    db.init_db()
    yield
    if _is_managed_worker_running():
        stop_worker_subprocess()
    if hf_sync.is_hf_sync_enabled():
        try:
            await asyncio.to_thread(hf_sync.backup_to_hf, not CLOUD_WEB_ONLY)
        except Exception:
            pass


app = FastAPI(title="Flow Auto-Pipeline", version="1.0.0", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

APP_ACCESS_USER = os.environ.get("APP_ACCESS_USER", "admin")
APP_ACCESS_PASSWORD = os.environ.get("APP_ACCESS_PASSWORD", "").strip()


@app.middleware("http")
async def auth_and_auto_cloud_sync(request: Request, call_next):
    """Protect Web UI & API with optional Basic Auth, and auto-sync mutations to Cloud."""
    if APP_ACCESS_PASSWORD and request.url.path != "/health":
        auth_header = request.headers.get("Authorization", "")
        authorized = False
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
                username, _, password = decoded.partition(":")
                authorized = secrets.compare_digest(username, APP_ACCESS_USER) and secrets.compare_digest(
                    password, APP_ACCESS_PASSWORD
                )
            except Exception:
                authorized = False
        if not authorized:
            return Response(
                content="Authentication required",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Flow Auto-Pipeline"'},
            )

    response = await call_next(request)

    if (
        hf_sync.is_hf_sync_enabled()
        and request.method in ("POST", "PATCH", "PUT", "DELETE")
        and response.status_code < 400
        and request.url.path.startswith("/api/")
        and not request.url.path.startswith("/api/cloud/")
        and not request.url.path.startswith("/api/worker/")
    ):
        hf_sync.schedule_background_backup(include_profiles=not CLOUD_WEB_ONLY)

    return response


@app.get("/health")
async def health_check():
    """Lightweight health check endpoint for Docker, Render, and uptime pings."""
    return {
        "status": "ok",
        "worker": db.get_worker_state()["status"],
        "cloud_sync": hf_sync.is_hf_sync_enabled(),
        "cloud_web_only": CLOUD_WEB_ONLY,
    }


@app.post("/api/cloud/backup")
async def api_cloud_backup():
    """Trigger immediate backup of SQLite and projects/ to Private HF Dataset."""
    if not hf_sync.is_hf_sync_enabled():
        raise HTTPException(
            status_code=400,
            detail="ยังไม่ได้ตั้งค่า HF_TOKEN และ HF_DATASET_REPO สำหรับสำรองข้อมูลขึ้น Cloud",
        )
    try:
        result = await asyncio.to_thread(hf_sync.backup_to_hf, not CLOUD_WEB_ONLY)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"สำรองข้อมูลไม่สำเร็จ: {exc}") from exc


@app.post("/api/cloud/restore")
async def api_cloud_restore():
    """Pull latest DB and rendered MP4 clips from Private HF Dataset into this web instance."""
    if not hf_sync.is_hf_sync_enabled():
        raise HTTPException(
            status_code=400,
            detail="ยังไม่ได้ตั้งค่า HF_TOKEN และ HF_DATASET_REPO สำหรับดึงข้อมูลจาก Cloud",
        )
    try:
        result = await asyncio.to_thread(hf_sync.restore_from_hf, not CLOUD_WEB_ONLY)
        db.init_db()
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ดึงข้อมูลไม่สำเร็จ: {exc}") from exc


# ---------------------------------------------------------------------------
# Built-in Single-Port noVNC Gateway (for Hugging Face Spaces / Docker VPS)
# Exposes /vnc/vnc.html and WebSocket /vnc/websockify -> 127.0.0.1:5900 (x11vnc)
# ---------------------------------------------------------------------------

@app.websocket("/vnc/websockify")
async def vnc_websockify_proxy(websocket: WebSocket):
    """Bridge noVNC WebSocket frames directly to local x11vnc TCP port 5900."""
    # Optional Basic Auth check on WebSocket handshake
    if APP_ACCESS_PASSWORD:
        auth_header = websocket.headers.get("authorization", "")
        ok = False
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
                u, _, p = decoded.partition(":")
                ok = secrets.compare_digest(u, APP_ACCESS_USER) and secrets.compare_digest(
                    p, APP_ACCESS_PASSWORD
                )
            except Exception:
                ok = False
        if not ok:
            await websocket.close(code=1008)
            return

    requested = websocket.headers.get("sec-websocket-protocol", "")
    subprotocol = "binary" if "binary" in requested else None
    await websocket.accept(subprotocol=subprotocol)

    vnc_port = int(os.environ.get("VNC_PORT", "5900"))
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", vnc_port)
    except Exception:
        await websocket.close(code=1011)
        return

    async def tcp_to_ws():
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await websocket.send_bytes(data)
        except Exception:
            pass

    async def ws_to_tcp():
        try:
            while True:
                data = await websocket.receive_bytes()
                writer.write(data)
                await writer.drain()
        except (WebSocketDisconnect, Exception):
            pass

    t1 = asyncio.create_task(tcp_to_ws())
    t2 = asyncio.create_task(ws_to_tcp())
    try:
        await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        t1.cancel()
        t2.cancel()
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/vnc/{file_path:path}")
async def serve_novnc_files(file_path: str):
    """Serve static noVNC web client files on the same port as FastAPI."""
    if not NOVNC_DIR.is_dir():
        raise HTTPException(status_code=404, detail="noVNC ใช้ได้เฉพาะเมื่อรันใน Docker / Hugging Face Spaces")
    rel = file_path.strip("/") or "vnc.html"
    candidate = (NOVNC_DIR / rel).resolve()
    try:
        candidate.relative_to(NOVNC_DIR.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Forbidden") from exc
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(candidate)


# ---------------------------------------------------------------------------
# Pydantic Request Schemas
# ---------------------------------------------------------------------------

class StoryCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    synopsis: str = ""
    aspect_ratio: str = "16:9"
    visual_style_prompt: str = ""


class StoryUpdateRequest(BaseModel):
    title: str | None = None
    synopsis: str | None = None
    aspect_ratio: str | None = None
    visual_style_prompt: str | None = None


class EpisodeCreateRequest(BaseModel):
    title: str = ""
    episode_number: int | None = None
    script_text: str = ""
    model_name: str | None = None


class SceneCreateRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    model_name: str | None = None
    scene_number: int | None = None


class SceneUpdateRequest(BaseModel):
    prompt: str | None = None
    model_name: str | None = None
    scene_number: int | None = None
    status: str | None = None


class ScriptImportRequest(BaseModel):
    script_text: str = Field(..., min_length=1)
    model_name: str | None = None


class ProfileCreateRequest(BaseModel):
    profile_name: str = ""
    daily_limit: int | None = None
    launch_login: bool = False


class ProfileUpdateRequest(BaseModel):
    is_active: bool | None = None
    credits_remaining: int | None = None
    daily_limit: int | None = None
    reset_cycle: bool = False


class WorkerStartRequest(BaseModel):
    dry_run: bool = False


# ---------------------------------------------------------------------------
# Media Route (serves uploaded character images and rendered .mp4 clips safely)
# ---------------------------------------------------------------------------

@app.get("/media/{file_path:path}")
async def serve_media(file_path: str):
    """Serve files stored under ./projects/ safely for UI previews and downloads."""
    candidate = (BASE_DIR / file_path).resolve()
    projects_root = db.PROJECTS_DIR.resolve()
    try:
        candidate.relative_to(projects_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access restricted to project files.") from exc

    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(candidate)


# ---------------------------------------------------------------------------
# Web UI HTML Routes
# ---------------------------------------------------------------------------

def _base_ui_context() -> dict[str, Any]:
    return {
        "worker_managed_running": _is_managed_worker_running(),
        "novnc_available": NOVNC_DIR.is_dir(),
        "cloud_sync_enabled": hf_sync.is_hf_sync_enabled(),
        "cloud_web_only": CLOUD_WEB_ONLY,
    }


@app.get("/", response_class=HTMLResponse)
async def home_page(request: Request):
    stories = db.list_stories()
    quota = db.get_quota_summary()
    models = db.get_models_config()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            **_base_ui_context(),
            "stories": stories,
            "quota": quota,
            "models": models,
            "next_profile_name": db.get_next_profile_name(),
        },
    )


@app.get("/stories/{story_slug}", response_class=HTMLResponse)
async def story_page(request: Request, story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found.")
    characters = db.list_characters(story["id"])
    episodes = db.list_episodes(story["id"])
    quota = db.get_quota_summary()
    models = db.get_models_config()
    default_model = db.get_default_model()
    return templates.TemplateResponse(
        request=request,
        name="story.html",
        context={
            **_base_ui_context(),
            "story": story,
            "characters": characters,
            "episodes": episodes,
            "quota": quota,
            "models": models,
            "default_model": default_model,
        },
    )


@app.get("/stories/{story_slug}/episodes/{episode_id}", response_class=HTMLResponse)
async def episode_page(request: Request, story_slug: str, episode_id: int):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found.")
    episode = db.get_episode(episode_id)
    if not episode or episode["story_id"] != story["id"]:
        raise HTTPException(status_code=404, detail="Episode not found.")
    characters = db.list_characters(story["id"])
    scenes = db.list_scenes(episode_id)
    preflight = db.run_episode_preflight(episode_id)
    quota = preflight["quota"]
    models = db.get_models_config()
    default_model = db.get_default_model()
    return templates.TemplateResponse(
        request=request,
        name="episode.html",
        context={
            **_base_ui_context(),
            "story": story,
            "episode": episode,
            "characters": characters,
            "scenes": scenes,
            "preflight": preflight,
            "quota": quota,
            "models": models,
            "default_model": default_model,
        },
    )


# ---------------------------------------------------------------------------
# REST API: Stories
# ---------------------------------------------------------------------------

@app.get("/api/stories")
async def api_list_stories():
    return {"stories": db.list_stories()}


@app.post("/api/stories/sync")
async def api_sync_stories():
    added = db.sync_stories_from_folders()
    return {"added": added, "stories": db.list_stories()}


@app.post("/api/stories")
async def api_create_story(payload: StoryCreateRequest):
    try:
        story = db.create_story(
            title=payload.title,
            synopsis=payload.synopsis,
            aspect_ratio=payload.aspect_ratio,
            visual_style_prompt=payload.visual_style_prompt,
        )
        return JSONResponse(status_code=201, content={"story": story})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/stories/{story_slug}")
async def api_get_story(story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found.")
    return {
        "story": story,
        "characters": db.list_characters(story["id"]),
        "episodes": db.list_episodes(story["id"]),
    }


@app.patch("/api/stories/{story_slug}")
async def api_update_story(story_slug: str, payload: StoryUpdateRequest):
    updated = db.update_story(
        story_slug=story_slug,
        title=payload.title,
        synopsis=payload.synopsis,
        aspect_ratio=payload.aspect_ratio,
        visual_style_prompt=payload.visual_style_prompt,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Story not found.")
    return {"story": updated}


@app.delete("/api/stories/{story_slug}")
async def api_delete_story(story_slug: str):
    if not db.delete_story(story_slug):
        raise HTTPException(status_code=404, detail="Story not found.")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# REST API: Character Vault
# ---------------------------------------------------------------------------

@app.post("/api/stories/{story_slug}/characters")
async def api_add_character(
    story_slug: str,
    name: str = Form(...),
    trigger_tag: str = Form(...),
    appearance_notes: str = Form(""),
    image: UploadFile = File(...),
):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found.")

    try:
        norm_tag = db.normalize_tag(trigger_tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ext = Path(image.filename or "ref.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported image type '{ext}'. Use .png, .jpg, .jpeg, or .webp.",
        )

    dirs = db.ensure_story_dirs(story_slug)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", norm_tag.lstrip("@"))
    dest_path = dirs["characters"] / f"{safe_stem}{ext}"

    # Save uploaded reference image cleanly
    with dest_path.open("wb") as out_fh:
        shutil.copyfileobj(image.file, out_fh)

    rel_path = db.to_relative_path(dest_path)
    try:
        character = db.create_character(
            story_id=story["id"],
            name=name,
            trigger_tag=norm_tag,
            image_path=rel_path,
            appearance_notes=appearance_notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(status_code=201, content={"character": character})


@app.delete("/api/characters/{character_id}")
async def api_delete_character(character_id: int):
    if not db.delete_character(character_id):
        raise HTTPException(status_code=404, detail="Character not found.")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# REST API: Episodes, Scenes, Pre-flight & Approval
# ---------------------------------------------------------------------------

@app.post("/api/stories/{story_slug}/episodes")
async def api_create_episode(story_slug: str, payload: EpisodeCreateRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found.")
    try:
        episode = db.create_episode(
            story_id=story["id"],
            title=payload.title,
            episode_number=payload.episode_number,
        )
        imported_scenes = []
        if payload.script_text.strip():
            imported_scenes = db.import_scenes_from_script(
                episode_id=episode["id"],
                script_text=payload.script_text,
                model_name=payload.model_name,
            )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return JSONResponse(
        status_code=201,
        content={"episode": episode, "imported_scenes": imported_scenes},
    )


@app.delete("/api/episodes/{episode_id}")
async def api_delete_episode(episode_id: int):
    if not db.delete_episode(episode_id):
        raise HTTPException(status_code=404, detail="Episode not found.")
    return {"deleted": True}


@app.post("/api/episodes/{episode_id}/scenes")
async def api_create_scene(episode_id: int, payload: SceneCreateRequest):
    if not db.get_episode(episode_id):
        raise HTTPException(status_code=404, detail="Episode not found.")
    try:
        scene = db.create_scene(
            episode_id=episode_id,
            prompt=payload.prompt,
            model_name=payload.model_name,
            scene_number=payload.scene_number,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(status_code=201, content={"scene": scene})


@app.post("/api/episodes/{episode_id}/import-script")
async def api_import_script(episode_id: int, payload: ScriptImportRequest):
    if not db.get_episode(episode_id):
        raise HTTPException(status_code=404, detail="Episode not found.")
    scenes = db.import_scenes_from_script(
        episode_id=episode_id,
        script_text=payload.script_text,
        model_name=payload.model_name,
    )
    return {"imported_count": len(scenes), "scenes": scenes}


@app.patch("/api/scenes/{scene_id}")
async def api_update_scene(scene_id: int, payload: SceneUpdateRequest):
    scene = db.update_scene(
        scene_id=scene_id,
        prompt=payload.prompt,
        model_name=payload.model_name,
        scene_number=payload.scene_number,
        status=payload.status,
    )
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    return {"scene": scene}


@app.post("/api/scenes/{scene_id}/retry")
async def api_retry_scene(scene_id: int):
    scene = db.update_scene_status(scene_id=scene_id, status="queued", error_message=None)
    if not scene:
        raise HTTPException(status_code=404, detail="Scene not found.")
    return {"scene": scene}


@app.delete("/api/scenes/{scene_id}")
async def api_delete_scene(scene_id: int):
    if not db.delete_scene(scene_id):
        raise HTTPException(status_code=404, detail="Scene not found.")
    return {"deleted": True}


@app.get("/api/episodes/{episode_id}/preflight")
async def api_episode_preflight(episode_id: int):
    try:
        report = db.run_episode_preflight(episode_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return report


@app.post("/api/episodes/{episode_id}/approve")
async def api_approve_episode(episode_id: int):
    try:
        report = db.approve_episode_to_queue(episode_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return report


# ---------------------------------------------------------------------------
# REST API: Multi-Account Profiles, Quota & Worker Control
# ---------------------------------------------------------------------------

@app.get("/api/quota")
async def api_get_quota():
    summary = db.get_quota_summary()
    summary["worker_managed_running"] = _is_managed_worker_running()
    return summary


@app.get("/api/profiles")
async def api_list_profiles():
    return {"profiles": db.refresh_profile_quotas()}


def launch_profile_login_browser(profile_name: str) -> int:
    """Spawn setup_profile.py --wait-close in the background so the user can log into Google Flow."""
    cmd = [sys.executable, str(SETUP_PROFILE_SCRIPT), profile_name, "--wait-close"]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    return proc.pid


@app.post("/api/profiles")
async def api_create_profile(payload: ProfileCreateRequest):
    try:
        profile = db.create_profile(
            profile_name=payload.profile_name,
            daily_limit=payload.daily_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    login_pid = None
    if payload.launch_login and not CLOUD_WEB_ONLY:
        login_pid = launch_profile_login_browser(profile["profile_name"])

    return JSONResponse(
        status_code=201,
        content={"profile": profile, "login_pid": login_pid},
    )


@app.post("/api/profiles/{profile_id}/login")
async def api_login_profile(profile_id: int):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud (Render): กรุณารัน python setup_profile.py บนเครื่องคอม Windows ของคุณเพื่อล็อกอิน Google Flow",
        )
    profile = db.get_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    pid = launch_profile_login_browser(profile["profile_name"])
    return {
        "launched": True,
        "pid": pid,
        "profile_name": profile["profile_name"],
        "message": f"กำลังเปิดหน้าต่าง Chrome สำหรับ {profile['profile_name']} กรุณาล็อกอิน Google Flow แล้วปิดหน้าต่างเมื่อเสร็จ",
    }


@app.patch("/api/profiles/{profile_id}")
async def api_update_profile(profile_id: int, payload: ProfileUpdateRequest):
    profile = db.update_profile(
        profile_id=profile_id,
        is_active=payload.is_active,
        credits_remaining=payload.credits_remaining,
        daily_limit=payload.daily_limit,
        reset_cycle=payload.reset_cycle,
    )
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    return {"profile": profile}


def _run_sync_credits_subprocess(profile_name: str, headed: bool = False) -> dict[str, Any]:
    cmd = [sys.executable, str(WORKER_SCRIPT), "--sync-credits", profile_name]
    if headed:
        cmd.append("--headed")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        cmd,
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    stdout = (proc.stdout or "").strip()
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return {
        "ok": False,
        "error": (proc.stderr or stdout or "ไม่สามารถดึงข้อมูลเครดิตจาก Google Flow ได้").strip()[-400:],
    }


@app.post("/api/profiles/{profile_id}/sync-credits")
async def api_sync_profile_credits(profile_id: int, headed: bool = False):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud (Render): กรุณารัน python worker.py --cloud-sync บนคอม Windows เพื่อซิงก์เครดิตจาก Chrome",
        )
    profile = db.get_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    result = await asyncio.to_thread(
        _run_sync_credits_subprocess, profile["profile_name"], headed
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "ซิงก์เครดิตไม่สำเร็จ"))
    return result


@app.delete("/api/profiles/{profile_id}")
async def api_delete_profile(profile_id: int):
    if not db.delete_profile(profile_id):
        raise HTTPException(status_code=404, detail="Profile not found.")
    return {"deleted": True}


@app.get("/api/worker/status")
async def api_worker_status():
    return {
        "worker": db.get_worker_state(),
        "managed_running": _is_managed_worker_running(),
        "quota": db.get_quota_summary(),
    }


@app.post("/api/worker/start")
async def api_worker_start(payload: WorkerStartRequest | None = None):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud (Render): กรุณารัน python worker.py --cloud-sync บนคอม Windows เพื่อดึงคิวมาเจนวิดีโอ",
        )
    dry_run = payload.dry_run if payload else False
    return start_worker_subprocess(dry_run=dry_run)


@app.post("/api/worker/stop")
async def api_worker_stop():
    return stop_worker_subprocess()


if __name__ == "__main__":
    import uvicorn

    cfg = db.load_config().get("server", {})
    uvicorn.run(
        "main:app",
        host=cfg.get("host", "0.0.0.0"),
        port=int(cfg.get("port", 8000)),
        reload=False,
    )
