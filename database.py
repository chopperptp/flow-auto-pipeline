"""SQLite database schema, CRUD operations, pre-flight checks, and quota scheduling
for Flow Auto-Pipeline.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("FLOW_DB_PATH", str(BASE_DIR / "pipeline.db")))
CONFIG_PATH = BASE_DIR / "config.json"
PROJECTS_DIR = BASE_DIR / "projects"
PROFILES_DIR = BASE_DIR / "profiles"

TAG_REGEX = re.compile(r"@[A-Za-z0-9_-]+")


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return utc_now().isoformat()


def parse_iso(ts: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    if not ts:
        return None
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_countdown(seconds: int) -> str:
    """Format a positive duration in seconds as HH:MM:SS."""
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def load_config() -> dict[str, Any]:
    """Load runtime configuration from config.json."""
    with CONFIG_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_config(cfg: dict[str, Any]) -> None:
    """Persist runtime configuration back to config.json."""
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)


def get_models_config() -> dict[str, dict[str, Any]]:
    """Return model definitions from config.json."""
    return load_config().get("models", {})


def get_default_model() -> str:
    """Return the configured default model name."""
    cfg = load_config()
    default = cfg.get("default_model", "Omni 1.2 Draft 360p (10s)")
    models = cfg.get("models", {})
    if default in models:
        return default
    return next(iter(models.keys()), "Omni 1.2 Draft 360p (10s)")


def get_model_spec(model_name: str) -> dict[str, Any]:
    """Return full model spec (credit_cost, duration_seconds, resolution, flow_label)."""
    models = get_models_config()
    if model_name in models:
        spec = dict(models[model_name])
        spec["name"] = model_name
        spec["credit_cost"] = int(spec.get("credit_cost", 10))
        spec["duration_seconds"] = int(spec.get("duration_seconds", 10))
        return spec
    lowered = model_name.strip().lower()
    for name, info in models.items():
        if name.lower() == lowered or str(info.get("flow_label", "")).lower() == lowered:
            spec = dict(info)
            spec["name"] = name
            spec["credit_cost"] = int(spec.get("credit_cost", 10))
            spec["duration_seconds"] = int(spec.get("duration_seconds", 10))
            return spec
    return {
        "name": model_name,
        "credit_cost": 10,
        "duration_seconds": 10,
        "resolution": "720p",
        "flow_label": model_name,
        "description": "",
    }


def get_model_cost(model_name: str) -> int:
    """Return the credit cost for a given model name."""
    return int(get_model_spec(model_name)["credit_cost"])


def get_model_duration(model_name: str) -> int:
    """Return the clip duration in seconds for a given model name."""
    return int(get_model_spec(model_name)["duration_seconds"])


def upsert_model_config(
    name: str,
    credit_cost: int,
    duration_seconds: int,
    flow_label: str = "",
    resolution: str = "720p",
    description: str = "",
    set_as_default: bool = False,
) -> dict[str, Any]:
    """Add or update a Google Flow model entry in config.json."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("กรุณาระบุชื่อโมเดล")
    cost = max(1, int(credit_cost))
    secs = max(1, int(duration_seconds))
    cfg = load_config()
    models = cfg.setdefault("models", {})
    models[clean_name] = {
        "credit_cost": cost,
        "duration_seconds": secs,
        "resolution": resolution.strip() or "720p",
        "credits_per_second": round(cost / secs, 2),
        "flow_label": flow_label.strip() or clean_name,
        "description": description.strip() or f"{secs} วินาที = {cost} เครดิต/ช็อต",
    }
    if set_as_default:
        cfg["default_model"] = clean_name
    save_config(cfg)
    return models[clean_name]


def delete_model_config(name: str) -> bool:
    """Remove a custom model from config.json (keeps at least 1 model)."""
    cfg = load_config()
    models = cfg.get("models", {})
    if name not in models or len(models) <= 1:
        return False
    del models[name]
    if cfg.get("default_model") == name:
        cfg["default_model"] = next(iter(models.keys()))
    save_config(cfg)
    return True


def update_ai_planner_settings(gemini_api_key: str | None = None, gemini_model: str | None = None) -> dict[str, Any]:
    """Update Gemini AI planner settings in config.json."""
    cfg = load_config()
    ai_cfg = cfg.setdefault("ai_planner", {"gemini_api_key": "", "gemini_model": "gemini-3.5-flash-lite"})
    if gemini_api_key is not None:
        ai_cfg["gemini_api_key"] = gemini_api_key.strip()
    if gemini_model is not None and gemini_model.strip():
        ai_cfg["gemini_model"] = gemini_model.strip()
    save_config(cfg)
    return ai_cfg


def get_quota_settings() -> tuple[int, timedelta]:
    """Return (daily_credits_per_profile, reset_window_timedelta)."""
    quota_cfg = load_config().get("quota", {})
    daily_limit = int(quota_cfg.get("daily_credits_per_profile", 50))
    reset_hours = int(quota_cfg.get("reset_hours", 24))
    buffer_minutes = int(quota_cfg.get("reset_buffer_minutes", 5))
    return daily_limit, timedelta(hours=reset_hours, minutes=buffer_minutes)


def slugify(text: str) -> str:
    """Convert arbitrary text into a clean filesystem-safe slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "story"


def normalize_tag(tag: str) -> str:
    """Normalize a character trigger tag to lowercase with a single leading @."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", tag.strip().lstrip("@"))
    if not cleaned:
        raise ValueError("Trigger tag must contain letters, numbers, underscores, or hyphens.")
    return f"@{cleaned.lower()}"


def extract_character_tags(prompt: str) -> list[str]:
    """Extract unique @character_tags mentioned in a scene prompt (preserving order)."""
    seen: set[str] = set()
    tags: list[str] = []
    for match in TAG_REGEX.findall(prompt or ""):
        normalized = match.lower()
        if normalized not in seen:
            seen.add(normalized)
            tags.append(normalized)
    return tags


def ensure_story_dirs(story_slug: str) -> dict[str, Path]:
    """Create and return the local directory paths for a story."""
    story_root = PROJECTS_DIR / story_slug
    chars_dir = story_root / "characters"
    episodes_dir = story_root / "episodes"
    chars_dir.mkdir(parents=True, exist_ok=True)
    episodes_dir.mkdir(parents=True, exist_ok=True)
    return {
        "root": story_root,
        "characters": chars_dir,
        "episodes": episodes_dir,
    }


def ensure_episode_dirs(story_slug: str, episode_code: str) -> dict[str, Path]:
    """Create and return the local directory paths for an episode (outputs + still frames)."""
    ensure_story_dirs(story_slug)
    ep_root = PROJECTS_DIR / story_slug / "episodes" / episode_code
    outputs_dir = ep_root / "outputs"
    frames_dir = ep_root / "frames"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    return {"root": ep_root, "outputs": outputs_dir, "frames": frames_dir}


def get_scene_frame_path(story_slug: str, episode_code: str, scene_number: int) -> Path:
    """Return the canonical still-frame PNG path for a scene (I2V starting image)."""
    dirs = ensure_episode_dirs(story_slug, episode_code)
    return dirs["frames"] / f"scene_{scene_number:02d}_frame.png"


def get_scene_output_path(story_slug: str, episode_code: str, scene_number: int) -> Path:
    """Return the canonical output MP4 path for a scene."""
    dirs = ensure_episode_dirs(story_slug, episode_code)
    return dirs["outputs"] / f"scene_{scene_number:02d}.mp4"


def resolve_project_path(stored_path: str | None) -> Path | None:
    """Resolve a stored relative or absolute path to an absolute Path."""
    if not stored_path:
        return None
    path = Path(stored_path)
    if path.is_absolute():
        return path
    return (BASE_DIR / path).resolve()


def to_relative_path(path: Path) -> str:
    """Store paths relative to BASE_DIR with forward slashes for portability."""
    try:
        return path.resolve().relative_to(BASE_DIR.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection configured with WAL mode and foreign keys."""
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Initialize SQLite tables, base folders, and default profile."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    daily_limit, _ = get_quota_settings()
    now = utc_now_iso()

    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                synopsis TEXT NOT NULL DEFAULT '',
                aspect_ratio TEXT NOT NULL DEFAULT '16:9',
                visual_style_prompt TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                trigger_tag TEXT NOT NULL,
                image_path TEXT NOT NULL,
                appearance_notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE,
                UNIQUE (story_id, trigger_tag)
            );

            CREATE TABLE IF NOT EXISTS episodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_id INTEGER NOT NULL,
                episode_number INTEGER NOT NULL,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                created_at TEXT NOT NULL,
                FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE,
                UNIQUE (story_id, episode_number)
            );

            CREATE TABLE IF NOT EXISTS scenes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                episode_id INTEGER NOT NULL,
                scene_number INTEGER NOT NULL,
                prompt TEXT NOT NULL,
                character_tags TEXT NOT NULL DEFAULT '[]',
                model_name TEXT NOT NULL DEFAULT 'Omni 1.1 (10s)',
                credit_cost INTEGER NOT NULL DEFAULT 15,
                status TEXT NOT NULL DEFAULT 'draft',
                output_path TEXT,
                assigned_profile TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE,
                UNIQUE (episode_id, scene_number)
            );

            CREATE TABLE IF NOT EXISTS profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_name TEXT UNIQUE NOT NULL,
                user_data_dir TEXT NOT NULL,
                credits_remaining INTEGER NOT NULL DEFAULT 50,
                daily_limit INTEGER NOT NULL DEFAULT 50,
                last_reset_at TEXT,
                account_email TEXT,
                last_synced_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS worker_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                status TEXT NOT NULL DEFAULT 'idle',
                current_scene_id INTEGER,
                active_profile TEXT,
                next_reset_at TEXT,
                message TEXT NOT NULL DEFAULT 'Worker idle',
                updated_at TEXT NOT NULL
            );
            """
        )

        # Lightweight schema migration for existing pipeline.db files
        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(profiles)").fetchall()
        }
        if "account_email" not in existing_cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN account_email TEXT")
        if "last_synced_at" not in existing_cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN last_synced_at TEXT")

        story_cols = {row["name"] for row in conn.execute("PRAGMA table_info(stories)").fetchall()}
        if "default_model" not in story_cols:
            conn.execute("ALTER TABLE stories ADD COLUMN default_model TEXT NOT NULL DEFAULT 'Veo 3.1 Lite 720p (8s)'")
        if "genre" not in story_cols:
            conn.execute("ALTER TABLE stories ADD COLUMN genre TEXT NOT NULL DEFAULT 'ดราม่า'")
        if "current_stage" not in story_cols:
            conn.execute("ALTER TABLE stories ADD COLUMN current_stage TEXT NOT NULL DEFAULT 'stage_1_concepts'")
        if "director_state" not in story_cols:
            conn.execute("ALTER TABLE stories ADD COLUMN director_state TEXT NOT NULL DEFAULT '{}'")

        char_cols = {row["name"] for row in conn.execute("PRAGMA table_info(characters)").fetchall()}
        if "char_code" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN char_code TEXT NOT NULL DEFAULT ''")
        if "bible_json" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN bible_json TEXT NOT NULL DEFAULT '{}'")
        if "costume_options_json" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN costume_options_json TEXT NOT NULL DEFAULT '[]'")
        if "approved_costume" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN approved_costume TEXT NOT NULL DEFAULT ''")
        if "reference_prompt" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN reference_prompt TEXT NOT NULL DEFAULT ''")
        if "approval_status" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'planned'")

        ep_cols = {row["name"] for row in conn.execute("PRAGMA table_info(episodes)").fetchall()}
        if "target_duration_seconds" not in ep_cols:
            conn.execute("ALTER TABLE episodes ADD COLUMN target_duration_seconds INTEGER NOT NULL DEFAULT 0")
        if "outline_json" not in ep_cols:
            conn.execute("ALTER TABLE episodes ADD COLUMN outline_json TEXT NOT NULL DEFAULT '{}'")

        sc_cols = {row["name"] for row in conn.execute("PRAGMA table_info(scenes)").fetchall()}
        if "duration_seconds" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN duration_seconds INTEGER NOT NULL DEFAULT 8")
        if "shot_meta_json" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN shot_meta_json TEXT NOT NULL DEFAULT '{}'")
        if "scene_image_prompt" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN scene_image_prompt TEXT NOT NULL DEFAULT ''")
        if "i2v_prompt" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN i2v_prompt TEXT NOT NULL DEFAULT ''")
        if "scene_image_path" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN scene_image_path TEXT")
        if "approval_status" not in sc_cols:
            conn.execute("ALTER TABLE scenes ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'planned'")

        # Ensure singleton worker_state row exists
        conn.execute(
            """
            INSERT OR IGNORE INTO worker_state (id, status, message, updated_at)
            VALUES (1, 'idle', 'Worker not started', ?)
            """,
            (now,),
        )

        # Seed existing profile directories or default profile_1
        existing_count = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        if existing_count == 0:
            discovered = sorted(
                p for p in PROFILES_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")
            )
            if discovered:
                for p in discovered:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO profiles
                            (profile_name, user_data_dir, credits_remaining, daily_limit, is_active, created_at)
                        VALUES (?, ?, ?, ?, 1, ?)
                        """,
                        (p.name, to_relative_path(p), daily_limit, daily_limit, now),
                    )
            else:
                default_dir = PROFILES_DIR / "profile_1"
                default_dir.mkdir(parents=True, exist_ok=True)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO profiles
                        (profile_name, user_data_dir, credits_remaining, daily_limit, is_active, created_at)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    ("profile_1", to_relative_path(default_dir), daily_limit, daily_limit, now),
                )


# ---------------------------------------------------------------------------
# Stories CRUD
# ---------------------------------------------------------------------------

def sync_stories_from_folders() -> int:
    """Discover any story folders under ./projects/ not yet registered in SQLite."""
    added = 0
    if not PROJECTS_DIR.exists():
        return 0
    now = utc_now_iso()
    with get_conn() as conn:
        for child in sorted(PROJECTS_DIR.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            slug = slugify(child.name)
            row = conn.execute("SELECT id FROM stories WHERE slug = ?", (slug,)).fetchone()
            if not row:
                title = child.name.replace("-", " ").replace("_", " ").title()
                conn.execute(
                    """
                    INSERT INTO stories (slug, title, synopsis, aspect_ratio, visual_style_prompt, created_at)
                    VALUES (?, ?, '', '16:9', '', ?)
                    """,
                    (slug, title, now),
                )
                ensure_story_dirs(slug)
                added += 1
    return added


def list_stories() -> list[dict[str, Any]]:
    """List all stories with character, episode, and scene counts."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                s.*,
                (SELECT COUNT(*) FROM characters c WHERE c.story_id = s.id) AS character_count,
                (SELECT COUNT(*) FROM episodes e WHERE e.story_id = s.id) AS episode_count,
                (SELECT COUNT(*) FROM scenes sc
                    JOIN episodes e ON e.id = sc.episode_id
                    WHERE e.story_id = s.id) AS scene_count,
                (SELECT COUNT(*) FROM scenes sc
                    JOIN episodes e ON e.id = sc.episode_id
                    WHERE e.story_id = s.id AND sc.status = 'completed') AS completed_scenes
            FROM stories s
            ORDER BY s.created_at DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def get_story_by_slug(story_slug: str) -> dict[str, Any] | None:
    """Fetch a single story by its slug."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM stories WHERE slug = ?", (story_slug,)).fetchone()
    return dict(row) if row else None


def get_story_by_id(story_id: int) -> dict[str, Any] | None:
    """Fetch a single story by its ID."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM stories WHERE id = ?", (story_id,)).fetchone()
    return dict(row) if row else None


def create_story(
    title: str,
    synopsis: str = "",
    aspect_ratio: str = "16:9",
    visual_style_prompt: str = "",
    default_model: str | None = None,
) -> dict[str, Any]:
    """Create a new story record and initialize its project directories."""
    title = title.strip()
    if not title:
        raise ValueError("Story title is required.")
    if aspect_ratio not in ("16:9", "9:16"):
        raise ValueError("Aspect ratio must be '16:9' or '9:16'.")

    chosen_model = default_model or get_default_model()
    base_slug = slugify(title)
    now = utc_now_iso()

    with get_conn() as conn:
        slug = base_slug
        suffix = 2
        while conn.execute("SELECT 1 FROM stories WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base_slug}-{suffix}"
            suffix += 1

        cursor = conn.execute(
            """
            INSERT INTO stories (slug, title, synopsis, aspect_ratio, visual_style_prompt, default_model, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (slug, title, synopsis.strip(), aspect_ratio, visual_style_prompt.strip(), chosen_model, now),
        )
        story_id = cursor.lastrowid

    ensure_story_dirs(slug)
    return get_story_by_id(story_id)  # type: ignore[return-value]


def update_story(
    story_slug: str,
    title: str | None = None,
    synopsis: str | None = None,
    aspect_ratio: str | None = None,
    visual_style_prompt: str | None = None,
) -> dict[str, Any] | None:
    """Update editable fields of a story."""
    story = get_story_by_slug(story_slug)
    if not story:
        return None
    new_title = title.strip() if title is not None else story["title"]
    new_synopsis = synopsis.strip() if synopsis is not None else story["synopsis"]
    new_ratio = aspect_ratio if aspect_ratio in ("16:9", "9:16") else story["aspect_ratio"]
    new_style = (
        visual_style_prompt.strip()
        if visual_style_prompt is not None
        else story["visual_style_prompt"]
    )

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE stories
            SET title = ?, synopsis = ?, aspect_ratio = ?, visual_style_prompt = ?
            WHERE id = ?
            """,
            (new_title, new_synopsis, new_ratio, new_style, story["id"]),
        )
    return get_story_by_slug(story_slug)


def delete_story(story_slug: str, delete_files: bool = True) -> dict[str, Any] | None:
    """Delete a story (cascading characters, episodes, scenes) and optionally its folder."""
    story = get_story_by_slug(story_slug)
    if not story:
        return None

    with get_conn() as conn:
        conn.execute("DELETE FROM stories WHERE id = ?", (story["id"],))

    if delete_files:
        story_dir = (PROJECTS_DIR / story["slug"]).resolve()
        projects_root = PROJECTS_DIR.resolve()
        if story_dir != projects_root and projects_root in story_dir.parents and story_dir.exists():
            shutil.rmtree(story_dir, ignore_errors=True)

    return story


def create_story_from_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Persist a complete AI-generated drama plan (story, characters, episodes, and exact shots)."""
    title = str(plan.get("title", "")).strip()
    if not title:
        raise ValueError("กรุณาระบุชื่อละคร")

    aspect_ratio = plan.get("aspect_ratio", "16:9")
    if aspect_ratio not in ("16:9", "9:16"):
        aspect_ratio = "16:9"

    default_model = str(plan.get("model_name") or get_default_model())
    story = create_story(
        title=title,
        synopsis=str(plan.get("synopsis", "")),
        aspect_ratio=aspect_ratio,
        visual_style_prompt=str(plan.get("visual_style_prompt", "")),
        default_model=default_model,
    )

    created_characters: list[dict[str, Any]] = []
    seen_tags: set[str] = set()
    for ch in plan.get("characters", []):
        name = str(ch.get("name", "")).strip()
        raw_tag = str(ch.get("trigger_tag", "")).strip()
        if not name or not raw_tag:
            continue
        try:
            tag = normalize_tag(raw_tag)
        except ValueError:
            continue
        if tag in seen_tags:
            continue
        seen_tags.add(tag)
        notes = str(ch.get("appearance_notes", "")).strip()
        img_prompt = str(ch.get("image_prompt", "")).strip()
        full_notes = notes
        if img_prompt and img_prompt not in notes:
            full_notes = f"{notes}\n\n[Prompt สร้างภาพตัวละคร]: {img_prompt}" if notes else f"[Prompt สร้างภาพตัวละคร]: {img_prompt}"
        created_characters.append(
            create_character(
                story_id=story["id"],
                name=name,
                trigger_tag=tag,
                image_path="",
                appearance_notes=full_notes,
            )
        )

    created_episodes: list[dict[str, Any]] = []
    total_scenes = 0
    total_credits = 0
    total_duration = 0

    for idx, ep in enumerate(plan.get("episodes", []), start=1):
        ep_num = int(ep.get("episode_number") or idx)
        ep_title = str(ep.get("title") or f"ตอนที่ {ep_num:02d}").strip()
        ep_model = str(ep.get("model_name") or default_model)
        target_dur = int(ep.get("target_duration_seconds") or 0)

        ep_rec = create_episode(
            story_id=story["id"],
            title=ep_title,
            episode_number=ep_num,
            target_duration_seconds=target_dur,
        )
        ep_scenes = []
        for s_idx, shot in enumerate(ep.get("shots", []), start=1):
            if isinstance(shot, str):
                prompt = shot.strip()
                shot_model = ep_model
            else:
                prompt = str(shot.get("prompt", "")).strip()
                shot_model = str(shot.get("model_name") or ep_model)
            if not prompt:
                continue
            sc = create_scene(
                episode_id=ep_rec["id"],
                prompt=prompt,
                model_name=shot_model,
                scene_number=s_idx,
            )
            ep_scenes.append(sc)
            total_scenes += 1
            total_credits += int(sc["credit_cost"])
            total_duration += int(sc.get("duration_seconds") or get_model_duration(shot_model))

        created_episodes.append({"episode": ep_rec, "scene_count": len(ep_scenes)})

    return {
        "story": story,
        "characters_created": len(created_characters),
        "episodes_created": len(created_episodes),
        "scenes_created": total_scenes,
        "total_duration_seconds": total_duration,
        "total_credits": total_credits,
    }


# ---------------------------------------------------------------------------
# Character Vault CRUD
# ---------------------------------------------------------------------------

def list_characters(story_id: int) -> list[dict[str, Any]]:
    """List all characters in a story's Character Vault with file existence check."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM characters WHERE story_id = ? ORDER BY created_at ASC",
            (story_id,),
        ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        resolved = resolve_project_path(item["image_path"])
        item["file_exists"] = bool(resolved and resolved.is_file())
        item["abs_image_path"] = str(resolved) if resolved else ""
        try:
            item["bible"] = json.loads(item.get("bible_json") or "{}")
        except json.JSONDecodeError:
            item["bible"] = {}
        try:
            item["costume_options"] = json.loads(item.get("costume_options_json") or "[]")
        except json.JSONDecodeError:
            item["costume_options"] = []
        result.append(item)
    return result


def get_character(character_id: int) -> dict[str, Any] | None:
    """Fetch a single character by ID."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    resolved = resolve_project_path(item["image_path"])
    item["file_exists"] = bool(resolved and resolved.is_file())
    item["abs_image_path"] = str(resolved) if resolved else ""
    try:
        item["bible"] = json.loads(item.get("bible_json") or "{}")
    except json.JSONDecodeError:
        item["bible"] = {}
    try:
        item["costume_options"] = json.loads(item.get("costume_options_json") or "[]")
    except json.JSONDecodeError:
        item["costume_options"] = []
    return item


def create_character(
    story_id: int,
    name: str,
    trigger_tag: str,
    image_path: str,
    appearance_notes: str = "",
) -> dict[str, Any]:
    """Add or replace a character reference in the story's Character Vault."""
    name = name.strip()
    if not name:
        raise ValueError("Character name is required.")
    tag = normalize_tag(trigger_tag)
    now = utc_now_iso()

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM characters WHERE story_id = ? AND trigger_tag = ?",
            (story_id, tag),
        ).fetchone()
        if existing:
            raise ValueError(f"Trigger tag {tag} already exists in this story.")
        cur = conn.execute(
            """
            INSERT INTO characters (story_id, name, trigger_tag, image_path, appearance_notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (story_id, name, tag, image_path, appearance_notes.strip(), now),
        )
        char_id = cur.lastrowid

    return get_character(char_id)  # type: ignore[return-value]


def get_director_state(story_slug: str) -> dict[str, Any]:
    """Parse and return the Director Studio JSON state for a story."""
    story = get_story_by_slug(story_slug)
    if not story:
        return {}
    try:
        return json.loads(story.get("director_state") or "{}")
    except json.JSONDecodeError:
        return {}


def update_story_director(
    story_slug: str,
    *,
    title: str | None = None,
    synopsis: str | None = None,
    aspect_ratio: str | None = None,
    visual_style_prompt: str | None = None,
    default_model: str | None = None,
    genre: str | None = None,
    current_stage: str | None = None,
    director_state: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Update story fields and Director Studio state atomically."""
    story = get_story_by_slug(story_slug)
    if not story:
        return None
    new_title = title.strip() if title is not None else story["title"]
    new_synopsis = synopsis.strip() if synopsis is not None else story["synopsis"]
    new_ratio = aspect_ratio if aspect_ratio in ("16:9", "9:16") else story["aspect_ratio"]
    new_style = visual_style_prompt.strip() if visual_style_prompt is not None else story["visual_style_prompt"]
    new_model = default_model if default_model is not None else story.get("default_model", get_default_model())
    new_genre = genre if genre is not None else story.get("genre", "ดราม่า")
    new_stage = current_stage if current_stage is not None else story.get("current_stage", "stage_1_concepts")
    new_state = (
        json.dumps(director_state, ensure_ascii=False)
        if director_state is not None
        else (story.get("director_state") or "{}")
    )

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE stories
            SET title = ?, synopsis = ?, aspect_ratio = ?, visual_style_prompt = ?,
                default_model = ?, genre = ?, current_stage = ?, director_state = ?
            WHERE id = ?
            """,
            (new_title, new_synopsis, new_ratio, new_style, new_model, new_genre, new_stage, new_state, story["id"]),
        )
    return get_story_by_slug(story_slug)


def update_character_director(
    character_id: int,
    *,
    char_code: str | None = None,
    name: str | None = None,
    appearance_notes: str | None = None,
    bible: dict[str, Any] | None = None,
    costume_options: list[dict[str, Any]] | None = None,
    approved_costume: str | None = None,
    reference_prompt: str | None = None,
    approval_status: str | None = None,
    image_path: str | None = None,
) -> dict[str, Any] | None:
    """Update Director Studio fields on a character."""
    char = get_character(character_id)
    if not char:
        return None
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE characters
            SET char_code = ?, name = ?, appearance_notes = ?, bible_json = ?,
                costume_options_json = ?, approved_costume = ?, reference_prompt = ?,
                approval_status = ?, image_path = ?
            WHERE id = ?
            """,
            (
                char_code if char_code is not None else char.get("char_code", ""),
                name if name is not None else char["name"],
                appearance_notes if appearance_notes is not None else char["appearance_notes"],
                json.dumps(bible, ensure_ascii=False) if bible is not None else (char.get("bible_json") or "{}"),
                json.dumps(costume_options, ensure_ascii=False) if costume_options is not None else (char.get("costume_options_json") or "[]"),
                approved_costume if approved_costume is not None else char.get("approved_costume", ""),
                reference_prompt if reference_prompt is not None else char.get("reference_prompt", ""),
                approval_status if approval_status is not None else char.get("approval_status", "planned"),
                image_path if image_path is not None else char["image_path"],
                character_id,
            ),
        )
    return get_character(character_id)


def update_scene_director(
    scene_id: int,
    *,
    prompt: str | None = None,
    model_name: str | None = None,
    shot_meta: dict[str, Any] | None = None,
    scene_image_prompt: str | None = None,
    i2v_prompt: str | None = None,
    scene_image_path: str | None = None,
    approval_status: str | None = None,
    status: str | None = None,
) -> dict[str, Any] | None:
    """Update Director Studio screenplay, still-image prompt, I2V prompt, and approval status."""
    sc = get_scene(scene_id)
    if not sc:
        return None
    new_prompt = prompt.strip() if prompt is not None else sc["prompt"]
    new_model = model_name if model_name is not None else sc["model_name"]
    spec = get_model_spec(new_model)
    new_tags = extract_character_tags(new_prompt)
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE scenes
            SET prompt = ?, character_tags = ?, model_name = ?, credit_cost = ?, duration_seconds = ?,
                shot_meta_json = ?, scene_image_prompt = ?, i2v_prompt = ?,
                scene_image_path = ?, approval_status = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_prompt,
                json.dumps(new_tags),
                new_model,
                int(spec["credit_cost"]),
                int(spec["duration_seconds"]),
                json.dumps(shot_meta, ensure_ascii=False) if shot_meta is not None else (sc.get("shot_meta_json") or "{}"),
                scene_image_prompt if scene_image_prompt is not None else sc.get("scene_image_prompt", ""),
                i2v_prompt if i2v_prompt is not None else sc.get("i2v_prompt", ""),
                scene_image_path if scene_image_path is not None else sc.get("scene_image_path"),
                approval_status if approval_status is not None else sc.get("approval_status", "planned"),
                status if status is not None else sc["status"],
                now,
                scene_id,
            ),
        )
    refresh_episode_status(sc["episode_id"])
    return get_scene(scene_id)


def update_character_image(character_id: int, image_path: str) -> dict[str, Any] | None:
    """Attach or replace the reference image file path for an existing character."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE characters SET image_path = ? WHERE id = ?",
            (image_path, character_id),
        )
        if cur.rowcount == 0:
            return None
    return get_character(character_id)


def delete_character(character_id: int) -> bool:
    """Delete a character from the vault."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM characters WHERE id = ?", (character_id,))
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Episodes & Scenes CRUD
# ---------------------------------------------------------------------------

def list_episodes(story_id: int) -> list[dict[str, Any]]:
    """List all episodes for a story with aggregated scene progress, duration, and credits."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                e.*,
                (SELECT COUNT(*) FROM scenes sc WHERE sc.episode_id = e.id) AS total_scenes,
                (SELECT COUNT(*) FROM scenes sc WHERE sc.episode_id = e.id AND sc.status = 'completed') AS completed_scenes,
                (SELECT COUNT(*) FROM scenes sc WHERE sc.episode_id = e.id AND sc.status = 'queued') AS queued_scenes,
                (SELECT COUNT(*) FROM scenes sc WHERE sc.episode_id = e.id AND sc.status = 'failed') AS failed_scenes,
                (SELECT COALESCE(SUM(sc.credit_cost), 0) FROM scenes sc WHERE sc.episode_id = e.id) AS total_credits,
                (SELECT COALESCE(SUM(sc.duration_seconds), 0) FROM scenes sc WHERE sc.episode_id = e.id) AS total_duration_seconds
            FROM episodes e
            WHERE e.story_id = ?
            ORDER BY e.episode_number ASC
            """,
            (story_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_episode(episode_id: int) -> dict[str, Any] | None:
    """Fetch an episode along with parent story slug and title."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT e.*, s.slug AS story_slug, s.title AS story_title,
                   s.aspect_ratio AS story_aspect_ratio,
                   s.visual_style_prompt AS story_visual_style_prompt
            FROM episodes e
            JOIN stories s ON s.id = e.story_id
            WHERE e.id = ?
            """,
            (episode_id,),
        ).fetchone()
    return dict(row) if row else None


def create_episode(
    story_id: int,
    title: str = "",
    episode_number: int | None = None,
    target_duration_seconds: int = 0,
) -> dict[str, Any]:
    """Create a new episode (EP_01, EP_02...) and its outputs directory."""
    story = get_story_by_id(story_id)
    if not story:
        raise ValueError("Story not found.")

    now = utc_now_iso()
    with get_conn() as conn:
        if episode_number is None:
            row = conn.execute(
                "SELECT COALESCE(MAX(episode_number), 0) + 1 AS next_num FROM episodes WHERE story_id = ?",
                (story_id,),
            ).fetchone()
            episode_number = int(row["next_num"])
        code = f"EP_{episode_number:02d}"
        ep_title = title.strip() or f"ตอนที่ {episode_number:02d}"
        cur = conn.execute(
            """
            INSERT INTO episodes (story_id, episode_number, code, title, target_duration_seconds, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'draft', ?)
            """,
            (story_id, episode_number, code, ep_title, max(0, int(target_duration_seconds)), now),
        )
        episode_id = cur.lastrowid

    ensure_episode_dirs(story["slug"], code)
    return get_episode(episode_id)  # type: ignore[return-value]


def delete_episode(episode_id: int) -> bool:
    """Delete an episode and its scenes."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM episodes WHERE id = ?", (episode_id,))
        return cur.rowcount > 0


def refresh_episode_status(episode_id: int) -> str:
    """Recalculate episode status from its constituent scene statuses."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT status FROM scenes WHERE episode_id = ?",
            (episode_id,),
        ).fetchall()
        statuses = [r["status"] for r in rows]
        if not statuses:
            new_status = "draft"
        elif all(s == "completed" for s in statuses):
            new_status = "completed"
        elif any(s == "processing" for s in statuses):
            new_status = "processing"
        elif any(s == "queued" for s in statuses):
            new_status = "queued"
        elif any(s == "failed" for s in statuses):
            new_status = "partial_failed"
        else:
            new_status = "draft"

        conn.execute("UPDATE episodes SET status = ? WHERE id = ?", (new_status, episode_id))
        return new_status


def _hydrate_scene(row: sqlite3.Row, char_map: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Convert a scene SQLite Row into a rich dictionary with resolved character mappings."""
    scene = dict(row)
    try:
        tags = json.loads(scene.get("character_tags") or "[]")
    except json.JSONDecodeError:
        tags = []
    # Always keep auto-extracted tags in sync with prompt
    extracted = extract_character_tags(scene.get("prompt", ""))
    merged_tags: list[str] = []
    for t in [*extracted, *tags]:
        norm = t.lower()
        if norm not in merged_tags:
            merged_tags.append(norm)
    scene["character_tags"] = merged_tags

    if scene.get("output_path"):
        out_path = resolve_project_path(scene["output_path"])
        scene["output_exists"] = bool(out_path and out_path.is_file())
    else:
        scene["output_exists"] = False

    if scene.get("scene_image_path"):
        frame_path = resolve_project_path(scene["scene_image_path"])
        scene["frame_exists"] = bool(frame_path and frame_path.is_file())
        scene["abs_scene_image_path"] = str(frame_path) if frame_path else ""
    else:
        scene["frame_exists"] = False
        scene["abs_scene_image_path"] = ""

    try:
        scene["shot_meta"] = json.loads(scene.get("shot_meta_json") or "{}")
    except json.JSONDecodeError:
        scene["shot_meta"] = {}

    if char_map is not None:
        resolved_chars = []
        missing_tags = []
        for tag in merged_tags:
            char = char_map.get(tag)
            if char and char["file_exists"]:
                resolved_chars.append(char)
            elif char:
                missing_tags.append({"tag": tag, "reason": "Reference image file missing on disk"})
            else:
                missing_tags.append({"tag": tag, "reason": "Tag not found in Character Vault"})
        scene["resolved_characters"] = resolved_chars
        scene["missing_tags"] = missing_tags
    return scene


def list_scenes(episode_id: int) -> list[dict[str, Any]]:
    """List ordered scenes for an episode with resolved Character Vault links."""
    episode = get_episode(episode_id)
    if not episode:
        return []
    characters = list_characters(episode["story_id"])
    char_map = {c["trigger_tag"].lower(): c for c in characters}

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scenes WHERE episode_id = ? ORDER BY scene_number ASC",
            (episode_id,),
        ).fetchall()
    return [_hydrate_scene(r, char_map) for r in rows]


def get_scene(scene_id: int) -> dict[str, Any] | None:
    """Fetch a single scene with full episode, story, and character image resolution."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT sc.*, e.code AS episode_code, e.episode_number, e.title AS episode_title,
                   e.story_id, s.slug AS story_slug, s.title AS story_title,
                   s.aspect_ratio AS story_aspect_ratio,
                   s.visual_style_prompt AS story_visual_style_prompt
            FROM scenes sc
            JOIN episodes e ON e.id = sc.episode_id
            JOIN stories s ON s.id = e.story_id
            WHERE sc.id = ?
            """,
            (scene_id,),
        ).fetchone()
    if not row:
        return None
    characters = list_characters(row["story_id"])
    char_map = {c["trigger_tag"].lower(): c for c in characters}
    return _hydrate_scene(row, char_map)


def create_scene(
    episode_id: int,
    prompt: str,
    model_name: str | None = None,
    scene_number: int | None = None,
    extra_tags: list[str] | None = None,
    status: str = "draft",
) -> dict[str, Any]:
    """Add an ordered scene to an episode, auto-detecting @character_tags, duration, and credit cost."""
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("Scene prompt cannot be empty.")

    chosen_model = model_name or get_default_model()
    spec = get_model_spec(chosen_model)
    credit_cost = int(spec["credit_cost"])
    duration_seconds = int(spec["duration_seconds"])
    tags = extract_character_tags(prompt)
    if extra_tags:
        for t in extra_tags:
            norm = normalize_tag(t)
            if norm not in tags:
                tags.append(norm)

    now = utc_now_iso()
    with get_conn() as conn:
        if scene_number is None:
            row = conn.execute(
                "SELECT COALESCE(MAX(scene_number), 0) + 1 AS next_num FROM scenes WHERE episode_id = ?",
                (episode_id,),
            ).fetchone()
            scene_number = int(row["next_num"])

        cur = conn.execute(
            """
            INSERT INTO scenes
                (episode_id, scene_number, prompt, character_tags, model_name, credit_cost, duration_seconds, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                episode_id,
                scene_number,
                prompt,
                json.dumps(tags),
                chosen_model,
                credit_cost,
                duration_seconds,
                status,
                now,
                now,
            ),
        )
        scene_id = cur.lastrowid

    refresh_episode_status(episode_id)
    return get_scene(scene_id)  # type: ignore[return-value]


def update_scene(
    scene_id: int,
    prompt: str | None = None,
    model_name: str | None = None,
    scene_number: int | None = None,
    status: str | None = None,
) -> dict[str, Any] | None:
    """Update a scene's prompt, model, duration, number, or status."""
    existing = get_scene(scene_id)
    if not existing:
        return None

    new_prompt = prompt.strip() if prompt is not None else existing["prompt"]
    new_model = model_name if model_name is not None else existing["model_name"]
    spec = get_model_spec(new_model)
    new_cost = int(spec["credit_cost"])
    new_duration = int(spec["duration_seconds"])
    new_num = scene_number if scene_number is not None else existing["scene_number"]
    new_status = status if status is not None else existing["status"]
    new_tags = extract_character_tags(new_prompt)
    now = utc_now_iso()

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE scenes
            SET prompt = ?, character_tags = ?, model_name = ?, credit_cost = ?,
                duration_seconds = ?, scene_number = ?, status = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_prompt,
                json.dumps(new_tags),
                new_model,
                new_cost,
                new_duration,
                new_num,
                new_status,
                now,
                scene_id,
            ),
        )

    refresh_episode_status(existing["episode_id"])
    return get_scene(scene_id)


def update_scene_status(
    scene_id: int,
    status: str,
    output_path: str | None = None,
    assigned_profile: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any] | None:
    """Update execution state of a scene during worker processing."""
    existing = get_scene(scene_id)
    if not existing:
        return None
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE scenes
            SET status = ?,
                output_path = COALESCE(?, output_path),
                assigned_profile = COALESCE(?, assigned_profile),
                error_message = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (status, output_path, assigned_profile, error_message, now, scene_id),
        )
    refresh_episode_status(existing["episode_id"])
    return get_scene(scene_id)


def delete_scene(scene_id: int) -> bool:
    """Delete a scene and refresh parent episode status."""
    existing = get_scene(scene_id)
    if not existing:
        return False
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM scenes WHERE id = ?", (scene_id,))
        deleted = cur.rowcount > 0
    if deleted:
        refresh_episode_status(existing["episode_id"])
    return deleted


def parse_script_to_scenes(script_text: str) -> list[str]:
    """Parse a pasted multi-line script into individual scene prompts.

    Supports either blank-line separated blocks or line-by-line scenes (stripping
    optional prefixes like 'Scene 1:', '1.', or '- ').
    """
    raw = script_text.strip()
    if not raw:
        return []

    # Split by blank lines if multi-paragraph, otherwise by single lines
    if "\n\n" in raw:
        chunks = [block.strip() for block in re.split(r"\n\s*\n", raw) if block.strip()]
    else:
        chunks = [line.strip() for line in raw.splitlines() if line.strip()]

    cleaned: list[str] = []
    for chunk in chunks:
        # Strip leading "Scene 01:", "1.", "1)", or "- "
        prompt = re.sub(r"^(?:scene\s*\d+\s*[:.-]\s*|\d+\s*[.):-]\s*|[-*]\s+)", "", chunk, flags=re.IGNORECASE).strip()
        if prompt:
            cleaned.append(prompt)
    return cleaned


def import_scenes_from_script(
    episode_id: int,
    script_text: str,
    model_name: str | None = None,
) -> list[dict[str, Any]]:
    """Parse script text and create ordered scenes in the given episode."""
    prompts = parse_script_to_scenes(script_text)
    created: list[dict[str, Any]] = []
    for prompt in prompts:
        created.append(create_scene(episode_id=episode_id, prompt=prompt, model_name=model_name))
    return created


# ---------------------------------------------------------------------------
# Pre-flight Check & Queue Approval
# ---------------------------------------------------------------------------

def run_episode_preflight(episode_id: int) -> dict[str, Any]:
    """Validate an episode before adding its scenes to the generation queue.

    Verifies:
    1. Every @character_tag referenced in scene prompts maps to a Character Vault entry
       with a valid image file on disk.
    2. Total credit cost of pending scenes vs. available daily quota across active profiles.
    """
    episode = get_episode(episode_id)
    if not episode:
        raise ValueError("Episode not found.")

    scenes = list_scenes(episode_id)
    quota = get_quota_summary()

    queueable_scenes = [s for s in scenes if s["status"] in ("draft", "failed", "queued")]
    total_credit_cost = sum(int(s["credit_cost"]) for s in queueable_scenes)
    available_credits = quota["total_available_credits"]
    daily_capacity = quota["total_daily_capacity"]

    tag_errors: list[dict[str, Any]] = []
    valid_links: list[dict[str, Any]] = []
    scene_checks: list[dict[str, Any]] = []

    for sc in scenes:
        sc_errors = sc.get("missing_tags", [])
        if sc["status"] != "completed":
            for err in sc_errors:
                tag_errors.append(
                    {
                        "scene_number": sc["scene_number"],
                        "scene_id": sc["id"],
                        "tag": err["tag"],
                        "reason": err["reason"],
                    }
                )
        for char in sc.get("resolved_characters", []):
            valid_links.append(
                {
                    "scene_number": sc["scene_number"],
                    "tag": char["trigger_tag"],
                    "name": char["name"],
                    "image_path": char["image_path"],
                }
            )
        scene_checks.append(
            {
                "scene_id": sc["id"],
                "scene_number": sc["scene_number"],
                "status": sc["status"],
                "model_name": sc["model_name"],
                "credit_cost": sc["credit_cost"],
                "tags": sc["character_tags"],
                "valid_images": [c["image_path"] for c in sc.get("resolved_characters", [])],
                "missing_tags": sc_errors,
                "is_valid": len(sc_errors) == 0,
            }
        )

    all_tags_valid = len(tag_errors) == 0
    has_queueable = len(queueable_scenes) > 0
    fits_today = total_credit_cost <= available_credits
    estimated_cycles = (
        1
        if total_credit_cost == 0 or daily_capacity == 0
        else max(1, (total_credit_cost + daily_capacity - 1) // daily_capacity)
    )

    warnings: list[str] = []
    if quota["active_profile_count"] == 0:
        warnings.append("No active Chrome profiles configured. Add or activate a profile before running the worker.")
    elif not fits_today:
        deficit = total_credit_cost - available_credits
        warnings.append(
            f"Episode needs {total_credit_cost} credits, which exceeds currently available quota "
            f"({available_credits} credits) by {deficit} credits. The Drip Queue will automatically "
            f"pause and resume across ~{estimated_cycles} daily cycle(s)."
        )

    return {
        "episode_id": episode_id,
        "episode_code": episode["code"],
        "episode_title": episode["title"],
        "story_slug": episode["story_slug"],
        "total_scenes": len(scenes),
        "queueable_scene_count": len(queueable_scenes),
        "all_tags_valid": all_tags_valid,
        "tag_errors": tag_errors,
        "valid_links": valid_links,
        "scene_checks": scene_checks,
        "total_credit_cost": total_credit_cost,
        "available_credits": available_credits,
        "daily_capacity": daily_capacity,
        "fits_current_quota": fits_today,
        "estimated_cycles": estimated_cycles,
        "warnings": warnings,
        "ready_to_approve": all_tags_valid and has_queueable,
        "quota": quota,
    }


def approve_episode_to_queue(episode_id: int) -> dict[str, Any]:
    """Run pre-flight check and move all draft/failed scenes in the episode to 'queued'."""
    report = run_episode_preflight(episode_id)
    if not report["all_tags_valid"]:
        raise ValueError("Pre-flight failed: fix missing @character_tag reference images first.")
    if report["queueable_scene_count"] == 0:
        raise ValueError("No draft or failed scenes available to queue.")

    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE scenes
            SET status = 'queued', error_message = NULL, updated_at = ?
            WHERE episode_id = ? AND status IN ('draft', 'failed')
            """,
            (now, episode_id),
        )
        queued_now = cur.rowcount

    refresh_episode_status(episode_id)
    report["queued_now"] = queued_now
    return report


def get_next_queued_scene() -> dict[str, Any] | None:
    """Fetch the next queued scene in FIFO order (oldest episode, lowest scene_number)."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT sc.id
            FROM scenes sc
            JOIN episodes e ON e.id = sc.episode_id
            WHERE sc.status = 'queued'
            ORDER BY e.created_at ASC, e.episode_number ASC, sc.scene_number ASC
            LIMIT 1
            """
        ).fetchone()
    if not row:
        return None
    return get_scene(int(row["id"]))


# ---------------------------------------------------------------------------
# Multi-Account Profile Pool & Smart Quota Scheduling
# ---------------------------------------------------------------------------

def refresh_profile_quotas() -> list[dict[str, Any]]:
    """Reset any profile whose 24h + 5m window has elapsed since first generation."""
    daily_default, reset_window = get_quota_settings()
    now = utc_now()

    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM profiles ORDER BY id ASC").fetchall()
        for row in rows:
            last_reset = parse_iso(row["last_reset_at"])
            if last_reset is not None and now >= last_reset + reset_window:
                limit = int(row["daily_limit"] or daily_default)
                conn.execute(
                    """
                    UPDATE profiles
                    SET credits_remaining = ?, last_reset_at = NULL
                    WHERE id = ?
                    """,
                    (limit, row["id"]),
                )

    return list_profiles()


def list_profiles() -> list[dict[str, Any]]:
    """Return all configured Chrome profiles enriched with reset timing metadata."""
    _, reset_window = get_quota_settings()
    now = utc_now()

    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM profiles ORDER BY id ASC").fetchall()

    profiles: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["is_active"] = bool(item["is_active"])
        abs_dir = resolve_project_path(item["user_data_dir"])
        item["abs_user_data_dir"] = str(abs_dir) if abs_dir else ""
        item["dir_exists"] = bool(abs_dir and abs_dir.is_dir())

        last_reset = parse_iso(item["last_reset_at"])
        if last_reset is not None:
            resets_at = last_reset + reset_window
            remaining_secs = max(0, int((resets_at - now).total_seconds()))
            item["resets_at"] = resets_at.isoformat()
            item["seconds_until_reset"] = remaining_secs
            item["countdown"] = format_countdown(remaining_secs)
        else:
            item["resets_at"] = None
            item["seconds_until_reset"] = 0
            item["countdown"] = "Ready (Fresh Cycle)"
        profiles.append(item)
    return profiles


def get_profile(profile_id: int) -> dict[str, Any] | None:
    """Fetch a single profile by ID."""
    for prof in list_profiles():
        if prof["id"] == profile_id:
            return prof
    return None


def get_profile_by_name(profile_name: str) -> dict[str, Any] | None:
    """Fetch a single profile by name."""
    for prof in list_profiles():
        if prof["profile_name"] == profile_name:
            return prof
    return None


def get_next_profile_name() -> str:
    """Return the next available sequential profile name (e.g., profile_2, profile_3)."""
    with get_conn() as conn:
        rows = conn.execute("SELECT profile_name FROM profiles").fetchall()
    existing = {r["profile_name"].lower() for r in rows}
    idx = 1
    while f"profile_{idx}" in existing:
        idx += 1
    return f"profile_{idx}"


def create_profile(profile_name: str = "", daily_limit: int | None = None) -> dict[str, Any]:
    """Create a new persistent Chrome profile directory and database record."""
    raw = (profile_name or "").strip()
    clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw).strip("_")
    if not clean_name:
        clean_name = get_next_profile_name()

    default_limit, _ = get_quota_settings()
    limit = int(daily_limit if daily_limit is not None else default_limit)
    profile_dir = PROFILES_DIR / clean_name
    profile_dir.mkdir(parents=True, exist_ok=True)
    now = utc_now_iso()

    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM profiles WHERE lower(profile_name) = lower(?)", (clean_name,)).fetchone():
            suggested = get_next_profile_name()
            raise ValueError(f"มีโปรไฟล์ชื่อ '{clean_name}' อยู่แล้ว กรุณาใช้ชื่ออื่น เช่น {suggested}")
        cur = conn.execute(
            """
            INSERT INTO profiles
                (profile_name, user_data_dir, credits_remaining, daily_limit, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (clean_name, to_relative_path(profile_dir), limit, limit, now),
        )
        profile_id = cur.lastrowid

    return get_profile(profile_id)  # type: ignore[return-value]


def update_profile(
    profile_id: int,
    is_active: bool | None = None,
    credits_remaining: int | None = None,
    daily_limit: int | None = None,
    account_email: str | None = None,
    mark_synced: bool = False,
    reset_cycle: bool = False,
) -> dict[str, Any] | None:
    """Update a profile's active flag, credits, limit, email, or manually reset its cycle."""
    prof = get_profile(profile_id)
    if not prof:
        return None

    new_active = int(prof["is_active"] if is_active is None else is_active)
    new_limit = int(prof["daily_limit"] if daily_limit is None else max(1, daily_limit))
    if reset_cycle:
        new_credits = new_limit
        new_last_reset = None
    else:
        new_credits = int(prof["credits_remaining"] if credits_remaining is None else max(0, credits_remaining))
        if new_credits > new_limit:
            new_limit = new_credits
        new_last_reset = prof["last_reset_at"]
        # If synced real credits show partial consumption in a fresh cycle, start reset timer
        if mark_synced and new_credits < new_limit and new_last_reset is None:
            new_last_reset = utc_now_iso()
        elif mark_synced and new_credits >= new_limit:
            new_last_reset = None

    new_email = account_email if account_email is not None else prof.get("account_email")
    new_synced = utc_now_iso() if mark_synced else prof.get("last_synced_at")

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE profiles
            SET is_active = ?, credits_remaining = ?, daily_limit = ?,
                last_reset_at = ?, account_email = ?, last_synced_at = ?
            WHERE id = ?
            """,
            (new_active, new_credits, new_limit, new_last_reset, new_email, new_synced, profile_id),
        )
    return get_profile(profile_id)


def delete_profile(profile_id: int) -> bool:
    """Delete a profile record from SQLite (browser folder preserved on disk)."""
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        return cur.rowcount > 0


def select_available_profile(required_credits: int) -> dict[str, Any] | None:
    """Refresh quotas and pick an active profile with enough credits for the next scene.

    Prefers profiles whose 24h cycle is already underway so fresh profiles keep their
    reset clock unstarted until needed.
    """
    profiles = refresh_profile_quotas()
    eligible = [
        p
        for p in profiles
        if p["is_active"] and int(p["credits_remaining"]) >= int(required_credits)
    ]
    if not eligible:
        return None
    # Active-cycle profiles first (last_reset_at is not None), then highest remaining credits
    eligible.sort(
        key=lambda p: (
            1 if p["last_reset_at"] is None else 0,
            -int(p["credits_remaining"]),
            int(p["id"]),
        )
    )
    return eligible[0]


def deduct_profile_credits(profile_id: int, credit_cost: int) -> dict[str, Any] | None:
    """Deduct credit_cost after a scene finishes and stamp last_reset_at if first use in cycle."""
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            return None
        current_credits = int(row["credits_remaining"])
        daily_limit = int(row["daily_limit"])
        new_credits = max(0, current_credits - int(credit_cost))
        # First generation in the 24h cycle starts the reset timer
        last_reset_at = row["last_reset_at"]
        if last_reset_at is None or current_credits >= daily_limit:
            last_reset_at = now
        conn.execute(
            """
            UPDATE profiles
            SET credits_remaining = ?, last_reset_at = ?
            WHERE id = ?
            """,
            (new_credits, last_reset_at, profile_id),
        )
    return get_profile(profile_id)


def get_earliest_reset_info() -> dict[str, Any] | None:
    """Return countdown details for the earliest active profile scheduled to reset."""
    profiles = refresh_profile_quotas()
    candidates = [
        p for p in profiles if p["is_active"] and p["resets_at"] is not None
    ]
    if not candidates:
        return None
    earliest = min(candidates, key=lambda p: p["seconds_until_reset"])
    return {
        "profile_id": earliest["id"],
        "profile_name": earliest["profile_name"],
        "resets_at": earliest["resets_at"],
        "seconds_remaining": earliest["seconds_until_reset"],
        "countdown": earliest["countdown"],
    }


def get_quota_summary() -> dict[str, Any]:
    """Return full quota dashboard summary across all profiles and queued scenes."""
    profiles = refresh_profile_quotas()
    active_profiles = [p for p in profiles if p["is_active"]]
    total_available = sum(int(p["credits_remaining"]) for p in active_profiles)
    total_capacity = sum(int(p["daily_limit"]) for p in active_profiles)

    with get_conn() as conn:
        q_row = conn.execute(
            """
            SELECT
                COUNT(*) AS queued_count,
                COALESCE(SUM(credit_cost), 0) AS queued_credits
            FROM scenes
            WHERE status = 'queued'
            """
        ).fetchone()
        p_row = conn.execute(
            "SELECT COUNT(*) AS processing_count FROM scenes WHERE status = 'processing'"
        ).fetchone()

    earliest_reset = get_earliest_reset_info()
    worker = get_worker_state()

    return {
        "profiles": profiles,
        "active_profile_count": len(active_profiles),
        "total_available_credits": total_available,
        "total_daily_capacity": total_capacity,
        "queued_scene_count": int(q_row["queued_count"]),
        "queued_credit_demand": int(q_row["queued_credits"]),
        "processing_scene_count": int(p_row["processing_count"]),
        "earliest_reset": earliest_reset,
        "worker": worker,
    }


# ---------------------------------------------------------------------------
# Worker State Tracking
# ---------------------------------------------------------------------------

def get_worker_state() -> dict[str, Any]:
    """Return current worker status row."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM worker_state WHERE id = 1").fetchone()
    if not row:
        return {
            "status": "idle",
            "current_scene_id": None,
            "active_profile": None,
            "next_reset_at": None,
            "message": "Worker idle",
            "updated_at": utc_now_iso(),
        }
    return dict(row)


def set_worker_state(
    status: str,
    message: str = "",
    current_scene_id: int | None = None,
    active_profile: str | None = None,
    next_reset_at: str | None = None,
) -> dict[str, Any]:
    """Update singleton worker_state row."""
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE worker_state
            SET status = ?, current_scene_id = ?, active_profile = ?,
                next_reset_at = ?, message = ?, updated_at = ?
            WHERE id = 1
            """,
            (status, current_scene_id, active_profile, next_reset_at, message, now),
        )
    return get_worker_state()
