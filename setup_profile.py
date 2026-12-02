"""Helper script to open a persistent Chromium profile for one-time manual Google Flow login.

Usage:
    python setup_profile.py profile_1
    python setup_profile.py profile_2
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import database as db


def _chromium_launch_args() -> list[str]:
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    # Required when running Chromium inside Linux Docker containers
    if os.name != "nt":
        args.extend(["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"])
    return args


def open_profile_for_login(
    profile_name: str, wait_close: bool = False, user_id: int | None = None
) -> None:
    """Create/register the profile and launch Chromium so the user can sign into Google Flow."""
    db.init_db()
    cfg = db.load_config()
    flow_url = cfg.get("google_flow_url", "https://labs.google/fx/tools/flow")

    profile = db.get_profile_by_name(profile_name, user_id=user_id)
    if not profile:
        profile = db.create_profile(profile_name, user_id=user_id)
        print(f"[setup_profile] Registered new profile '{profile_name}' in pipeline.db")
    else:
        print(f"[setup_profile] Using existing profile '{profile_name}' ({profile['credits_remaining']}/{profile['daily_limit']} credits)")

    profile_dir = Path(profile["abs_user_data_dir"])
    profile_dir.mkdir(parents=True, exist_ok=True)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "ERROR: Playwright is not installed. Run:\n"
            "  pip install -r requirements.txt\n"
            "  playwright install chromium",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"[setup_profile] Launching Chromium with persistent profile: {profile_dir}")
    print(f"[setup_profile] Target URL: {flow_url}")
    print("[setup_profile] Please log into your Google account and verify you can access Google Flow.")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            viewport={"width": 1366, "height": 860},
            args=_chromium_launch_args(),
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(flow_url, wait_until="domcontentloaded", timeout=60000)

        try:
            if wait_close:
                # Web UI mode: stay alive until the user closes the Chromium window
                closed = False

                def _on_close(_ctx=None):
                    nonlocal closed
                    closed = True

                context.on("close", _on_close)
                while not closed:
                    try:
                        if len(context.pages) == 0:
                            break
                        context.pages[0].wait_for_timeout(500)
                    except Exception:
                        break
            else:
                input("\n>>> Press ENTER after signing into Google Flow to save cookies & close browser... ")
        except (EOFError, KeyboardInterrupt):
            pass
        finally:
            try:
                context.close()
            except Exception:
                pass

    print(f"[setup_profile] Session saved to {profile_dir}. You can now run: python worker.py")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Open a persistent Chromium profile to sign into Google Flow manually once."
    )
    parser.add_argument(
        "profile_name",
        nargs="?",
        default="profile_1",
        help="Name of the Chrome profile folder under ./profiles/ (default: profile_1)",
    )
    parser.add_argument(
        "--wait-close",
        action="store_true",
        help="Wait until the browser window is closed instead of prompting for ENTER.",
    )
    parser.add_argument(
        "--user-id",
        type=int,
        default=None,
        help="Optional owner user ID in multi-user mode.",
    )
    args = parser.parse_args()
    open_profile_for_login(args.profile_name, wait_close=args.wait_close, user_id=args.user_id)


if __name__ == "__main__":
    main()
