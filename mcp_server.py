"""FastMCP server exposing Flow Auto-Pipeline tools to external AI agents.

Exposed MCP Tools:
- list_stories
- create_story
- add_character
- add_episode_scenes
- get_quota_status
- trigger_queue_worker

Run via stdio (default for MCP clients):
    python mcp_server.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

import database as db

BASE_DIR = Path(__file__).resolve().parent
WORKER_SCRIPT = BASE_DIR / "worker.py"
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

mcp = FastMCP("flow-auto-pipeline")


@mcp.tool()
def list_stories() -> dict[str, Any]:
    """List all stories in Flow Auto-Pipeline along with character, episode, and clip counts."""
    db.init_db()
    stories = db.list_stories()
    return {
        "count": len(stories),
        "stories": stories,
    }


@mcp.tool()
def create_story(
    title: str,
    synopsis: str = "",
    aspect_ratio: str = "16:9",
    visual_style_prompt: str = "",
) -> dict[str, Any]:
    """Create a new serialized video story and initialize its local ./projects/<slug>/ folders.

    Args:
        title: Human-readable title of the story.
        synopsis: Short summary of the series plot.
        aspect_ratio: Either '16:9' (landscape) or '9:16' (vertical).
        visual_style_prompt: Consistent visual style appended to scene prompts.
    """
    db.init_db()
    story = db.create_story(
        title=title,
        synopsis=synopsis,
        aspect_ratio=aspect_ratio,
        visual_style_prompt=visual_style_prompt,
    )
    return {"created": True, "story": story}


@mcp.tool()
def add_character(
    story_slug: str,
    name: str,
    trigger_tag: str,
    image_path: str,
    appearance_notes: str = "",
) -> dict[str, Any]:
    """Add a persistent character reference to a story's Character Vault.

    Copies the reference image into ./projects/<story_slug>/characters/ if it is located
    elsewhere on disk, and registers its @trigger_tag in SQLite.

    Args:
        story_slug: Slug of the target story (from list_stories or create_story).
        name: Character display name (e.g., 'Kenji Takahashi').
        trigger_tag: Prompt trigger tag (e.g., '@hero' or 'hero').
        image_path: Local path to a pre-generated .png/.jpg/.webp character reference image.
        appearance_notes: Persistent base appearance description for continuity.
    """
    db.init_db()
    story = db.get_story_by_slug(story_slug)
    if not story:
        return {"error": f"Story '{story_slug}' not found."}

    src_path = Path(image_path).expanduser().resolve()
    if not src_path.is_file():
        return {"error": f"Reference image not found on disk: {src_path}"}

    ext = src_path.suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        return {"error": f"Unsupported image extension '{ext}'. Use .png, .jpg, .jpeg, or .webp."}

    norm_tag = db.normalize_tag(trigger_tag)
    dirs = db.ensure_story_dirs(story_slug)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", norm_tag.lstrip("@"))
    dest_path = (dirs["characters"] / f"{safe_stem}{ext}").resolve()

    if src_path != dest_path:
        shutil.copy2(src_path, dest_path)

    character = db.create_character(
        story_id=story["id"],
        name=name,
        trigger_tag=norm_tag,
        image_path=db.to_relative_path(dest_path),
        appearance_notes=appearance_notes,
    )
    return {"created": True, "character": character}


@mcp.tool()
def add_episode_scenes(
    story_slug: str,
    episode_title: str,
    scenes: list[dict[str, Any] | str],
    episode_number: int | None = None,
    default_model: str = "Omni 1.1 (10s)",
    auto_approve: bool = False,
) -> dict[str, Any]:
    """Create a new episode (EP_01, EP_02...) and populate its ordered scenes.

    Each item in `scenes` can be either a plain prompt string or an object:
      {"prompt": "@hero runs through neon rain...", "model_name": "Omni 1.1 (10s)"}

    Runs the Pre-flight Check automatically. If `auto_approve=True` and all @tags resolve
    to valid Character Vault images, immediately moves the scenes into the Drip Queue.

    Args:
        story_slug: Slug of the story.
        episode_title: Title for the episode.
        scenes: Ordered list of scene prompts or dicts with 'prompt' and optional 'model_name'.
        episode_number: Optional explicit episode number (auto-increments if omitted).
        default_model: Default Google Flow model ('Omni 1.1 (10s)', 'Veo 3.1 Lite', 'Draft 360p (10s)').
        auto_approve: If True and pre-flight tag validation passes, queue the scenes immediately.
    """
    db.init_db()
    story = db.get_story_by_slug(story_slug)
    if not story:
        return {"error": f"Story '{story_slug}' not found."}
    if not scenes:
        return {"error": "At least one scene is required."}

    episode = db.create_episode(
        story_id=story["id"],
        title=episode_title,
        episode_number=episode_number,
    )

    created_scenes: list[dict[str, Any]] = []
    for item in scenes:
        if isinstance(item, str):
            prompt = item
            model_name = default_model
        else:
            prompt = str(item.get("prompt", "")).strip()
            model_name = str(item.get("model_name") or default_model)
        if not prompt:
            continue
        created_scenes.append(
            db.create_scene(
                episode_id=episode["id"],
                prompt=prompt,
                model_name=model_name,
            )
        )

    preflight = db.run_episode_preflight(episode["id"])
    approved = False
    if auto_approve and preflight["ready_to_approve"]:
        preflight = db.approve_episode_to_queue(episode["id"])
        approved = True

    return {
        "episode": db.get_episode(episode["id"]),
        "scenes_created": len(created_scenes),
        "approved_and_queued": approved,
        "preflight": preflight,
    }


@mcp.tool()
def get_quota_status() -> dict[str, Any]:
    """Return refreshed multi-account daily quota status, queued credit demand,
    earliest profile reset countdown, and live worker status.
    """
    db.init_db()
    return db.get_quota_summary()


@mcp.tool()
def trigger_queue_worker(mode: str = "background", dry_run: bool = False) -> dict[str, Any]:
    """Trigger the Playwright queue worker to process queued scenes.

    Args:
        mode: 'background' to launch continuous worker daemon, or 'once' to process
              a single queued scene synchronously and return.
        dry_run: If True, simulates generation and quota deduction without opening Chrome.
    """
    db.init_db()
    if mode not in ("background", "once"):
        return {"error": "mode must be 'background' or 'once'."}

    cmd = [sys.executable, str(WORKER_SCRIPT)]
    if mode == "once":
        cmd.append("--once")
    if dry_run:
        cmd.append("--dry-run")

    if mode == "once":
        result = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        return {
            "mode": "once",
            "dry_run": dry_run,
            "returncode": result.returncode,
            "stdout": result.stdout[-2000:],
            "stderr": result.stderr[-2000:],
            "quota": db.get_quota_summary(),
        }

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS

    proc = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    db.set_worker_state(status="running", message=f"Worker triggered via MCP (PID {proc.pid})")
    return {
        "mode": "background",
        "dry_run": dry_run,
        "started": True,
        "pid": proc.pid,
        "quota": db.get_quota_summary(),
    }


if __name__ == "__main__":
    db.init_db()
    mcp.run()
