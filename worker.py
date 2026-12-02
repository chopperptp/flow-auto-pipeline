"""Quota-aware background queue runner & Google Flow Playwright automation worker.

Usage:
    python worker.py                # Continuous quota-aware drip queue loop
    python worker.py --once         # Process one queued scene and exit
    python worker.py --dry-run      # Simulate video generation & quota deductions without Chrome
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import sys
import time
from pathlib import Path
from typing import Any


def _chromium_launch_args() -> list[str]:
    """Return Chromium launch flags compatible with both Windows and Linux Docker."""
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if os.name != "nt":
        args.extend(["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"])
    return args

import database as db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("flow-worker")

# =============================================================================
# ISOLATED GOOGLE FLOW DOM / XPATH SELECTORS
# =============================================================================
# These act as fallback defaults. Primary selectors are loaded from config.json
# under the "selectors" key so you can tweak them without editing Python code.
# Each entry is a prioritized list of Playwright selectors (CSS, text=, xpath=).
DEFAULT_SELECTORS: dict[str, list[str]] = {
    # Indicators that the Chrome profile is signed out and requires setup_profile.py
    "login_required": [
        "a:has-text('Sign in')",
        "button:has-text('Sign in')",
        "input[type='email']",
        "text=Sign in with Google",
    ],
    # Optional "New project" CTA on Google Flow landing page (Thai + English)
    "new_project_button": [
        "button:has-text('โปรเจ็กต์ใหม่')",
        "button:has-text('New project')",
        "button:has-text('Create')",
        "a:has-text('New project')",
    ],
    # Mode switcher dropdown (Text to Video / Frames to Video / Ingredients to Video)
    "mode_dropdown": [
        "button[aria-label*='mode' i]",
        "button:has-text('Text to Video')",
        "button:has-text('Frames to Video')",
        "button:has-text('Ingredients to Video')",
    ],
    # Ingredients / Image-to-Video menu option
    "mode_ingredients_option": [
        "button:has-text('Ingredients to Video')",
        "[role='menuitem']:has-text('Ingredients')",
        "[role='option']:has-text('Ingredients')",
        "button:has-text('Image to Video')",
        "[role='option']:has-text('Image to Video')",
    ],
    # Button to reveal or trigger image ingredient uploader
    "add_ingredient_button": [
        "button[aria-label*='ingredient' i]",
        "button[aria-label*='upload' i]",
        "button[aria-label*='add image' i]",
        "button:has-text('Add')",
        "button:has-text('Upload')",
    ],
    # Native file input for uploading character reference images
    "file_upload_input": [
        "input[type='file'][accept*='image']",
        "input[type='file']",
    ],
    # Settings drawer/popover trigger (if model & aspect ratio live inside settings)
    "settings_button": [
        "button[aria-label*='Settings' i]",
        "button[aria-label*='Model' i]",
        "button:has-text('Settings')",
    ],
    # Model selector dropdown
    "model_dropdown": [
        "button[aria-label*='Model' i]",
        "[role='combobox'][aria-label*='Model' i]",
        "button:has-text('Veo')",
        "button:has-text('Omni')",
        "button:has-text('Draft')",
    ],
    # Model option templates ({label} replaced with flow_label from config.json)
    "model_option_template": [
        "[role='option']:has-text('{label}')",
        "[role='menuitem']:has-text('{label}')",
        "button:has-text('{label}')",
        "li:has-text('{label}')",
    ],
    # Aspect ratio selector dropdown
    "aspect_ratio_dropdown": [
        "button[aria-label*='Aspect ratio' i]",
        "[role='combobox'][aria-label*='Aspect' i]",
        "button:has-text('16:9')",
        "button:has-text('9:16')",
        "button:has-text('Landscape')",
        "button:has-text('Portrait')",
    ],
    # Aspect ratio option templates ({ratio} = 16:9/9:16, {orientation} = Landscape/Portrait)
    "aspect_ratio_option_template": [
        "[role='option']:has-text('{ratio}')",
        "[role='menuitem']:has-text('{ratio}')",
        "button:has-text('{ratio}')",
        "[role='option']:has-text('{orientation}')",
        "button:has-text('{orientation}')",
    ],
    # Scene prompt input box
    "prompt_textarea": [
        "textarea[placeholder*='Generate' i]",
        "textarea[placeholder*='Describe' i]",
        "textarea[placeholder*='prompt' i]",
        "textarea",
        "[contenteditable='true'][role='textbox']",
    ],
    # Generate / Submit button
    "generate_button": [
        "button[aria-label*='Generate' i]",
        "button[aria-label*='Create' i]",
        "button:has-text('Generate')",
        "button:has-text('Create')",
        "button[type='submit']",
    ],
    # Active generation spinner / progress status
    "generating_indicator": [
        "[role='progressbar']",
        "text=Generating",
        "text=Queued",
        "text=Rendering",
        "[aria-busy='true']",
    ],
    # Rendered video element in results area
    "video_result": [
        "video source[src]",
        "video[src]",
    ],
    # Download button on generated clip card
    "download_button": [
        "button[aria-label*='Download' i]",
        "a[download]",
        "button:has-text('Download')",
        "[role='menuitem']:has-text('Download')",
    ],
    # Optional quality submenu after clicking Download
    "download_quality_option": [
        "[role='menuitem']:has-text('Original')",
        "[role='menuitem']:has-text('720p')",
        "[role='menuitem']:has-text('1080p')",
        "[role='menuitem']:has-text('MP4')",
    ],
    # Top-right Account / PRO pill button that opens the Google Flow credit drawer
    "account_menu_button": [
        "flow-header-user-icon [role='button']",
        ".header-user-button",
        "[role='button'][aria-label*='รายละเอียดบัญชี']",
        "[role='button'][aria-label*='Account details' i]",
    ],
    # Live credit balance text in Google Flow UI / account drawer
    "credit_balance": [
        "text=/\\d[\\d,]*\\s*(?:credits?|เครดิต)/i",
        "[aria-label*='credit' i]",
        "[aria-label*='เครดิต' i]",
        "[data-testid*='credit' i]",
    ],
    # Google Account avatar button (to detect logged-in email)
    "account_avatar": [
        "flow-header-user-icon [role='button']",
        ".header-user-button",
        "a[aria-label*='Google Account' i]",
        "button[aria-label*='Google Account' i]",
        "a[aria-label*='บัญชี Google' i]",
        "button[aria-label*='บัญชี Google' i]",
    ],
}

_shutdown_requested = False


def _handle_signal(signum: int, _frame: Any) -> None:
    global _shutdown_requested
    logger.info("Received signal %s; shutting down cleanly after current step...", signum)
    _shutdown_requested = True


def get_selectors(cfg: dict[str, Any]) -> dict[str, list[str]]:
    """Merge config.json selectors with DEFAULT_SELECTORS."""
    merged = dict(DEFAULT_SELECTORS)
    custom = cfg.get("selectors", {})
    for key, val in custom.items():
        if isinstance(val, list) and val:
            merged[key] = val
    return merged


def build_final_prompt(scene: dict[str, Any], cfg: dict[str, Any]) -> str:
    """Assemble the final prompt sent to Google Flow (scene prompt + optional style prompt)."""
    prompt = scene["prompt"].strip()
    append_style = bool(cfg.get("worker", {}).get("append_visual_style", True))
    style = (scene.get("story_visual_style_prompt") or "").strip()
    if append_style and style and style.lower() not in prompt.lower():
        prompt = f"{prompt}\n\nVisual style: {style}"
    return prompt


def _find_first_visible(page: Any, selectors: list[str], timeout_ms: int = 3000) -> Any | None:
    """Return the first visible Locator matching any selector in the prioritized list."""
    per_try = max(400, timeout_ms // max(1, len(selectors)))
    for sel in selectors:
        try:
            locator = page.locator(sel).first
            locator.wait_for(state="visible", timeout=per_try)
            return locator
        except Exception:
            continue
    return None


def _click_first(page: Any, selectors: list[str], timeout_ms: int = 4000, delay_ms: int = 600) -> bool:
    """Click the first visible matching selector, returning True if clicked."""
    loc = _find_first_visible(page, selectors, timeout_ms=timeout_ms)
    if loc is None:
        return False
    loc.click()
    page.wait_for_timeout(delay_ms)
    return True


def _format_templates(templates: list[str], **kwargs: str) -> list[str]:
    return [tpl.format(**kwargs) for tpl in templates]


EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Matches "เครดิต Google Flow 52 เครดิต", "52 เครดิต", "Google Flow credits 52", "1,000 credits"
CREDIT_TEXT_REGEX = re.compile(
    r"(?:เครดิต\s*Google\s*Flow\s*|Google\s*Flow\s*credits?\s*)(\d[\d,]*)"
    r"|(\d[\d,]*)\s*(?:credits?|credit balance|เครดิต)"
    r"|(?:credits?|เครดิต)\s*[:\-]?\s*(\d[\d,]*)",
    re.IGNORECASE,
)
RESET_LINE_REGEX = re.compile(r"(?:รีเซ็ต[^\n]*|Resets?[^\n]*)", re.IGNORECASE)
CREDIT_JSON_KEYS = {
    "credits",
    "creditbalance",
    "remainingcredits",
    "availablecredits",
    "aicredits",
    "dailycredits",
    "monthlycredits",
    "creditsremaining",
    "balance",
}


def _extract_credits_from_json(data: Any) -> int | None:
    """Recursively scan a JSON object from Google Flow XHR responses for a credit balance."""
    if isinstance(data, dict):
        for k, v in data.items():
            key_norm = re.sub(r"[^a-z]", "", str(k).lower())
            if key_norm in CREDIT_JSON_KEYS:
                if isinstance(v, (int, float)) and 0 <= int(v) <= 1_000_000:
                    return int(v)
                if isinstance(v, str) and v.replace(",", "").isdigit():
                    val = int(v.replace(",", ""))
                    if 0 <= val <= 1_000_000:
                        return val
            nested = _extract_credits_from_json(v)
            if nested is not None:
                return nested
    elif isinstance(data, list):
        for item in data:
            nested = _extract_credits_from_json(item)
            if nested is not None:
                return nested
    return None


def _parse_credit_match(match: re.Match[str] | None) -> int | None:
    if not match:
        return None
    for grp in match.groups():
        if grp:
            return int(grp.replace(",", ""))
    return None


def _extract_credits_from_page(page: Any, selectors: dict[str, list[str]]) -> int | None:
    """Attempt to read live credit balance from Google Flow DOM elements or visible text."""
    # 1. Check visible body text first with high-precision Google Flow credit regex
    try:
        body_text = page.locator("body").inner_text(timeout=2500)
        parsed = _parse_credit_match(CREDIT_TEXT_REGEX.search(body_text or ""))
        if parsed is not None:
            return parsed
    except Exception:
        pass

    # 2. Check dedicated selectors
    for sel in selectors.get("credit_balance", []):
        try:
            count = min(page.locator(sel).count(), 5)
            for idx in range(count):
                loc = page.locator(sel).nth(idx)
                text = (loc.inner_text(timeout=800) or "") + " " + (loc.get_attribute("aria-label") or "")
                parsed = _parse_credit_match(CREDIT_TEXT_REGEX.search(text))
                if parsed is not None:
                    return parsed
        except Exception:
            continue
    return None


def _extract_account_info_from_page(
    page: Any, selectors: dict[str, list[str]]
) -> tuple[str | None, str | None]:
    """Extract (account_email, reset_note) from the open Google Flow account menu or avatar."""
    email: str | None = None
    reset_note: str | None = None

    try:
        body_text = page.locator("body").inner_text(timeout=2500) or ""
        m_email = EMAIL_REGEX.search(body_text)
        if m_email:
            email = m_email.group(0)
        m_reset = RESET_LINE_REGEX.search(body_text)
        if m_reset:
            reset_note = m_reset.group(0).strip()
    except Exception:
        pass

    if not email:
        for sel in selectors.get("account_avatar", []):
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    label = (loc.get_attribute("aria-label") or "") + " " + (loc.get_attribute("title") or "")
                    m = EMAIL_REGEX.search(label)
                    if m:
                        email = m.group(0)
                        break
            except Exception:
                continue
    return email, reset_note


def _open_flow_account_menu(page: Any, selectors: dict[str, list[str]]) -> bool:
    """Click the top-right Google Flow account/PRO pill to reveal live credits & email."""
    if _click_first(page, selectors.get("account_menu_button", []), timeout_ms=4500, delay_ms=1500):
        return True
    return False


def sync_profile_credits(
    profile_name: str, headless: bool = True, user_id: int | None = None
) -> dict[str, Any]:
    """Open a profile's persistent Chromium context on Google Flow and sync its real credit balance."""
    from playwright.sync_api import sync_playwright

    db.init_db()
    cfg = db.load_config()
    selectors = get_selectors(cfg)
    flow_url = cfg.get("google_flow_url", "https://labs.google/fx/tools/flow")

    profile = db.get_profile_by_name(profile_name, user_id=user_id)
    if not profile:
        return {"ok": False, "error": f"ไม่พบโปรไฟล์ '{profile_name}'"}

    profile_dir = Path(profile["abs_user_data_dir"])
    profile_dir.mkdir(parents=True, exist_ok=True)
    detected_from_network: list[int] = []

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            viewport={"width": 1366, "height": 860},
            args=_chromium_launch_args(),
        )
        page = context.pages[0] if context.pages else context.new_page()

        def _on_response(resp: Any) -> None:
            try:
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" not in ctype and "text/plain" not in ctype:
                    return
                url_low = resp.url.lower()
                if not any(k in url_low for k in ("labs.google", "flow", "credit", "quota", "user", "trpc")):
                    return
                raw = resp.text()
                # Strip XSSI prefix )]}' commonly used by Google APIs
                cleaned = raw.lstrip()
                if cleaned.startswith(")]}'"):
                    cleaned = cleaned[4:].lstrip()
                if not cleaned or cleaned[0] not in "{[":
                    return
                parsed = json.loads(cleaned)
                found = _extract_credits_from_json(parsed)
                if found is not None:
                    detected_from_network.append(found)
            except Exception:
                pass

        page.on("response", _on_response)

        try:
            page.goto(flow_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4500)

            if _find_first_visible(page, selectors["login_required"], timeout_ms=2500):
                return {
                    "ok": False,
                    "needs_login": True,
                    "error": f"บัญชี '{profile_name}' ยังไม่ได้ล็อกอิน Google Flow กรุณากดปุ่ม 'ล็อกอิน Google' ก่อน",
                }

            # Open the top-right Google Flow account/PRO menu where live credits & email are shown
            _open_flow_account_menu(page, selectors)

            email, reset_note = _extract_account_info_from_page(page, selectors)
            dom_credits = _extract_credits_from_page(page, selectors)
            credits = dom_credits if dom_credits is not None else (
                detected_from_network[-1] if detected_from_network else None
            )

            # Fallback: open workspace if credits were not visible yet
            if credits is None:
                _click_first(page, selectors["new_project_button"], timeout_ms=3000, delay_ms=2500)
                _open_flow_account_menu(page, selectors)
                email2, reset_note2 = _extract_account_info_from_page(page, selectors)
                email = email or email2
                reset_note = reset_note or reset_note2
                dom_credits = _extract_credits_from_page(page, selectors)
                credits = dom_credits if dom_credits is not None else (
                    detected_from_network[-1] if detected_from_network else None
                )

            if credits is None:
                debug_shot = profile_dir / "debug_sync_credits.png"
                try:
                    page.screenshot(path=str(debug_shot), full_page=True)
                except Exception:
                    pass
                return {
                    "ok": False,
                    "account_email": email,
                    "error": (
                        "อ่านตัวเลขเครดิตจากหน้า Google Flow ไม่พบอัตโนมัติ "
                        "(บันทึกภาพไว้ที่ profiles/" + profile_name + "/debug_sync_credits.png "
                        "สามารถกด 'ปรับยอด' ด้วยตนเอง หรือส่งภาพมาให้ปรับ selector ใน config.json ได้ครับ)"
                    ),
                }

            updated = db.update_profile(
                profile_id=profile["id"],
                credits_remaining=credits,
                account_email=email,
                mark_synced=True,
            )
            extra = f" · {reset_note}" if reset_note else ""
            who = f" ({email})" if email else ""
            return {
                "ok": True,
                "credits_remaining": credits,
                "account_email": email,
                "reset_note": reset_note,
                "profile": updated,
                "message": f"ซิงก์เครดิตจริงของ {profile_name}{who} สำเร็จ: คงเหลือ {credits} เครดิต{extra}",
            }
        finally:
            context.close()


def run_google_flow_generation(
    scene: dict[str, Any],
    profile: dict[str, Any],
    output_path: Path,
    cfg: dict[str, Any],
) -> Path:
    """Automate Google Flow via Playwright persistent Chromium context to render and save one scene."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    selectors = get_selectors(cfg)
    worker_cfg = cfg.get("worker", {})
    flow_url = cfg.get("google_flow_url", "https://labs.google/fx/tools/flow")
    headless = bool(worker_cfg.get("headless", False))
    delay_ms = int(worker_cfg.get("action_delay_ms", 800))
    gen_timeout_sec = int(worker_cfg.get("generation_timeout_seconds", 480))

    models_cfg = cfg.get("models", {})
    model_info = models_cfg.get(scene["model_name"], {})
    flow_model_label = str(model_info.get("flow_label", scene["model_name"]))
    aspect_ratio = scene.get("story_aspect_ratio") or "16:9"
    orientation = "Landscape" if aspect_ratio == "16:9" else "Portrait"

    image_paths: list[str] = []
    for char in scene.get("resolved_characters", []):
        abs_img = Path(char["abs_image_path"])
        if not abs_img.is_file():
            raise FileNotFoundError(
                f"Character reference image missing for {char['trigger_tag']}: {abs_img}"
            )
        image_paths.append(str(abs_img))

    final_prompt = build_final_prompt(scene, cfg)
    profile_dir = Path(profile["abs_user_data_dir"])
    profile_dir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    logger.info(
        "Launching Playwright profile '%s' -> Scene %02d (%s, %s, %d character image(s))",
        profile["profile_name"],
        scene["scene_number"],
        scene["model_name"],
        aspect_ratio,
        len(image_paths),
    )

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            accept_downloads=True,
            viewport={"width": 1366, "height": 860},
            args=_chromium_launch_args(),
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            # 1. Navigate to Google Flow
            page.goto(flow_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)

            # Check if Google login is needed
            if _find_first_visible(page, selectors["login_required"], timeout_ms=2500):
                raise RuntimeError(
                    f"Profile '{profile['profile_name']}' is not logged into Google Flow. "
                    f"Run `python setup_profile.py {profile['profile_name']}` to sign in first."
                )

            # Enter a project workspace if currently on the landing screen
            if not _find_first_visible(page, selectors["prompt_textarea"], timeout_ms=3000):
                _click_first(page, selectors["new_project_button"], timeout_ms=5000, delay_ms=2000)

            # Capture existing video URLs before generating so we detect the NEW clip
            existing_video_srcs = set(
                page.evaluate(
                    """() => Array.from(document.querySelectorAll('video, video source'))
                        .map(el => el.getAttribute('src') || el.currentSrc || '')
                        .filter(Boolean)"""
                )
            )

            # 2. Switch to Image / Ingredients-to-Video mode and upload character images
            if image_paths:
                logger.info("Switching to Ingredients/Image-to-Video mode and uploading %d reference(s)...", len(image_paths))
                _click_first(page, selectors["mode_dropdown"], timeout_ms=4000, delay_ms=delay_ms)
                _click_first(page, selectors["mode_ingredients_option"], timeout_ms=4000, delay_ms=delay_ms)

                # Attach reference images via file input (clicking add button if input not yet mounted)
                uploaded = False
                for img_path in image_paths:
                    file_input = None
                    for sel in selectors["file_upload_input"]:
                        loc = page.locator(sel).first
                        if loc.count() > 0:
                            file_input = loc
                            break
                    if file_input is None:
                        _click_first(page, selectors["add_ingredient_button"], timeout_ms=3000, delay_ms=delay_ms)
                        for sel in selectors["file_upload_input"]:
                            loc = page.locator(sel).first
                            if loc.count() > 0:
                                file_input = loc
                                break
                    if file_input is not None:
                        file_input.set_input_files(img_path)
                        page.wait_for_timeout(delay_ms + 700)
                        uploaded = True
                    else:
                        # Fallback: intercept file chooser on add ingredient button
                        add_btn = _find_first_visible(page, selectors["add_ingredient_button"], timeout_ms=3000)
                        if add_btn:
                            with page.expect_file_chooser(timeout=5000) as fc_info:
                                add_btn.click()
                            fc_info.value.set_files(img_path)
                            page.wait_for_timeout(delay_ms + 700)
                            uploaded = True

                if not uploaded:
                    raise RuntimeError(
                        "Could not locate Google Flow image upload input. "
                        "Update 'file_upload_input' / 'add_ingredient_button' in config.json."
                    )

            # 3. Select target model (Omni 1.1 / Veo 3.1 Lite / Draft 360p) and aspect ratio
            logger.info("Selecting model '%s' and aspect ratio '%s'...", flow_model_label, aspect_ratio)
            _click_first(page, selectors["settings_button"], timeout_ms=2500, delay_ms=delay_ms)

            if _click_first(page, selectors["model_dropdown"], timeout_ms=3000, delay_ms=delay_ms):
                model_opts = _format_templates(selectors["model_option_template"], label=flow_model_label)
                _click_first(page, model_opts, timeout_ms=3000, delay_ms=delay_ms)

            if _click_first(page, selectors["aspect_ratio_dropdown"], timeout_ms=3000, delay_ms=delay_ms):
                ratio_opts = _format_templates(
                    selectors["aspect_ratio_option_template"],
                    ratio=aspect_ratio,
                    orientation=orientation,
                )
                _click_first(page, ratio_opts, timeout_ms=3000, delay_ms=delay_ms)

            # 4. Fill the scene prompt and click Generate
            prompt_box = _find_first_visible(page, selectors["prompt_textarea"], timeout_ms=8000)
            if prompt_box is None:
                raise RuntimeError(
                    "Could not find Google Flow prompt textarea. Update 'prompt_textarea' in config.json."
                )
            prompt_box.click()
            try:
                prompt_box.fill(final_prompt)
            except Exception:
                # Fallback for contenteditable textbox
                page.keyboard.press("Control+A")
                page.keyboard.type(final_prompt, delay=10)
            page.wait_for_timeout(delay_ms)

            if not _click_first(page, selectors["generate_button"], timeout_ms=6000, delay_ms=1500):
                raise RuntimeError(
                    "Could not click Google Flow Generate button. Update 'generate_button' in config.json."
                )

            # 5. Wait for video generation completion and download MP4
            logger.info("Generation submitted! Waiting up to %ds for video completion...", gen_timeout_sec)
            deadline = time.monotonic() + gen_timeout_sec
            new_video_src: str | None = None

            while time.monotonic() < deadline:
                if _shutdown_requested:
                    raise RuntimeError("Worker shutdown requested while waiting for generation.")

                current_srcs = page.evaluate(
                    """() => Array.from(document.querySelectorAll('video, video source'))
                        .map(el => el.getAttribute('src') || el.currentSrc || '')
                        .filter(Boolean)"""
                )
                fresh = [s for s in current_srcs if s not in existing_video_srcs]
                if fresh:
                    new_video_src = fresh[-1]
                    logger.info("Detected completed video element.")
                    break
                page.wait_for_timeout(3000)

            if not new_video_src:
                raise PlaywrightTimeoutError(
                    f"Timed out after {gen_timeout_sec}s waiting for Google Flow video output."
                )

            # Strategy A: Use native Download button via Playwright download event
            downloaded = False
            dl_btn = _find_first_visible(page, selectors["download_button"], timeout_ms=5000)
            if dl_btn is not None:
                try:
                    with page.expect_download(timeout=25000) as dl_info:
                        dl_btn.click()
                        # If clicking opens a quality menu (Original / 720p / 1080p), click first option
                        page.wait_for_timeout(800)
                        _click_first(page, selectors["download_quality_option"], timeout_ms=2500, delay_ms=300)
                    download = dl_info.value
                    download.save_as(str(output_path))
                    downloaded = True
                    logger.info("Downloaded MP4 via Flow Download button -> %s", output_path)
                except Exception as dl_err:
                    logger.warning("Download button fallback triggered (%s); fetching video URL directly...", dl_err)

            # Strategy B: Fetch the authenticated video URL directly through the browser context
            if not downloaded:
                response = context.request.get(new_video_src, timeout=60000)
                if not response.ok:
                    raise RuntimeError(f"Failed to download video URL (HTTP {response.status}).")
                output_path.write_bytes(response.body())
                logger.info("Saved MP4 via authenticated media request -> %s", output_path)

            # Refresh real credit balance from Flow UI after generation if detectable
            live_synced = False
            try:
                _open_flow_account_menu(page, selectors)
                live_credits = _extract_credits_from_page(page, selectors)
                live_email, _ = _extract_account_info_from_page(page, selectors)
                if live_credits is not None:
                    db.update_profile(
                        profile_id=profile["id"],
                        credits_remaining=live_credits,
                        account_email=live_email,
                        mark_synced=True,
                    )
                    live_synced = True
                    logger.info("Synced live post-generation balance for '%s': %s cr", profile["profile_name"], live_credits)
            except Exception:
                pass

            return output_path, live_synced

        except Exception:
            # Save a debug screenshot alongside outputs so selector updates are easy
            debug_shot = output_path.parent / f"debug_scene_{scene['scene_number']:02d}.png"
            try:
                page.screenshot(path=str(debug_shot), full_page=True)
                logger.error("Saved failure screenshot for debugging: %s", debug_shot)
            except Exception:
                pass
            raise
        finally:
            context.close()


def run_dry_run_generation(scene: dict[str, Any], profile: dict[str, Any], output_path: Path) -> Path:
    """Simulate generation without launching Chrome (useful for testing quota rotation)."""
    logger.info(
        "[DRY-RUN] Simulating Scene %02d (%s, %d cr) on profile '%s'...",
        scene["scene_number"],
        scene["model_name"],
        scene["credit_cost"],
        profile["profile_name"],
    )
    time.sleep(1.5)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Write a tiny valid placeholder file so output tracking can be verified
    output_path.write_bytes(b"DRY_RUN_PLACEHOLDER_MP4")
    return output_path


def process_single_cycle(dry_run: bool = False, user_id: int | None = None) -> str:
    """Execute one local scheduling cycle (scoped to user_id when provided)."""
    cfg = db.load_config()

    # Step 1: Refresh profile quotas (now >= last_reset_at + 24h 5m -> reset)
    db.refresh_profile_quotas(user_id=user_id)

    # Step 2: Fetch next queued scene
    scene = db.get_next_queued_scene(user_id=user_id)
    if not scene:
        db.set_worker_state(status="idle", message="คิวว่าง — รอฉากใหม่", user_id=user_id)
        return "idle"

    owner_id = user_id if user_id is not None else scene.get("user_id")
    required_credits = int(scene["credit_cost"])

    # Step 3: Select an active profile owned by this user with enough remaining credits
    profile = db.select_available_profile(required_credits, user_id=owner_id)
    if not profile:
        earliest = db.get_earliest_reset_info(user_id=owner_id)
        if earliest:
            msg = (
                f"เครดิตไม่พอสำหรับ {scene['model_name']} ({required_credits} cr) · "
                f"รีเซ็ตถัดไป: {earliest['profile_name']} ใน {earliest['countdown']}"
            )
            db.set_worker_state(
                status="paused_quota",
                message=msg,
                current_scene_id=scene["id"],
                next_reset_at=earliest["resets_at"],
                user_id=owner_id,
            )
            logger.warning(msg)
        else:
            msg = f"ยังไม่มีบัญชี Flow ที่มีเครดิต >= {required_credits} กรุณาเพิ่มบัญชีในหน้าหลัก"
            db.set_worker_state(
                status="paused_quota", message=msg, current_scene_id=scene["id"], user_id=owner_id
            )
            logger.warning(msg)
        return "paused_quota"

    # Step 4: Mark scene processing and execute generation
    output_path = db.get_scene_output_path(
        story_slug=scene["story_slug"],
        episode_code=scene["episode_code"],
        scene_number=int(scene["scene_number"]),
    )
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
        next_reset_at=None,
        user_id=owner_id,
    )

    try:
        live_synced = False
        if dry_run:
            saved_path = run_dry_run_generation(scene, profile, output_path)
        else:
            saved_path, live_synced = run_google_flow_generation(scene, profile, output_path, cfg)

        # Step 5: Use live synced credits if read from Flow, otherwise deduct configured credit_cost
        if live_synced:
            updated_prof = db.get_profile(profile["id"])
        else:
            updated_prof = db.deduct_profile_credits(profile["id"], required_credits)
        rel_output = db.to_relative_path(saved_path)
        db.update_scene_status(
            scene_id=scene["id"],
            status="completed",
            output_path=rel_output,
            assigned_profile=profile["profile_name"],
            error_message=None,
        )
        rem = updated_prof["credits_remaining"] if updated_prof else "?"
        logger.info(
            "Completed %s/%s Scene %02d -> %s (Profile '%s' remaining: %s cr)",
            scene["story_slug"],
            scene["episode_code"],
            scene["scene_number"],
            rel_output,
            profile["profile_name"],
            rem,
        )
        # Auto-backup to Private Hugging Face Dataset if configured (no-op locally unless HF_TOKEN set)
        try:
            import hf_sync

            if hf_sync.is_hf_sync_enabled():
                hf_sync.backup_to_hf(include_profiles=False)
                _notify_render_refresh()
        except Exception as sync_err:
            logger.warning("Cloud backup after scene skipped: %s", sync_err)
        return "processed"

    except Exception as exc:
        logger.exception("Scene %s failed: %s", scene["id"], exc)
        db.update_scene_status(
            scene_id=scene["id"],
            status="failed",
            assigned_profile=profile["profile_name"],
            error_message=str(exc),
        )
        db.set_worker_state(
            status="error",
            message=f"Scene {scene['scene_number']:02d} failed: {exc}",
            current_scene_id=scene["id"],
            active_profile=profile["profile_name"],
        )
        return "failed"


def _notify_render_refresh() -> None:
    """Optionally notify a remote Render Web UI to reload DB & newly rendered MP4s from HF Dataset."""
    render_url = os.environ.get("RENDER_APP_URL", "").strip().rstrip("/")
    if not render_url:
        return
    import base64
    import urllib.request

    req = urllib.request.Request(f"{render_url}/api/cloud/restore", method="POST", data=b"")
    app_pass = os.environ.get("APP_ACCESS_PASSWORD", "").strip()
    if app_pass:
        app_user = os.environ.get("APP_ACCESS_USER", "admin")
        token = base64.b64encode(f"{app_user}:{app_pass}".encode("utf-8")).decode("ascii")
        req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=20):
            logger.info("Notified remote Web UI (%s) to refresh from Cloud.", render_url)
    except Exception as exc:
        logger.warning("Could not notify remote Web UI (%s): %s", render_url, exc)


def run_remote_server_worker(
    server_url: str, api_token: str, once: bool = False, dry_run: bool = False
) -> None:
    """Connect this PC to a multi-user Flow Auto-Pipeline server using a personal Bearer token.

    Polls ONLY this user's private queue, downloads character images, renders on local Chrome
    Google Flow profiles, and uploads finished MP4s + live credit balances back to the server.
    """
    import tempfile
    import urllib.error
    import urllib.request

    server_url = server_url.strip().rstrip("/")
    headers = {"Authorization": f"Bearer {api_token.strip()}"}
    cfg = db.load_config()
    poll_interval = int(cfg.get("worker", {}).get("poll_interval_seconds", 12))

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("Connected Remote PC Worker -> %s (dry_run=%s)", server_url, dry_run)

    def _api_json(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{server_url}{path}", data=data, method=method)
        for k, v in headers.items():
            req.add_header(k, v)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _upload_completed_video(
        scene_id: int,
        profile_id: int,
        video_path: Path,
        live_credits: int | None,
        account_email: str | None,
    ) -> dict[str, Any]:
        boundary = f"----FlowBoundary{int(time.time() * 1000)}"
        parts: list[bytes] = []

        def _add_field(name: str, val: str) -> None:
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8")
            )

        _add_field("profile_id", str(profile_id))
        if live_credits is not None:
            _add_field("live_credits", str(live_credits))
        if account_email:
            _add_field("account_email", account_email)

        video_bytes = video_path.read_bytes()
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"video\"; filename=\"{video_path.name}\"\r\n"
            f"Content-Type: video/mp4\r\n\r\n".encode("utf-8")
            + video_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        payload = b"".join(parts)

        req = urllib.request.Request(
            f"{server_url}/api/worker/jobs/{scene_id}/complete", data=payload, method="POST"
        )
        req.add_header("Authorization", headers["Authorization"])
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))

    while not _shutdown_requested:
        try:
            res = _api_json("GET", "/api/worker/next-job")
        except Exception as exc:
            logger.warning("Cannot reach server (%s): %s", server_url, exc)
            if once:
                break
            time.sleep(poll_interval)
            continue

        job = res.get("job")
        if not job:
            status = res.get("status", "idle")
            if status == "paused_quota":
                logger.warning("%s", res.get("message", "Quota paused"))
            if once:
                break
            for _ in range(poll_interval):
                if _shutdown_requested:
                    break
                time.sleep(1)
            continue

        scene = job["scene"]
        profile = job["profile"]
        # Use local Chrome profile folder matching this profile_name on the user's PC
        local_prof_dir = db.PROFILES_DIR / profile["profile_name"]
        if not local_prof_dir.exists() and (db.BASE_DIR / profile["user_data_dir"]).exists():
            local_prof_dir = db.BASE_DIR / profile["user_data_dir"]
        local_prof_dir.mkdir(parents=True, exist_ok=True)
        profile["abs_user_data_dir"] = str(local_prof_dir)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Download character reference images from server into temp dir
            for char in scene.get("resolved_characters", []):
                img_rel = char["image_path"]
                local_img = tmp_path / Path(img_rel).name
                req = urllib.request.Request(f"{server_url}/media/{img_rel}", headers=headers)
                with urllib.request.urlopen(req, timeout=45) as resp:
                    local_img.write_bytes(resp.read())
                char["abs_image_path"] = str(local_img)

            out_mp4 = tmp_path / f"scene_{int(scene['scene_number']):02d}.mp4"
            try:
                if dry_run:
                    saved = run_dry_run_generation(scene, profile, out_mp4)
                else:
                    saved, _ = run_google_flow_generation(scene, profile, out_mp4, cfg)

                # Upload finished MP4 back to user's private cloud account
                _upload_completed_video(
                    scene_id=int(scene["id"]),
                    profile_id=int(profile["id"]),
                    video_path=saved,
                    live_credits=None,
                    account_email=profile.get("account_email"),
                )
                logger.info(
                    "Uploaded completed %s Scene %02d -> %s",
                    scene["episode_code"],
                    int(scene["scene_number"]),
                    server_url,
                )
            except Exception as exc:
                logger.exception("Remote job %s failed: %s", scene["id"], exc)
                try:
                    _api_json(
                        "POST",
                        f"/api/worker/jobs/{scene['id']}/fail",
                        {"error_message": str(exc), "profile_name": profile["profile_name"]},
                    )
                except Exception:
                    pass

        if once:
            break


def run_worker_loop(
    once: bool = False,
    dry_run: bool = False,
    cloud_sync: bool = False,
    user_id: int | None = None,
) -> None:
    """Main worker loop with quota-aware pausing, countdown updates, and optional Hybrid Cloud sync."""
    db.init_db()
    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    cfg = db.load_config()
    poll_interval = int(cfg.get("worker", {}).get("poll_interval_seconds", 10))
    logger.info(
        "Flow Auto-Pipeline worker started (once=%s, dry_run=%s, cloud_sync=%s, user_id=%s)",
        once,
        dry_run,
        cloud_sync,
        user_id,
    )
    db.set_worker_state(status="running", message="Worker กำลังตรวจสอบคิว...", user_id=user_id)

    try:
        while not _shutdown_requested:
            if cloud_sync:
                try:
                    import hf_sync

                    if hf_sync.is_hf_sync_enabled():
                        hf_sync.restore_from_hf(include_profiles=False)
                        db.init_db()
                except Exception as sync_err:
                    logger.warning("Cloud pull before poll failed: %s", sync_err)

            outcome = process_single_cycle(dry_run=dry_run, user_id=user_id)

            if cloud_sync and outcome in ("failed", "paused_quota"):
                try:
                    import hf_sync

                    if hf_sync.is_hf_sync_enabled():
                        hf_sync.backup_to_hf(include_profiles=False)
                        _notify_render_refresh()
                except Exception as sync_err:
                    logger.warning("Cloud push after status update failed: %s", sync_err)

            if once:
                break

            if outcome == "processed":
                continue
            if outcome == "paused_quota":
                sleep_seconds = min(30, poll_interval)
                for _ in range(sleep_seconds):
                    if _shutdown_requested:
                        break
                    time.sleep(1)
            else:
                wait_sec = max(poll_interval, 20) if cloud_sync else poll_interval
                for _ in range(wait_sec):
                    if _shutdown_requested:
                        break
                    time.sleep(1)
    finally:
        db.set_worker_state(status="stopped", message="หยุดทำงาน", user_id=user_id)
        logger.info("Worker exited cleanly.")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Flow Auto-Pipeline Quota-Aware Queue Worker")
    parser.add_argument("--once", action="store_true", help="Process at most one queued scene and exit.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate generation without opening Chrome (tests quota & scheduling).",
    )
    parser.add_argument(
        "--cloud-sync",
        action="store_true",
        help="Pull queued scenes from Private HF Dataset and push completed MP4s back.",
    )
    parser.add_argument(
        "--server",
        default="",
        help="Remote Flow Auto-Pipeline Web URL (e.g., https://flow-auto-pipeline.onrender.com).",
    )
    parser.add_argument(
        "--token",
        default="",
        help="Personal Worker Connector Token (Bearer token) for --server mode.",
    )
    parser.add_argument(
        "--user-id",
        type=int,
        default=None,
        help="Optional user ID for local multi-user execution.",
    )
    parser.add_argument(
        "--sync-credits",
        metavar="PROFILE_NAME",
        help="Open the given Chrome profile on Google Flow, read real credits, print JSON result, and exit.",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Show browser window when running --sync-credits.",
    )
    args = parser.parse_args()
    if args.sync_credits:
        result = sync_profile_credits(args.sync_credits, headless=not args.headed, user_id=args.user_id)
        print(json.dumps(result, ensure_ascii=True))
        sys.exit(0 if result.get("ok") else 1)
    if args.server:
        if not args.token:
            print("ERROR: กรุณาระบุ --token คู่กับ --server", file=sys.stderr)
            sys.exit(2)
        run_remote_server_worker(
            server_url=args.server, api_token=args.token, once=args.once, dry_run=args.dry_run
        )
        return
    run_worker_loop(
        once=args.once, dry_run=args.dry_run, cloud_sync=args.cloud_sync, user_id=args.user_id
    )


if __name__ == "__main__":
    main()
