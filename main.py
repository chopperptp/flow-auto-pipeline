"""FastAPI Multi-User Web UI, REST API, and Remote Worker Connector for Flow Auto-Pipeline."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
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
SESSION_COOKIE_NAME = "flow_session"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

# Track an in-app local worker subprocess per user_id (for local PC / VPS usage)
_worker_processes: dict[int, subprocess.Popen[Any]] = {}


def _is_managed_worker_running(user_id: int) -> bool:
    proc = _worker_processes.get(user_id)
    return proc is not None and proc.poll() is None


def start_worker_subprocess(user_id: int, dry_run: bool = False) -> dict[str, Any]:
    """Launch worker.py scoped to user_id as a background process."""
    if _is_managed_worker_running(user_id):
        proc = _worker_processes[user_id]
        return {"started": False, "running": True, "pid": proc.pid, "message": "Worker กำลังทำงานอยู่แล้ว"}

    cmd = [sys.executable, str(WORKER_SCRIPT), "--user-id", str(user_id)]
    if dry_run:
        cmd.append("--dry-run")

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(cmd, cwd=str(BASE_DIR), creationflags=creationflags)
    _worker_processes[user_id] = proc
    db.set_worker_state(
        status="running",
        message=f"Worker เริ่มทำงานแล้ว (PID {proc.pid})",
        user_id=user_id,
    )
    return {"started": True, "running": True, "pid": proc.pid, "message": "เริ่มต้นการทำงานของ Worker แล้ว"}


def stop_worker_subprocess(user_id: int) -> dict[str, Any]:
    """Stop the managed worker.py subprocess for user_id if running."""
    proc = _worker_processes.get(user_id)
    if proc is None or proc.poll() is not None:
        _worker_processes.pop(user_id, None)
        db.set_worker_state(status="stopped", message="หยุดทำงาน", user_id=user_id)
        return {"stopped": False, "running": False, "message": "ไม่มี Worker ที่กำลังทำงาน"}

    pid = proc.pid
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    _worker_processes.pop(user_id, None)
    db.set_worker_state(status="stopped", message=f"หยุดทำงาน (PID {pid})", user_id=user_id)
    return {"stopped": True, "running": False, "message": f"หยุด Worker (PID {pid}) เรียบร้อย"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if hf_sync.is_hf_sync_enabled():
        try:
            await asyncio.to_thread(hf_sync.restore_from_hf, not CLOUD_WEB_ONLY)
        except Exception as exc:
            print(f"[startup] Cloud restore skipped: {exc}")
    db.init_db()
    yield
    for uid in list(_worker_processes.keys()):
        if _is_managed_worker_running(uid):
            stop_worker_subprocess(uid)
    if hf_sync.is_hf_sync_enabled():
        try:
            await asyncio.to_thread(hf_sync.backup_to_hf, not CLOUD_WEB_ONLY)
        except Exception:
            pass


app = FastAPI(title="Flow Auto-Pipeline", version="2.0.0", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


@app.middleware("http")
async def auto_cloud_sync_middleware(request: Request, call_next):
    """Automatically schedule a background Hugging Face Dataset backup after API mutations."""
    response = await call_next(request)
    if (
        hf_sync.is_hf_sync_enabled()
        and request.method in ("POST", "PATCH", "PUT", "DELETE")
        and response.status_code < 400
        and request.url.path.startswith("/api/")
        and not request.url.path.startswith("/api/cloud/")
        and request.url.path not in ("/api/worker/start", "/api/worker/stop")
    ):
        hf_sync.schedule_background_backup(include_profiles=not CLOUD_WEB_ONLY)
    return response


# ---------------------------------------------------------------------------
# Authentication Dependencies (Session Cookie OR Bearer Worker API Token)
# ---------------------------------------------------------------------------

def get_optional_user(request: Request) -> dict[str, Any] | None:
    """Resolve current user from Bearer API token or session cookie."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        user = db.get_user_by_api_token(token)
        if user:
            return user
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    return db.get_user_by_session(session_token)


def require_api_user(request: Request) -> dict[str, Any]:
    """Enforce authentication for REST API endpoints."""
    user = get_optional_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="กรุณาเข้าสู่ระบบก่อนใช้งาน")
    return user


def _base_ui_context(request: Request, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "current_user": user,
        "server_origin": str(request.base_url).rstrip("/"),
        "worker_managed_running": _is_managed_worker_running(user["id"]),
        "novnc_available": NOVNC_DIR.is_dir(),
        "cloud_sync_enabled": hf_sync.is_hf_sync_enabled(),
        "cloud_web_only": CLOUD_WEB_ONLY,
    }


def _set_session_cookie(response: JSONResponse, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3)
    email: str = Field(..., min_length=5)
    password: str = Field(..., min_length=6)
    display_name: str = ""


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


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


class RemoteJobFailRequest(BaseModel):
    error_message: str = "Generation failed"
    profile_name: str | None = None


class RemoteProfileSyncRequest(BaseModel):
    credits_remaining: int
    account_email: str | None = None
    daily_limit: int | None = None


# ---------------------------------------------------------------------------
# Health & Cloud Sync
# ---------------------------------------------------------------------------

@app.get("/health")
async def health_check():
    """Lightweight health check endpoint for Render, Docker, and uptime pings."""
    return {
        "status": "ok",
        "cloud_sync": hf_sync.is_hf_sync_enabled(),
        "cloud_web_only": CLOUD_WEB_ONLY,
    }


@app.post("/api/cloud/backup")
async def api_cloud_backup(_user: dict[str, Any] = Depends(require_api_user)):
    if not hf_sync.is_hf_sync_enabled():
        raise HTTPException(status_code=400, detail="ยังไม่ได้ตั้งค่า Cloud Storage")
    try:
        return await asyncio.to_thread(hf_sync.backup_to_hf, not CLOUD_WEB_ONLY)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"สำรองข้อมูลไม่สำเร็จ: {exc}") from exc


@app.post("/api/cloud/restore")
async def api_cloud_restore(_user: dict[str, Any] = Depends(require_api_user)):
    if not hf_sync.is_hf_sync_enabled():
        raise HTTPException(status_code=400, detail="ยังไม่ได้ตั้งค่า Cloud Storage")
    try:
        result = await asyncio.to_thread(hf_sync.restore_from_hf, not CLOUD_WEB_ONLY)
        db.init_db()
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ดึงข้อมูลไม่สำเร็จ: {exc}") from exc


# ---------------------------------------------------------------------------
# Auth Pages & Auth API
# ---------------------------------------------------------------------------

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if get_optional_user(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request=request, name="auth.html", context={"mode": "login"})


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    if get_optional_user(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(request=request, name="auth.html", context={"mode": "register"})


@app.post("/api/auth/register")
async def api_register(payload: RegisterRequest):
    try:
        user = db.register_user(
            username=payload.username,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    token = db.create_session(user["id"])
    resp = JSONResponse(status_code=201, content={"user": user, "message": "สมัครสมาชิกสำเร็จ"})
    _set_session_cookie(resp, token)
    return resp


@app.post("/api/auth/login")
async def api_login(payload: LoginRequest):
    user = db.authenticate_user(payload.identifier, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="ชื่อผู้ใช้ อีเมล หรือรหัสผ่านไม่ถูกต้อง")

    token = db.create_session(user["id"])
    resp = JSONResponse(content={"user": user, "message": "เข้าสู่ระบบสำเร็จ"})
    _set_session_cookie(resp, token)
    return resp


@app.post("/api/auth/logout")
async def api_logout(request: Request):
    db.delete_session(request.cookies.get(SESSION_COOKIE_NAME))
    resp = JSONResponse(content={"logged_out": True})
    resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/api/auth/me")
async def api_me(user: dict[str, Any] = Depends(require_api_user)):
    return {"user": user}


@app.post("/api/auth/rotate-token")
async def api_rotate_token(user: dict[str, Any] = Depends(require_api_user)):
    new_token = db.rotate_user_api_token(user["id"])
    return {"api_token": new_token, "message": "สร้าง Worker Token ใหม่เรียบร้อยแล้ว"}


# ---------------------------------------------------------------------------
# Protected Media Route (strictly isolated per story owner)
# ---------------------------------------------------------------------------

@app.get("/media/{file_path:path}")
async def serve_media(file_path: str, user: dict[str, Any] = Depends(require_api_user)):
    """Serve files under ./projects/<story_slug>/ ONLY to the user who owns <story_slug>."""
    candidate = (BASE_DIR / file_path).resolve()
    projects_root = db.PROJECTS_DIR.resolve()
    try:
        rel_parts = candidate.relative_to(projects_root).parts
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access restricted to project files.") from exc

    if not rel_parts:
        raise HTTPException(status_code=403, detail="Forbidden")

    story_slug = rel_parts[0]
    if not db.get_story_by_slug(story_slug, user_id=user["id"]):
        raise HTTPException(status_code=403, detail="คุณไม่มีสิทธิ์เข้าถึงไฟล์ของเรื่องนี้")

    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(candidate)


# ---------------------------------------------------------------------------
# Built-in Single-Port noVNC Gateway (Docker / VPS)
# ---------------------------------------------------------------------------

@app.websocket("/vnc/websockify")
async def vnc_websockify_proxy(websocket: WebSocket):
    """Bridge noVNC WebSocket frames to local x11vnc (requires logged-in session)."""
    session_token = websocket.cookies.get(SESSION_COOKIE_NAME)
    if not db.get_user_by_session(session_token):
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
async def serve_novnc_files(file_path: str, request: Request):
    if not get_optional_user(request):
        return RedirectResponse(url="/login", status_code=302)
    if not NOVNC_DIR.is_dir():
        raise HTTPException(status_code=404, detail="noVNC ใช้ได้เฉพาะใน Docker")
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
# Web UI HTML Routes (Require Login -> Redirect to /login)
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def home_page(request: Request):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    uid = user["id"]
    stories = db.list_stories(user_id=uid)
    quota = db.get_quota_summary(user_id=uid)
    models = db.get_models_config()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            **_base_ui_context(request, user),
            "stories": stories,
            "quota": quota,
            "models": models,
            "next_profile_name": db.get_next_profile_name(user_id=uid),
        },
    )


@app.get("/stories/{story_slug}", response_class=HTMLResponse)
async def story_page(request: Request, story_slug: str):
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    uid = user["id"]
    story = db.get_story_by_slug(story_slug, user_id=uid)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้ หรือคุณไม่มีสิทธิ์เข้าถึง")
    characters = db.list_characters(story["id"])
    episodes = db.list_episodes(story["id"])
    quota = db.get_quota_summary(user_id=uid)
    models = db.get_models_config()
    default_model = db.get_default_model()
    return templates.TemplateResponse(
        request=request,
        name="story.html",
        context={
            **_base_ui_context(request, user),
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
    user = get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)

    uid = user["id"]
    story = db.get_story_by_slug(story_slug, user_id=uid)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")
    episode = db.get_episode(episode_id, user_id=uid)
    if not episode or episode["story_id"] != story["id"]:
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
    characters = db.list_characters(story["id"])
    scenes = db.list_scenes(episode_id)
    preflight = db.run_episode_preflight(episode_id, user_id=uid)
    quota = preflight["quota"]
    models = db.get_models_config()
    default_model = db.get_default_model()
    return templates.TemplateResponse(
        request=request,
        name="episode.html",
        context={
            **_base_ui_context(request, user),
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
# REST API: Stories (Per-User Isolated)
# ---------------------------------------------------------------------------

@app.get("/api/stories")
async def api_list_stories(user: dict[str, Any] = Depends(require_api_user)):
    return {"stories": db.list_stories(user_id=user["id"])}


@app.post("/api/stories/sync")
async def api_sync_stories(user: dict[str, Any] = Depends(require_api_user)):
    added = db.sync_stories_from_folders(user_id=user["id"])
    return {"added": added, "stories": db.list_stories(user_id=user["id"])}


@app.post("/api/stories")
async def api_create_story(
    payload: StoryCreateRequest, user: dict[str, Any] = Depends(require_api_user)
):
    try:
        story = db.create_story(
            title=payload.title,
            synopsis=payload.synopsis,
            aspect_ratio=payload.aspect_ratio,
            visual_style_prompt=payload.visual_style_prompt,
            user_id=user["id"],
        )
        return JSONResponse(status_code=201, content={"story": story})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/stories/{story_slug}")
async def api_get_story(story_slug: str, user: dict[str, Any] = Depends(require_api_user)):
    story = db.get_story_by_slug(story_slug, user_id=user["id"])
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")
    return {
        "story": story,
        "characters": db.list_characters(story["id"]),
        "episodes": db.list_episodes(story["id"]),
    }


@app.patch("/api/stories/{story_slug}")
async def api_update_story(
    story_slug: str,
    payload: StoryUpdateRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    updated = db.update_story(
        story_slug=story_slug,
        title=payload.title,
        synopsis=payload.synopsis,
        aspect_ratio=payload.aspect_ratio,
        visual_style_prompt=payload.visual_style_prompt,
        user_id=user["id"],
    )
    if not updated:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")
    return {"story": updated}


@app.delete("/api/stories/{story_slug}")
async def api_delete_story(story_slug: str, user: dict[str, Any] = Depends(require_api_user)):
    if not db.delete_story(story_slug, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# REST API: Character Vault (Per-User Isolated)
# ---------------------------------------------------------------------------

@app.post("/api/stories/{story_slug}/characters")
async def api_add_character(
    story_slug: str,
    name: str = Form(...),
    trigger_tag: str = Form(...),
    appearance_notes: str = Form(""),
    image: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_api_user),
):
    story = db.get_story_by_slug(story_slug, user_id=user["id"])
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")

    try:
        norm_tag = db.normalize_tag(trigger_tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ext = Path(image.filename or "ref.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"ไม่รองรับไฟล์ '{ext}' กรุณาใช้ .png, .jpg หรือ .webp")

    dirs = db.ensure_story_dirs(story_slug)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", norm_tag.lstrip("@"))
    dest_path = dirs["characters"] / f"{safe_stem}{ext}"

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
async def api_delete_character(character_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if not db.delete_character(character_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบตัวละครนี้")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# REST API: Episodes, Scenes, Pre-flight & Approval (Per-User Isolated)
# ---------------------------------------------------------------------------

@app.post("/api/stories/{story_slug}/episodes")
async def api_create_episode(
    story_slug: str,
    payload: EpisodeCreateRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    story = db.get_story_by_slug(story_slug, user_id=user["id"])
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์เรื่องนี้")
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

    return JSONResponse(status_code=201, content={"episode": episode, "imported_scenes": imported_scenes})


@app.delete("/api/episodes/{episode_id}")
async def api_delete_episode(episode_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if not db.delete_episode(episode_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
    return {"deleted": True}


@app.post("/api/episodes/{episode_id}/scenes")
async def api_create_scene(
    episode_id: int,
    payload: SceneCreateRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    if not db.get_episode(episode_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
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
async def api_import_script(
    episode_id: int,
    payload: ScriptImportRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    if not db.get_episode(episode_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
    scenes = db.import_scenes_from_script(
        episode_id=episode_id,
        script_text=payload.script_text,
        model_name=payload.model_name,
    )
    return {"imported_count": len(scenes), "scenes": scenes}


@app.patch("/api/scenes/{scene_id}")
async def api_update_scene(
    scene_id: int,
    payload: SceneUpdateRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    if not db.get_scene(scene_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    scene = db.update_scene(
        scene_id=scene_id,
        prompt=payload.prompt,
        model_name=payload.model_name,
        scene_number=payload.scene_number,
        status=payload.status,
    )
    return {"scene": scene}


@app.post("/api/scenes/{scene_id}/retry")
async def api_retry_scene(scene_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if not db.get_scene(scene_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    scene = db.update_scene_status(scene_id=scene_id, status="queued", error_message=None)
    return {"scene": scene}


@app.delete("/api/scenes/{scene_id}")
async def api_delete_scene(scene_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if not db.get_scene(scene_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    db.delete_scene(scene_id)
    return {"deleted": True}


@app.get("/api/episodes/{episode_id}/preflight")
async def api_episode_preflight(episode_id: int, user: dict[str, Any] = Depends(require_api_user)):
    try:
        return db.run_episode_preflight(episode_id, user_id=user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/episodes/{episode_id}/approve")
async def api_approve_episode(episode_id: int, user: dict[str, Any] = Depends(require_api_user)):
    try:
        return db.approve_episode_to_queue(episode_id, user_id=user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# REST API: Per-User Google Flow Profiles, Quota & Worker Control
# ---------------------------------------------------------------------------

def launch_profile_login_browser(profile_name: str, user_id: int) -> int:
    """Spawn setup_profile.py --wait-close for this user's profile."""
    cmd = [
        sys.executable,
        str(SETUP_PROFILE_SCRIPT),
        profile_name,
        "--user-id",
        str(user_id),
        "--wait-close",
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, cwd=str(BASE_DIR), stdin=subprocess.DEVNULL, creationflags=creationflags)
    return proc.pid


def _run_sync_credits_subprocess(profile_name: str, user_id: int, headed: bool = False) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(WORKER_SCRIPT),
        "--sync-credits",
        profile_name,
        "--user-id",
        str(user_id),
    ]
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


@app.get("/api/quota")
async def api_get_quota(user: dict[str, Any] = Depends(require_api_user)):
    summary = db.get_quota_summary(user_id=user["id"])
    summary["worker_managed_running"] = _is_managed_worker_running(user["id"])
    return summary


@app.get("/api/profiles")
async def api_list_profiles(user: dict[str, Any] = Depends(require_api_user)):
    return {"profiles": db.refresh_profile_quotas(user_id=user["id"])}


@app.post("/api/profiles")
async def api_create_profile(
    payload: ProfileCreateRequest, user: dict[str, Any] = Depends(require_api_user)
):
    try:
        profile = db.create_profile(
            profile_name=payload.profile_name,
            daily_limit=payload.daily_limit,
            user_id=user["id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    login_pid = None
    if payload.launch_login and not CLOUD_WEB_ONLY:
        login_pid = launch_profile_login_browser(profile["profile_name"], user["id"])

    return JSONResponse(status_code=201, content={"profile": profile, "login_pid": login_pid})


@app.post("/api/profiles/{profile_id}/login")
async def api_login_profile(profile_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud: กดปุ่ม 'เชื่อม PC' ด้านบนเพื่อเชื่อมต่อตัวรันบนคอมของคุณและล็อกอิน Google Flow",
        )
    profile = db.get_profile(profile_id, user_id=user["id"])
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    pid = launch_profile_login_browser(profile["profile_name"], user["id"])
    return {
        "launched": True,
        "pid": pid,
        "profile_name": profile["profile_name"],
        "message": f"กำลังเปิดหน้าต่าง Chrome สำหรับ {profile['profile_name']} กรุณาล็อกอิน Google Flow แล้วปิดหน้าต่างเมื่อเสร็จ",
    }


@app.patch("/api/profiles/{profile_id}")
async def api_update_profile(
    profile_id: int,
    payload: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    profile = db.update_profile(
        profile_id=profile_id,
        is_active=payload.is_active,
        credits_remaining=payload.credits_remaining,
        daily_limit=payload.daily_limit,
        reset_cycle=payload.reset_cycle,
        user_id=user["id"],
    )
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    return {"profile": profile}


@app.post("/api/profiles/{profile_id}/sync-credits")
async def api_sync_profile_credits(
    profile_id: int, headed: bool = False, user: dict[str, Any] = Depends(require_api_user)
):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud: กดปุ่ม 'เชื่อม PC' ด้านบนแล้วรัน worker บนคอมของคุณเพื่อซิงก์เครดิตจริงอัตโนมัติ",
        )
    profile = db.get_profile(profile_id, user_id=user["id"])
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    result = await asyncio.to_thread(
        _run_sync_credits_subprocess, profile["profile_name"], user["id"], headed
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "ซิงก์เครดิตไม่สำเร็จ"))
    return result


@app.delete("/api/profiles/{profile_id}")
async def api_delete_profile(profile_id: int, user: dict[str, Any] = Depends(require_api_user)):
    if not db.delete_profile(profile_id, user_id=user["id"]):
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    return {"deleted": True}


@app.get("/api/worker/status")
async def api_worker_status(user: dict[str, Any] = Depends(require_api_user)):
    return {
        "worker": db.get_worker_state(user_id=user["id"]),
        "managed_running": _is_managed_worker_running(user["id"]),
        "quota": db.get_quota_summary(user_id=user["id"]),
    }


@app.post("/api/worker/start")
async def api_worker_start(
    payload: WorkerStartRequest | None = None, user: dict[str, Any] = Depends(require_api_user)
):
    if CLOUD_WEB_ONLY:
        raise HTTPException(
            status_code=400,
            detail="โหมดเว็บ Cloud: กดปุ่ม 'เชื่อม PC' ด้านบนเพื่อคัดลอกคำสั่งรันตัวเจนวิดีโอบนคอมของคุณ",
        )
    dry_run = payload.dry_run if payload else False
    return start_worker_subprocess(user["id"], dry_run=dry_run)


@app.post("/api/worker/stop")
async def api_worker_stop(user: dict[str, Any] = Depends(require_api_user)):
    return stop_worker_subprocess(user["id"])


# ---------------------------------------------------------------------------
# Per-User Remote Worker Connector API (Bearer Token Authenticated)
# Allows each user's PC to claim ONLY their own queued scenes & upload MP4s!
# ---------------------------------------------------------------------------

@app.get("/api/worker/next-job")
async def api_worker_next_job(user: dict[str, Any] = Depends(require_api_user)):
    """Claim the next queued scene belonging to this authenticated user."""
    uid = user["id"]
    db.refresh_profile_quotas(user_id=uid)
    scene = db.get_next_queued_scene(user_id=uid)
    if not scene:
        db.set_worker_state(status="idle", message="คิวว่าง — รอฉากใหม่", user_id=uid)
        return {"job": None, "status": "idle"}

    required_credits = int(scene["credit_cost"])
    profile = db.select_available_profile(required_credits, user_id=uid)
    if not profile:
        earliest = db.get_earliest_reset_info(user_id=uid)
        msg = (
            f"เครดิตไม่พอสำหรับ {scene['model_name']} ({required_credits} cr) · รีเซ็ตใน {earliest['countdown']}"
            if earliest
            else f"ยังไม่มีบัญชี Flow ที่มีเครดิต >= {required_credits} กรุณาเพิ่มบัญชี Flow บนหน้าเว็บก่อน"
        )
        db.set_worker_state(
            status="paused_quota",
            message=msg,
            current_scene_id=scene["id"],
            next_reset_at=earliest["resets_at"] if earliest else None,
            user_id=uid,
        )
        return {"job": None, "status": "paused_quota", "message": msg, "earliest_reset": earliest}

    db.update_scene_status(
        scene_id=scene["id"],
        status="processing",
        assigned_profile=profile["profile_name"],
        error_message=None,
    )
    db.set_worker_state(
        status="running",
        message=f"กำลังสร้าง {scene['episode_code']} ฉาก {scene['scene_number']:02d} ด้วย {profile['profile_name']}",
        current_scene_id=scene["id"],
        active_profile=profile["profile_name"],
        user_id=uid,
    )
    return {"job": {"scene": scene, "profile": profile}, "status": "claimed"}


@app.post("/api/worker/jobs/{scene_id}/complete")
async def api_worker_complete_job(
    scene_id: int,
    profile_id: int = Form(...),
    live_credits: int | None = Form(None),
    account_email: str | None = Form(None),
    video: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_api_user),
):
    """Upload the finished MP4 from the user's PC worker and update credits/status."""
    uid = user["id"]
    scene = db.get_scene(scene_id, user_id=uid)
    if not scene:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")

    prof = db.get_profile(profile_id, user_id=uid)
    if not prof:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์นี้")

    out_path = db.get_scene_output_path(
        story_slug=scene["story_slug"],
        episode_code=scene["episode_code"],
        scene_number=int(scene["scene_number"]),
    )
    with out_path.open("wb") as fh:
        shutil.copyfileobj(video.file, fh)

    if live_credits is not None:
        db.update_profile(
            profile_id=prof["id"],
            credits_remaining=live_credits,
            account_email=account_email,
            mark_synced=True,
            user_id=uid,
        )
    else:
        db.deduct_profile_credits(prof["id"], int(scene["credit_cost"]))

    updated_scene = db.update_scene_status(
        scene_id=scene_id,
        status="completed",
        output_path=db.to_relative_path(out_path),
        assigned_profile=prof["profile_name"],
        error_message=None,
    )
    db.set_worker_state(
        status="idle",
        message=f"สร้างเสร็จแล้ว: {scene['episode_code']} ฉาก {scene['scene_number']:02d}",
        user_id=uid,
    )
    return {"completed": True, "scene": updated_scene}


@app.post("/api/worker/jobs/{scene_id}/fail")
async def api_worker_fail_job(
    scene_id: int,
    payload: RemoteJobFailRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    uid = user["id"]
    scene = db.get_scene(scene_id, user_id=uid)
    if not scene:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    updated = db.update_scene_status(
        scene_id=scene_id,
        status="failed",
        assigned_profile=payload.profile_name,
        error_message=payload.error_message,
    )
    db.set_worker_state(status="error", message=payload.error_message[:200], user_id=uid)
    return {"failed": True, "scene": updated}


@app.post("/api/worker/profiles/{profile_name}/sync")
async def api_worker_sync_profile(
    profile_name: str,
    payload: RemoteProfileSyncRequest,
    user: dict[str, Any] = Depends(require_api_user),
):
    """Allow a user's PC worker to push live Google Flow credits directly to their web profile."""
    uid = user["id"]
    prof = db.get_profile_by_name(profile_name, user_id=uid)
    if not prof:
        prof = db.create_profile(
            profile_name=profile_name,
            daily_limit=payload.daily_limit or max(50, payload.credits_remaining),
            user_id=uid,
        )
    updated = db.update_profile(
        profile_id=prof["id"],
        credits_remaining=payload.credits_remaining,
        daily_limit=payload.daily_limit,
        account_email=payload.account_email,
        mark_synced=True,
        user_id=uid,
    )
    return {"synced": True, "profile": updated}


if __name__ == "__main__":
    import uvicorn

    cfg = db.load_config().get("server", {})
    uvicorn.run(
        "main:app",
        host=cfg.get("host", "0.0.0.0"),
        port=int(os.environ.get("PORT", cfg.get("port", 8000))),
        reload=False,
    )
