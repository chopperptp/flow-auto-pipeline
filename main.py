"""FastAPI Local-First Web UI and REST API for Flow Auto-Pipeline."""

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

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

import database as db
import director
import planner

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
WORKER_SCRIPT = BASE_DIR / "worker.py"
SETUP_PROFILE_SCRIPT = BASE_DIR / "setup_profile.py"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

_worker_process: subprocess.Popen[Any] | None = None


def _is_managed_worker_running() -> bool:
    global _worker_process
    return _worker_process is not None and _worker_process.poll() is None


def start_worker_subprocess(dry_run: bool = False) -> dict[str, Any]:
    """Launch worker.py as a background process if not already running."""
    global _worker_process
    if _is_managed_worker_running():
        return {"started": False, "running": True, "pid": _worker_process.pid, "message": "Worker กำลังทำงานอยู่แล้ว"}

    cmd = [sys.executable, str(WORKER_SCRIPT)]
    if dry_run:
        cmd.append("--dry-run")

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    _worker_process = subprocess.Popen(cmd, cwd=str(BASE_DIR), creationflags=creationflags)
    db.set_worker_state(status="running", message=f"Worker เริ่มทำงานแล้ว (PID {_worker_process.pid})")
    return {"started": True, "running": True, "pid": _worker_process.pid, "message": "เริ่มต้นการทำงานของ Worker แล้ว"}


def stop_worker_subprocess() -> dict[str, Any]:
    """Stop the managed worker.py subprocess if running."""
    global _worker_process
    if not _is_managed_worker_running():
        _worker_process = None
        db.set_worker_state(status="stopped", message="หยุดทำงาน")
        return {"stopped": False, "running": False, "message": "ไม่มี Worker ที่กำลังทำงานอยู่"}

    assert _worker_process is not None
    pid = _worker_process.pid
    _worker_process.terminate()
    try:
        _worker_process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _worker_process.kill()
    _worker_process = None
    db.set_worker_state(status="stopped", message=f"หยุดทำงาน (PID {pid})")
    return {"stopped": True, "running": False, "message": f"หยุด Worker (PID {pid}) เรียบร้อย"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield
    if _is_managed_worker_running():
        stop_worker_subprocess()


app = FastAPI(title="Flow Auto-Pipeline", version="1.0.0", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class StoryCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    synopsis: str = ""
    aspect_ratio: str = "16:9"
    visual_style_prompt: str = ""
    default_model: str | None = None


class ModelUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1)
    credit_cost: int = Field(..., ge=1)
    duration_seconds: int = Field(..., ge=1)
    resolution: str = "720p"
    flow_label: str = ""
    description: str = ""
    set_as_default: bool = False


class AISettingsRequest(BaseModel):
    gemini_api_key: str | None = None
    gemini_model: str | None = None


class EpisodeSpecItem(BaseModel):
    episode_number: int = Field(..., ge=1)
    target_duration_seconds: int = Field(..., ge=5)
    model_name: str | None = None


class PlannerGenerateRequest(BaseModel):
    idea: str = Field(..., min_length=1)
    genre: str = "ดราม่า"
    aspect_ratio: str = "16:9"
    model_name: str | None = None
    character_count: int = Field(3, ge=2, le=6)
    episodes: list[EpisodeSpecItem] = Field(default_factory=list)


class StoryFromPlanRequest(BaseModel):
    title: str = Field(..., min_length=1)
    synopsis: str = ""
    aspect_ratio: str = "16:9"
    visual_style_prompt: str = ""
    model_name: str | None = None
    characters: list[dict[str, Any]] = Field(default_factory=list)
    episodes: list[dict[str, Any]] = Field(default_factory=list)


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


class StudioStartRequest(BaseModel):
    genre: str = "ผสมหลากหลายแนว"
    idea_hint: str = ""
    aspect_ratio: str = "9:16"
    model_name: str = "Veo 3.1 Lite 720p (8s)"


class StudioConceptsRequest(BaseModel):
    genre: str = "ผสมหลากหลายแนว"
    idea_hint: str = ""


class StudioSelectConceptRequest(BaseModel):
    concept_index: int = Field(..., ge=0, le=4)
    title_override: str = ""


class StudioOutlineRequest(BaseModel):
    ep_count: int = Field(5, ge=1, le=10)
    ep_durations: list[int] = Field(default_factory=list)
    model_name: str | None = None
    revision_note: str = ""


class StudioCharactersRequest(BaseModel):
    character_count: int = Field(3, ge=2, le=6)
    revision_note: str = ""


class StudioCostumeApproveRequest(BaseModel):
    costume_summary: str
    costume_english: str = ""
    reference_prompt: str | None = None


class StudioScreenplayRequest(BaseModel):
    episode_number: int = Field(1, ge=1)
    target_duration_seconds: int = Field(176, ge=16, le=600)
    model_name: str | None = None
    revision_note: str = ""


class StudioShotPromptRequest(BaseModel):
    revision_note: str = ""


class StudioShotPromptEditRequest(BaseModel):
    scene_image_prompt: str | None = None
    i2v_prompt: str | None = None
    model_name: str | None = None


class StudioStageJumpRequest(BaseModel):
    stage: str
    active_episode_number: int | None = None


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
# Health & Media Routes
# ---------------------------------------------------------------------------

@app.get("/health")
async def health_check():
    return {"status": "ok", "worker": db.get_worker_state()["status"]}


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

@app.get("/", response_class=HTMLResponse)
async def home_page(request: Request):
    stories = db.list_stories()
    quota = db.get_quota_summary()
    models = db.get_models_config()
    cfg = db.load_config()
    ai_cfg = cfg.get("ai_planner", {})
    has_gemini = bool((os.environ.get("GEMINI_API_KEY") or ai_cfg.get("gemini_api_key") or "").strip())
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "stories": stories,
            "quota": quota,
            "models": models,
            "default_model": db.get_default_model(),
            "genres": list(planner.GENRE_PRESETS.keys()),
            "has_gemini_key": has_gemini,
            "gemini_model": ai_cfg.get("gemini_model", "gemini-3.5-flash-lite"),
            "next_profile_name": db.get_next_profile_name(),
            "worker_managed_running": _is_managed_worker_running(),
        },
    )


@app.get("/stories/{story_slug}", response_class=HTMLResponse)
async def story_page(request: Request, story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")
    characters = db.list_characters(story["id"])
    episodes = db.list_episodes(story["id"])
    quota = db.get_quota_summary()
    models = db.get_models_config()
    default_model = story.get("default_model") or db.get_default_model()
    return templates.TemplateResponse(
        request=request,
        name="story.html",
        context={
            "story": story,
            "characters": characters,
            "episodes": episodes,
            "quota": quota,
            "models": models,
            "default_model": default_model,
            "worker_managed_running": _is_managed_worker_running(),
        },
    )


@app.get("/stories/{story_slug}/episodes/{episode_id}", response_class=HTMLResponse)
async def episode_page(request: Request, story_slug: str, episode_id: int):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")
    episode = db.get_episode(episode_id)
    if not episode or episode["story_id"] != story["id"]:
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
    characters = db.list_characters(story["id"])
    scenes = db.list_scenes(episode_id)
    preflight = db.run_episode_preflight(episode_id)
    quota = preflight["quota"]
    models = db.get_models_config()
    default_model = story.get("default_model") or db.get_default_model()
    total_duration_seconds = sum(
        int(s.get("duration_seconds") or db.get_model_duration(s["model_name"])) for s in scenes
    )
    return templates.TemplateResponse(
        request=request,
        name="episode.html",
        context={
            "story": story,
            "episode": episode,
            "characters": characters,
            "scenes": scenes,
            "preflight": preflight,
            "quota": quota,
            "models": models,
            "default_model": default_model,
            "total_duration_label": planner.format_duration_thai(total_duration_seconds),
            "worker_managed_running": _is_managed_worker_running(),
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
            default_model=payload.default_model,
        )
        return JSONResponse(status_code=201, content={"story": story})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/stories/from-plan")
async def api_create_story_from_plan(payload: StoryFromPlanRequest):
    """Create a complete drama (story + character vault + all episodes + all shots) from a plan."""
    try:
        result = db.create_story_from_plan(payload.model_dump())
        return JSONResponse(status_code=201, content=result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/stories/{story_slug}")
async def api_delete_story(story_slug: str, delete_files: bool = True):
    """Delete a drama project along with its characters, episodes, scenes, and project folder."""
    deleted = db.delete_story(story_slug, delete_files=delete_files)
    if not deleted:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์ละครที่ต้องการลบ")
    return {"deleted": True, "story": deleted}


# ---------------------------------------------------------------------------
# REST API: Google Flow Model Manager & AI Drama Planner
# ---------------------------------------------------------------------------

@app.get("/api/models")
async def api_list_models():
    cfg = db.load_config()
    ai_cfg = cfg.get("ai_planner", {})
    return {
        "models": db.get_models_config(),
        "default_model": db.get_default_model(),
        "has_gemini_key": bool((os.environ.get("GEMINI_API_KEY") or ai_cfg.get("gemini_api_key") or "").strip()),
        "gemini_model": ai_cfg.get("gemini_model", "gemini-3.5-flash-lite"),
    }


@app.post("/api/models")
async def api_upsert_model(payload: ModelUpsertRequest):
    try:
        model = db.upsert_model_config(
            name=payload.name,
            credit_cost=payload.credit_cost,
            duration_seconds=payload.duration_seconds,
            flow_label=payload.flow_label,
            resolution=payload.resolution,
            description=payload.description,
            set_as_default=payload.set_as_default,
        )
        return {"saved": True, "model": model, "models": db.get_models_config()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/models/{model_name:path}")
async def api_delete_model(model_name: str):
    if not db.delete_model_config(model_name):
        raise HTTPException(status_code=400, detail="ไม่สามารถลบโมเดลนี้ได้ (ต้องเหลืออย่างน้อย 1 โมเดล)")
    return {"deleted": True, "models": db.get_models_config()}


@app.post("/api/settings/ai")
async def api_update_ai_settings(payload: AISettingsRequest):
    ai_cfg = db.update_ai_planner_settings(
        gemini_api_key=payload.gemini_api_key,
        gemini_model=payload.gemini_model,
    )
    return {
        "saved": True,
        "has_gemini_key": bool(ai_cfg.get("gemini_api_key")),
        "gemini_model": ai_cfg.get("gemini_model"),
    }


@app.post("/api/planner/calculate")
async def api_planner_calculate(payload: PlannerGenerateRequest):
    ep_specs = [e.model_dump() for e in payload.episodes] or [
        {"episode_number": 1, "target_duration_seconds": 180, "model_name": payload.model_name}
    ]
    return planner.calculate_drama_budget(
        episodes_spec=ep_specs,
        default_model_name=payload.model_name or db.get_default_model(),
    )


@app.post("/api/planner/generate")
async def api_planner_generate(payload: PlannerGenerateRequest):
    ep_specs = [e.model_dump() for e in payload.episodes] or [
        {"episode_number": 1, "target_duration_seconds": 180, "model_name": payload.model_name}
    ]
    result = await asyncio.to_thread(
        planner.generate_drama_plan,
        payload.idea,
        payload.genre,
        payload.aspect_ratio,
        payload.model_name,
        ep_specs,
        payload.character_count,
    )
    return result


@app.get("/api/stories/{story_slug}")
async def api_get_story(story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")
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
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")
    return {"story": updated}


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
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")

    try:
        norm_tag = db.normalize_tag(trigger_tag)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ext = Path(image.filename or "ref.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"ไม่รองรับไฟล์ '{ext}' กรุณาใช้ .png, .jpg หรือ .webp",
        )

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


@app.post("/api/characters/{character_id}/image")
async def api_upload_character_image(character_id: int, image: UploadFile = File(...)):
    """Upload or replace the reference image of an existing character (e.g. AI-planned cast)."""
    char = db.get_character(character_id)
    if not char:
        raise HTTPException(status_code=404, detail="ไม่พบตัวละครนี้")
    story = db.get_story_by_id(char["story_id"])
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องของตัวละครนี้")

    ext = Path(image.filename or "ref.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"ไม่รองรับไฟล์ '{ext}' กรุณาใช้ .png, .jpg หรือ .webp")

    dirs = db.ensure_story_dirs(story["slug"])
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", char["trigger_tag"].lstrip("@"))
    dest_path = dirs["characters"] / f"{safe_stem}{ext}"
    with dest_path.open("wb") as out_fh:
        shutil.copyfileobj(image.file, out_fh)

    updated = db.update_character_image(character_id, db.to_relative_path(dest_path))
    return {"character": updated}


@app.delete("/api/characters/{character_id}")
async def api_delete_character(character_id: int):
    if not db.delete_character(character_id):
        raise HTTPException(status_code=404, detail="ไม่พบตัวละครนี้")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# REST API: Episodes, Scenes, Pre-flight & Approval
# ---------------------------------------------------------------------------

@app.post("/api/stories/{story_slug}/episodes")
async def api_create_episode(story_slug: str, payload: EpisodeCreateRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบเรื่องนี้")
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
async def api_delete_episode(episode_id: int):
    if not db.delete_episode(episode_id):
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
    return {"deleted": True}


@app.post("/api/episodes/{episode_id}/scenes")
async def api_create_scene(episode_id: int, payload: SceneCreateRequest):
    if not db.get_episode(episode_id):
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
async def api_import_script(episode_id: int, payload: ScriptImportRequest):
    if not db.get_episode(episode_id):
        raise HTTPException(status_code=404, detail="ไม่พบตอนนี้")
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
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    return {"scene": scene}


@app.post("/api/scenes/{scene_id}/retry")
async def api_retry_scene(scene_id: int):
    scene = db.update_scene_status(scene_id=scene_id, status="queued", error_message=None)
    if not scene:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    return {"scene": scene}


@app.delete("/api/scenes/{scene_id}")
async def api_delete_scene(scene_id: int):
    if not db.delete_scene(scene_id):
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    return {"deleted": True}


@app.get("/api/episodes/{episode_id}/preflight")
async def api_episode_preflight(episode_id: int):
    try:
        return db.run_episode_preflight(episode_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/episodes/{episode_id}/approve")
async def api_approve_episode(episode_id: int):
    try:
        return db.approve_episode_to_queue(episode_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# REST API: Multi-Account Profiles, Live Credit Sync & Worker Control
# ---------------------------------------------------------------------------

def launch_profile_login_browser(profile_name: str) -> int:
    """Spawn setup_profile.py --wait-close so the user can log into Google Flow."""
    cmd = [sys.executable, str(SETUP_PROFILE_SCRIPT), profile_name, "--wait-close"]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, cwd=str(BASE_DIR), stdin=subprocess.DEVNULL, creationflags=creationflags)
    return proc.pid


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


def _run_worker_json_task(flag: str, target_value: str, timeout: int = 540) -> dict[str, Any]:
    """Run a single-shot worker.py CLI automation command and parse its UTF-8 JSON output."""
    cmd = [sys.executable, str(WORKER_SCRIPT), flag, str(target_value)]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        cmd,
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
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
    return {"ok": False, "error": (proc.stderr or stdout or "ดำเนินการไม่สำเร็จ").strip()[-500:]}


@app.get("/studio/{story_slug}", response_class=HTMLResponse)
async def director_studio_page(request: Request, story_slug: str):
    """End-to-End 7-Stage AI Drama Director Studio UI obeying Master Prompt approval gates."""
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์ละครนี้")
    state = db.get_director_state(story_slug)
    characters = db.list_characters(story["id"])
    episodes = db.list_episodes(story["id"])
    active_ep_num = int(state.get("active_episode_number") or 1)
    active_episode = next((e for e in episodes if e["episode_number"] == active_ep_num), episodes[0] if episodes else None)
    active_scenes = db.list_scenes(active_episode["id"]) if active_episode else []
    dialogue_report = director.compute_dialogue_report(active_scenes) if active_scenes else None
    quota = db.get_quota_summary()
    models = db.get_models_config()
    cfg = db.load_config()
    ai_cfg = cfg.get("ai_planner", {})
    has_gemini = bool((os.environ.get("GEMINI_API_KEY") or ai_cfg.get("gemini_api_key") or "").strip())

    return templates.TemplateResponse(
        request=request,
        name="studio.html",
        context={
            "story": story,
            "state": state,
            "characters": characters,
            "episodes": episodes,
            "active_ep_num": active_ep_num,
            "active_episode": active_episode,
            "active_scenes": active_scenes,
            "dialogue_report": dialogue_report,
            "quota": quota,
            "models": models,
            "default_model": story.get("default_model") or db.get_default_model(),
            "has_gemini_key": has_gemini,
            "gemini_model": ai_cfg.get("gemini_model", "gemini-3.5-flash-lite"),
            "worker_managed_running": _is_managed_worker_running(),
        },
    )


@app.post("/api/studio/start")
async def api_studio_start(payload: StudioStartRequest):
    """Start a brand new End-to-End Director Studio project at Stage 1 and generate 5 concepts."""
    seed_title = payload.idea_hint.strip()[:40] or f"โปรเจกต์ละคร {payload.genre}"
    story = db.create_story(
        title=seed_title,
        synopsis="",
        aspect_ratio=payload.aspect_ratio if payload.aspect_ratio in ("9:16", "16:9") else "9:16",
        visual_style_prompt=director.CLEAN_MODERN_WHITE_STYLE,
        default_model=payload.model_name or "Veo 3.1 Lite 720p (8s)",
    )
    concepts_res = await asyncio.to_thread(
        director.generate_five_concepts, payload.genre, payload.idea_hint, []
    )
    state = {
        "concepts_result": concepts_res,
        "rejected_titles": [],
        "active_episode_number": 1,
    }
    updated = db.update_story_director(
        story["slug"],
        genre=payload.genre,
        current_stage="stage_1_concepts",
        director_state=state,
    )
    return JSONResponse(status_code=201, content={"story": updated, "concepts_result": concepts_res})


@app.post("/api/studio/{story_slug}/stage")
async def api_studio_set_stage(story_slug: str, payload: StudioStageJumpRequest):
    state = db.get_director_state(story_slug)
    if payload.active_episode_number is not None:
        state["active_episode_number"] = payload.active_episode_number
    updated = db.update_story_director(story_slug, current_stage=payload.stage, director_state=state)
    if not updated:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    return {"story": updated}


@app.post("/api/studio/{story_slug}/stage1/concepts")
async def api_studio_stage1_concepts(story_slug: str, payload: StudioConceptsRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    state = db.get_director_state(story_slug)
    prev_concepts = state.get("concepts_result", {}).get("concepts", [])
    rejected = list(state.get("rejected_titles", []))
    for c in prev_concepts:
        if c.get("title") and c["title"] not in rejected:
            rejected.append(c["title"])
    concepts_res = await asyncio.to_thread(
        director.generate_five_concepts, payload.genre, payload.idea_hint, rejected
    )
    state["concepts_result"] = concepts_res
    state["rejected_titles"] = rejected
    db.update_story_director(story_slug, genre=payload.genre, current_stage="stage_1_concepts", director_state=state)
    return concepts_res


@app.post("/api/studio/{story_slug}/stage1/approve")
async def api_studio_stage1_approve(story_slug: str, payload: StudioSelectConceptRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    state = db.get_director_state(story_slug)
    concepts = state.get("concepts_result", {}).get("concepts", [])
    if payload.concept_index >= len(concepts):
        raise HTTPException(status_code=400, detail="ไม่พบคอนเซปต์ที่เลือก")
    chosen = dict(concepts[payload.concept_index])
    if payload.title_override.strip():
        chosen["title"] = payload.title_override.strip()
    state["selected_concept"] = chosen
    updated = db.update_story_director(
        story_slug,
        title=chosen["title"],
        genre=chosen.get("genre", story.get("genre", "ดราม่า")),
        synopsis=chosen.get("short_premise", ""),
        current_stage="stage_2_outline",
        director_state=state,
    )
    return {"story": updated, "selected_concept": chosen}


@app.post("/api/studio/{story_slug}/stage2/outline")
async def api_studio_stage2_outline(story_slug: str, payload: StudioOutlineRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    state = db.get_director_state(story_slug)
    concept = state.get("selected_concept") or {"title": story["title"], "short_premise": story["synopsis"]}
    model_name = payload.model_name or story.get("default_model") or db.get_default_model()
    outline_res = await asyncio.to_thread(
        director.generate_five_ep_outline,
        concept,
        payload.ep_count,
        payload.ep_durations or None,
        model_name,
        payload.revision_note,
    )
    state["outline"] = outline_res
    db.update_story_director(
        story_slug,
        default_model=model_name,
        visual_style_prompt=outline_res.get("visual_style_prompt") or story["visual_style_prompt"],
        director_state=state,
    )
    return outline_res


@app.post("/api/studio/{story_slug}/stage2/approve")
async def api_studio_stage2_approve(story_slug: str):
    state = db.get_director_state(story_slug)
    if not state.get("outline"):
        raise HTTPException(status_code=400, detail="กรุณาสร้างโครงเรื่องก่อนกดอนุมัติ")
    state["outline_approved"] = True
    updated = db.update_story_director(story_slug, current_stage="stage_3_characters", director_state=state)
    return {"story": updated}


@app.post("/api/studio/{story_slug}/stage3/characters")
async def api_studio_stage3_characters(story_slug: str, payload: StudioCharactersRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    state = db.get_director_state(story_slug)
    res = await asyncio.to_thread(
        director.generate_characters_and_costumes,
        story,
        state,
        payload.character_count,
        payload.revision_note,
    )
    # Replace only unapproved characters so already-approved faces are preserved!
    existing = db.list_characters(story["id"])
    approved_tags = {c["trigger_tag"].lower() for c in existing if c.get("approval_status") == "approved"}
    for c in existing:
        if c["trigger_tag"].lower() not in approved_tags:
            db.delete_character(c["id"])

    saved_chars = []
    for ch in res.get("characters", []):
        tag = db.normalize_tag(ch["trigger_tag"])
        if tag in approved_tags:
            continue
        created = db.create_character(
            story_id=story["id"],
            name=ch["name"],
            trigger_tag=tag,
            image_path="",
            appearance_notes=ch.get("appearance_notes", ""),
        )
        first_costume = ch.get("costume_options", [{}])[0].get("summary", "") if ch.get("costume_options") else ""
        updated_ch = db.update_character_director(
            created["id"],
            char_code=ch.get("char_code", tag.lstrip("@").upper()),
            bible=ch.get("bible", {}),
            costume_options=ch.get("costume_options", []),
            approved_costume=first_costume,
            reference_prompt=ch.get("reference_prompt", ""),
            approval_status="prompt_prepared",
        )
        saved_chars.append(updated_ch)

    return {"engine": res.get("engine"), "characters": db.list_characters(story["id"]), "ai_warning": res.get("ai_warning")}


@app.post("/api/studio/{story_slug}/characters/{char_id}/costume")
async def api_studio_select_costume(story_slug: str, char_id: int, payload: StudioCostumeApproveRequest):
    char = db.get_character(char_id)
    if not char:
        raise HTTPException(status_code=404, detail="ไม่พบตัวละครนี้")
    ref_prompt = payload.reference_prompt
    if not ref_prompt and payload.costume_english:
        ref_prompt = director.build_reference_prompt_with_costume(char, payload.costume_english)
    updated = db.update_character_director(
        char_id,
        approved_costume=payload.costume_summary,
        reference_prompt=ref_prompt if ref_prompt is not None else char.get("reference_prompt", ""),
    )
    return {"character": updated}


@app.post("/api/studio/{story_slug}/stage3/approve")
async def api_studio_stage3_approve(story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    if not db.list_characters(story["id"]):
        raise HTTPException(status_code=400, detail="กรุณาสร้างตัวละครก่อนไปขั้นถัดไป")
    updated = db.update_story_director(story_slug, current_stage="stage_4_char_images")
    return {"story": updated}


@app.post("/api/studio/{story_slug}/characters/{char_id}/generate-image")
async def api_studio_generate_char_image(story_slug: str, char_id: int):
    res = await asyncio.to_thread(_run_worker_json_task, "--gen-char-image", str(char_id), 240)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "สร้างภาพตัวละครไม่สำเร็จ"))
    return res


@app.post("/api/studio/{story_slug}/characters/{char_id}/approve-image")
async def api_studio_approve_char_image(story_slug: str, char_id: int):
    char = db.get_character(char_id)
    if not char or not char.get("file_exists"):
        raise HTTPException(status_code=400, detail="ต้องมีไฟล์ภาพตัวละครก่อนจึงจะกดอนุมัติล็อกหน้าได้")
    updated = db.update_character_director(char_id, approval_status="approved")
    return {"character": updated}


@app.post("/api/studio/{story_slug}/stage4/approve")
async def api_studio_stage4_approve(story_slug: str):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    chars = db.list_characters(story["id"])
    unapproved = [c["name"] for c in chars if c.get("approval_status") != "approved" or not c.get("file_exists")]
    if unapproved:
        raise HTTPException(
            status_code=400,
            detail=f"กรุณาสร้าง/อัปโหลดและกดอนุมัติภาพตัวละครให้ครบก่อน: {', '.join(unapproved)}",
        )
    updated = db.update_story_director(story_slug, current_stage="stage_5_screenplay")
    return {"story": updated}


@app.post("/api/studio/{story_slug}/stage5/screenplay")
async def api_studio_stage5_screenplay(story_slug: str, payload: StudioScreenplayRequest):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    state = db.get_director_state(story_slug)
    chars = db.list_characters(story["id"])
    res = await asyncio.to_thread(
        director.generate_episode_screenplay,
        story,
        state,
        chars,
        payload.episode_number,
        payload.model_name or story.get("default_model"),
        payload.target_duration_seconds,
        payload.revision_note,
    )

    # Create or reset target episode with new screenplay shots
    existing_eps = db.list_episodes(story["id"])
    target_ep = next((e for e in existing_eps if e["episode_number"] == payload.episode_number), None)
    if target_ep:
        db.delete_episode(target_ep["id"])

    ep = db.create_episode(
        story_id=story["id"],
        title=res["episode_title"],
        episode_number=payload.episode_number,
        target_duration_seconds=res["total_duration_seconds"],
    )
    for sh in res["shots"]:
        vis_str = " ".join(sh.get("visible_chars", []))
        summary_prompt = f"{vis_str} {sh.get('visual_description') or sh.get('main_action', '')}".strip()
        sc = db.create_scene(
            episode_id=ep["id"],
            prompt=summary_prompt,
            model_name=res["model_name"],
            scene_number=int(sh["shot_number"]),
        )
        db.update_scene_director(sc["id"], shot_meta=sh, approval_status="planned")

    state["active_episode_number"] = payload.episode_number
    db.update_story_director(story_slug, director_state=state)
    return {
        "episode": db.get_episode(ep["id"]),
        "scenes": db.list_scenes(ep["id"]),
        "dialogue_report": res["dialogue_report"],
        "engine": res["engine"],
        "ai_warning": res.get("ai_warning"),
    }


@app.post("/api/studio/{story_slug}/stage5/approve")
async def api_studio_stage5_approve(story_slug: str):
    updated = db.update_story_director(story_slug, current_stage="stage_6_production")
    return {"story": updated}


@app.post("/api/studio/{story_slug}/shots/{scene_id}/prepare-prompts")
async def api_studio_prepare_shot_prompts(story_slug: str, scene_id: int, payload: StudioShotPromptRequest):
    story = db.get_story_by_slug(story_slug)
    scene = db.get_scene(scene_id)
    if not story or not scene:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    chars = db.list_characters(story["id"])
    res = await asyncio.to_thread(director.prepare_shot_prompts, story, scene, chars, payload.revision_note)
    updated = db.update_scene_director(
        scene_id,
        scene_image_prompt=res["scene_image_prompt"],
        i2v_prompt=res["i2v_prompt"],
        approval_status="prompt_prepared",
    )
    return {"scene": updated, "visible_refs": res["visible_refs"], "engine": res["engine"], "ai_warning": res.get("ai_warning")}


@app.patch("/api/studio/{story_slug}/shots/{scene_id}/prompts")
async def api_studio_edit_shot_prompts(story_slug: str, scene_id: int, payload: StudioShotPromptEditRequest):
    updated = db.update_scene_director(
        scene_id,
        scene_image_prompt=payload.scene_image_prompt,
        i2v_prompt=payload.i2v_prompt,
        model_name=payload.model_name,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    return {"scene": updated}


@app.post("/api/studio/{story_slug}/shots/{scene_id}/generate-image")
async def api_studio_gen_shot_image(story_slug: str, scene_id: int):
    res = await asyncio.to_thread(_run_worker_json_task, "--gen-shot-image", str(scene_id), 240)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "สร้างภาพฉากไม่สำเร็จ"))
    return res


@app.post("/api/studio/{story_slug}/shots/{scene_id}/upload-frame")
async def api_studio_upload_shot_frame(story_slug: str, scene_id: int, image: UploadFile = File(...)):
    scene = db.get_scene(scene_id)
    if not scene:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    frame_path = db.get_scene_frame_path(scene["story_slug"], scene["episode_code"], int(scene["scene_number"]))
    with frame_path.open("wb") as fh:
        shutil.copyfileobj(image.file, fh)
    updated = db.update_scene_director(
        scene_id,
        scene_image_path=db.to_relative_path(frame_path),
        approval_status="image_generated",
    )
    return {"scene": updated}


@app.post("/api/studio/{story_slug}/shots/{scene_id}/generate-video")
async def api_studio_gen_shot_video(story_slug: str, scene_id: int):
    res = await asyncio.to_thread(_run_worker_json_task, "--gen-shot-video", str(scene_id), 540)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "สร้างวิดีโอ I2V ไม่สำเร็จ"))
    return res


@app.post("/api/studio/{story_slug}/shots/{scene_id}/approve")
async def api_studio_approve_shot(story_slug: str, scene_id: int):
    updated = db.update_scene_director(scene_id, approval_status="approved")
    if not updated:
        raise HTTPException(status_code=404, detail="ไม่พบฉากนี้")
    return {"scene": updated}


@app.get("/api/studio/{story_slug}/episodes/{episode_id}/qc")
async def api_studio_episode_qc(story_slug: str, episode_id: int):
    story = db.get_story_by_slug(story_slug)
    if not story:
        raise HTTPException(status_code=404, detail="ไม่พบโปรเจกต์")
    return director.generate_episode_qc_report(story, episode_id)


@app.get("/api/quota")
async def api_get_quota():
    summary = db.get_quota_summary()
    summary["worker_managed_running"] = _is_managed_worker_running()
    return summary


@app.get("/api/profiles")
async def api_list_profiles():
    return {"profiles": db.refresh_profile_quotas()}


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
    if payload.launch_login:
        login_pid = launch_profile_login_browser(profile["profile_name"])

    return JSONResponse(status_code=201, content={"profile": profile, "login_pid": login_pid})


@app.post("/api/profiles/{profile_id}/login")
async def api_login_profile(profile_id: int):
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


@app.post("/api/profiles/{profile_id}/sync-credits")
async def api_sync_profile_credits(profile_id: int, headed: bool = False):
    profile = db.get_profile(profile_id)
    if not profile:
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
    result = await asyncio.to_thread(_run_sync_credits_subprocess, profile["profile_name"], headed)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "ซิงก์เครดิตไม่สำเร็จ"))
    return result


@app.delete("/api/profiles/{profile_id}")
async def api_delete_profile(profile_id: int):
    if not db.delete_profile(profile_id):
        raise HTTPException(status_code=404, detail="ไม่พบโปรไฟล์ที่เลือก")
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
        host=cfg.get("host", "127.0.0.1"),
        port=int(cfg.get("port", 8000)),
        reload=True,
    )
