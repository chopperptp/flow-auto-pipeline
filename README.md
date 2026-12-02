---
title: Flow Auto-Pipeline
emoji: 🎬
colorFrom: gray
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Flow Auto-Pipeline

A 100% free, local-first web application, quota-aware Playwright automation worker, and FastMCP server for serialized video production with **Google Flow**.

## Features

- **Story & Persistent Character Vault**: Organize stories with aspect ratio (`16:9` / `9:16`) and visual style prompts. Upload reference images once per character (`@hero`, `@villain`) and reuse them across every episode.
- **Scene Breakdown & Pre-flight Check**: Auto-detects `@character_tags` in prompts, links each tag to its reference image path on disk, calculates model credit costs (`Omni 1.1 (10s) = 15 cr`, `Veo 3.1 Lite = 10 cr`, `Draft 360p (10s) = 10 cr`), and validates everything before queuing.
- **Quota-Aware Multi-Account Drip Queue**: Tracks 50 daily credits per Google account (non-rollover, auto-resets `24h 5m` after first generation), rotates across multiple persistent Chrome profiles (`profile_1`, `profile_2`...), pauses automatically when quota is exhausted, and displays a live countdown until the earliest profile resets.
- **Playwright Google Flow Automation**: Uses persistent Chromium `user_data_dir` profiles so your Google login stays active. All DOM/XPath selectors are isolated in `config.json` (and `DEFAULT_SELECTORS` in `worker.py`) for easy maintenance.
- **FastMCP Server**: Exposes `list_stories`, `create_story`, `add_character`, `add_episode_scenes`, `get_quota_status`, and `trigger_queue_worker` so external AI agents can write episodes and drive production end-to-end.

---

## Directory Structure

```text
flow-auto-pipeline/
├── main.py              # FastAPI Web UI & REST API (port 8000)
├── database.py          # SQLite schema (pipeline.db), CRUD, pre-flight & quota scheduler
├── worker.py            # Quota-aware Playwright background queue runner
├── mcp_server.py        # FastMCP server for external AI agents
├── setup_profile.py     # Opens a persistent Chrome profile for one-time Google login
├── config.json          # Model credit costs, daily limits & isolated Flow UI selectors
├── requirements.txt     # Python dependencies
├── templates/           # Zero-build Tailwind CSS CDN Web UI
│   ├── base.html
│   ├── index.html
│   ├── story.html
│   └── episode.html
├── profiles/            # Persistent Chrome user_data_dir folders (profile_1, profile_2...)
└── projects/            # Local story vaults & rendered MP4 outputs
    └── <story_slug>/
        ├── characters/
        └── episodes/
            └── EP_01/
                └── outputs/
                    ├── scene_01.mp4
                    └── scene_02.mp4
```

---

## 1. Installation

Requires **Python 3.10+**.

```bash
cd flow-auto-pipeline
python -m venv .venv

# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
```

---

## 2. One-Time Google Flow Login (`setup_profile.py`)

Before running the automation worker, sign into Google Flow once inside a persistent Chromium profile:

```bash
python setup_profile.py profile_1
```

A visible Chromium window opens to Google Flow (`https://labs.google/fx/tools/flow`). Log in to your Google account, confirm you can open Flow, and then press **ENTER** in the terminal to save cookies and close the browser.

To pool daily credits across multiple Google accounts (e.g., 2 accounts = 100 credits/day = 6 × Omni 1.1 clips/day), repeat with additional profile names:

```bash
python setup_profile.py profile_2
```

---

## 3. Running the Web UI Server

Start the FastAPI server on port `8000`:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000
```

(Or simply run `python main.py`.)

Open **http://localhost:8000** in your browser to:
1. Create a Story and upload character references into the **Character Vault**.
2. Create an Episode (`EP_01`, `EP_02`...) or paste a multi-scene script.
3. Click **Pre-flight Check & Queue** to verify all `@character_tags` and credit costs, then click **Approve & Add to Queue**.

---

## 4. Running the Background Queue Worker

You can start/stop the worker directly from the **Start Worker** button in the Web UI top bar, OR run it in its own terminal:

```bash
# Continuous quota-aware drip queue loop:
python worker.py

# Process a single queued scene and exit:
python worker.py --once

# Test multi-account scheduling & quota countdowns without launching Chrome:
python worker.py --dry-run
```

> **Note on Google Flow UI updates:** If Google Flow changes its DOM layout, inspect the failure screenshot saved in `projects/<story>/episodes/EP_XX/outputs/debug_scene_XX.png` and update the prioritized selector lists inside `config.json` under `"selectors"`.

---

## 5. Running the MCP Server (`mcp_server.py`)

Test the FastMCP server directly:

```bash
python mcp_server.py
```

Add it to any MCP-compatible AI client (Claude Desktop, Cursor, Antigravity, etc.):

```json
{
  "mcpServers": {
    "flow-auto-pipeline": {
      "command": "python",
      "args": ["/ABSOLUTE/PATH/TO/flow-auto-pipeline/mcp_server.py"]
    }
  }
}
```

### Available MCP Tools
- `list_stories` — List existing stories and clip progress.
- `create_story` — Create a new story (`title`, `synopsis`, `aspect_ratio`, `visual_style_prompt`).
- `add_character` — Copy a reference image into the Character Vault and register its `@trigger_tag`.
- `add_episode_scenes` — Create an episode with ordered scenes, auto-run pre-flight check, and optionally `auto_approve=True`.
- `get_quota_status` — Inspect remaining daily credits per profile, queued credit demand, and reset countdown.
- `trigger_queue_worker` — Start `worker.py` in `background` or `once` mode (with optional `dry_run=True`).

---

## 6. Public Remote Access via Cloudflare Tunnel (100% Free)

Expose your local Flow Auto-Pipeline Web UI securely to your phone or remote browser without opening router ports:

1. Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/).
2. With `uvicorn main:app --host 0.0.0.0 --port 8000` running, launch a quick tunnel:

```bash
cloudflared tunnel --url http://localhost:8000
```

Cloudflare will print a public `https://*.trycloudflare.com` URL that tunnels directly to your local server on port 8000.
