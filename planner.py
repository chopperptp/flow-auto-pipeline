"""AI Drama Script, Character Vault & Exact-Shot Episode Planner for Flow Auto-Pipeline.

Calculates exact shot counts & real credit totals from Google Flow model durations
(e.g., EP1 = 180s with 10s model -> 18 shots * model.credit_cost), and generates a full
drama script, characters, and per-shot prompts using either:
  1. Gemini API (free key from Google AI Studio, configured in config.json)
  2. Built-in Smart Storyboard Engine (works immediately offline with zero API key)
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from typing import Any

import database as db

GENRE_PRESETS: dict[str, dict[str, Any]] = {
    "ดราม่า": {
        "style": "Cinematic Thai television drama, warm moody chiaroscuro lighting, shallow depth of field, 35mm anamorphic lens, rich emotional facial expressions, natural film grain",
        "setting": "a luxurious candlelit Bangkok mansion courtyard during heavy evening rain",
        "chars": [
            ("นรินทร์ (ตัวเอก)", "@hero", "หญิงสาวสง่างาม แววตามุ่งมั่น สวมชุดเรียบหรูโทนสีเข้ม ผมยาวสลวย", "Portrait character sheet of a determined young Thai woman in elegant dark silk dress, studio neutral background, front and side view, cinematic realistic photography"),
            ("พศิน (คู่ปรับ/ตัวร้าย)", "@villain", "ชายหนุ่มสุขุม แววตาเย็นชา สวมสูทสีดำเนี้ยบ มีรังสีอำนาจและความลับซ่อนอยู่", "Portrait character sheet of a charismatic sharp-eyed Thai man in tailored black suit, subtle cold expression, studio neutral background, realistic photography"),
            ("ปานวาด (ผู้ช่วย/คนสนิท)", "@ally", "เพื่อนสนิทผู้ซื่อสัตย์ ใบหน้าอ่อนโยนแต่ไหวพริบดี แต่งกายสุภาพโทนอุ่น", "Portrait character sheet of a warm intelligent Thai confidant in soft earth-tone attire, studio neutral background, cinematic realistic photography"),
            ("คุณหญิงดารา (ผู้กุมความลับ)", "@elder", "ผู้ใหญ่ทรงอิทธิพล เครื่องประดับมุก ท่าทางสง่าน่าเกรงขาม", "Portrait character sheet of a dignified older Thai matriarch wearing pearl earrings and traditional silk shawl, studio neutral background, realistic photography"),
        ],
    },
    "พีเรียดไทย": {
        "style": "Epic Thai period cinema, golden hour lantern light, authentic traditional Thai silk textiles and carved teakwood mansion, atmospheric mist, 35mm film color grading",
        "setting": "a grand antique teakwood Thai manor beside a misty river at dusk",
        "chars": [
            ("แม่หญิงบัว (ตัวเอก)", "@hero", "หญิงไทยโบราณใบหน้าคมหวาน ห่มสไบสีงาช้าง ผ้านุ่งทอมือ แววตาเด็ดเดี่ยว", "Character reference sheet of a graceful traditional Thai period woman wearing ivory silk sabai and woven jong kraben, soft studio light, photorealistic"),
            ("คุณหลวงภพ (ผู้ทรงอำนาจ)", "@villain", "ขุนนางหนุ่มรูปงามแต่ซ่อนความทะเยอทะยาน สวมเสื้อราชปะแตนสีเข้ม", "Character reference sheet of a noble Thai period gentleman in dark traditional raj pattern tunic, stern gaze, photorealistic studio sheet"),
            ("พุดซ้อน (บ่าวคนสนิท)", "@ally", "หญิงรับใช้ผู้ภักดี คล่องแคล่ว ห่มสไบสีเปลือกไม้ รู้ความลับในเรือน", "Character reference sheet of a loyal traditional Thai attendant woman in warm brown sabai, expressive eyes, photorealistic studio sheet"),
            ("หมอผี/โหรเฒ่า", "@elder", "ชายชราผู้ลึกลับ สวมชุดผ้าฝ้ายสีหม่น พกประคำไม้เก่า", "Character reference sheet of a mysterious elderly Thai mystic in faded cotton robe holding wooden beads, photorealistic studio sheet"),
        ],
    },
    "สยองขวัญ/ลึกลับ": {
        "style": "Atmospheric psychological horror cinema, cold desaturated teal shadows, flickering tungsten light, eerie volumetric fog, suspenseful slow dolly camera, 35mm dark grain",
        "setting": "an abandoned wooden house corridor lit by a single flickering warm bulb in the fog",
        "chars": [
            ("ธันวา (ผู้สืบความจริง)", "@hero", "นักข่าวสืบสวนวัยหนุ่ม สวมแจ็กเก็ตสีเข้มถือไฟฉาย สีหน้าระแวดระวัง", "Character reference sheet of a young Thai investigative reporter in dark jacket holding a flashlight, moody neutral studio lighting, photorealistic"),
            ("เงาปริศนา (วิญญาณ/ตัวร้าย)", "@villain", "ร่างลึกลับในชุดขาวหม่นซีด แววตานิ่งลึกน่าขนลุก บรรยากาศเย็นยะเยือก", "Character reference sheet of an eerie pale ghostly figure in tattered muted white traditional attire, haunting calm eyes, neutral dark studio background"),
            ("เมษา (พยานผู้รอดชีวิต)", "@ally", "หญิงสาวที่เห็นเหตุการณ์ สวมเสื้อกันหนาวสีเทา แววตาสั่นไหวแต่กล้าหาญ", "Character reference sheet of a brave young Thai woman in grey knit sweater, intense alert eyes, realistic character sheet"),
            ("ลุงมั่น (คนเฝ้าเรือน)", "@elder", "ชายชราผู้เฝ้าสถานที่เก่า รู้คำสาปในอดีต ถือตะเกียงเจ้าพายุ", "Character reference sheet of a weathered elderly Thai caretaker holding a vintage lantern, realistic studio portrait sheet"),
        ],
    },
    "แอ็กชัน/ไซเบอร์พังก์": {
        "style": "High-budget cyberpunk neon noir cinema, wet reflective rain streets, cyan and crimson neon rim lighting, dynamic tracking camera, crisp anamorphic lens flare",
        "setting": "a rain-soaked neon rooftop overlooking a towering futuristic Bangkok skyline",
        "chars": [
            ("เคนจิ (ตัวเอก)", "@hero", "นักสู้ไซเบอร์สวมโค้ตสีดำและผ้าพันคอสีแดงสด มีรอยแผลเป็นจางๆ ที่แก้ม", "Character reference sheet of an athletic Asian cyberpunk hero wearing tattered dark trench coat and crimson scarf, subtle cheek scar, clean studio background, photorealistic"),
            ("เวกเตอร์ (หัวหน้าองค์กร)", "@villain", "ผู้บัญชาการชุดเกราะไฮเทคสีดำด้าน แว่นตาเรืองแสงสีอำพัน ท่าทางเยือกเย็น", "Character reference sheet of a sleek futuristic villain in matte black tactical armor with glowing amber visor, clean studio background, photorealistic"),
            ("โนวา (แฮกเกอร์คู่หู)", "@ally", "แฮกเกอร์อัจฉริยะ ผมสั้นสีเงิน สวมแจ็กเก็ตสตรีทเทคแวร์", "Character reference sheet of a sharp young hacker with silver short hair wearing techwear jacket, clean studio background, photorealistic"),
            ("ดร.คิระ (ผู้สร้างเทคโนโลยี)", "@elder", "นักวิทยาศาสตร์รุ่นใหญ่ สวมเสื้อกาวน์สีเทาเข้มและแว่นตาอัจฉริยะ", "Character reference sheet of a seasoned cyberpunk scientist in dark lab coat with smart glasses, clean studio background"),
        ],
    },
    "โรแมนติก": {
        "style": "Soft Korean-Thai romantic cinema, dreamy golden sunset glow, pastel bokeh lights, gentle handheld camera motion, intimate close-up portraits, 50mm f1.4 lens",
        "setting": "a cozy glass rooftop cafe bathed in warm golden-hour sunset light",
        "chars": [
            ("อิงฟ้า (นางเอก)", "@hero", "นักออกแบบสาวสดใส ยิ้มอบอุ่น สวมชุดเดรสผ้าลินินสีครีม", "Character reference sheet of a charming young Thai woman in cream linen dress, soft warm smile, clean studio background, photorealistic"),
            ("ภีม (พระเอก)", "@villain", "สถาปนิกหนุ่มอบอุ่นแต่เก็บความรู้สึก สวมเชิ้ตสีขาวพับแขน", "Character reference sheet of a handsome warm Thai architect in crisp white rolled-sleeve shirt, clean studio background, photorealistic"),
            ("ต้นข้าว (เพื่อนสนิท)", "@ally", "เพื่อนสายซัพพอร์ต อารมณ์ดี สวมเสื้อคาร์ดิแกนโทนพาสเทล", "Character reference sheet of a cheerful young Thai friend in soft pastel cardigan, clean studio background, photorealistic"),
            ("พี่กานต์ (เจ้าของร้าน)", "@elder", "บาริสต้าผู้ใหญ่ใจดี คอยให้คำปรึกษาเรื่องความรัก", "Character reference sheet of a friendly older Thai cafe owner wearing canvas apron, clean studio background"),
        ],
    },
    "แฟนตาซี": {
        "style": "Grand cinematic fantasy epic, ethereal volumetric sunbeams, floating glowing runes, richly detailed ornate costumes, sweeping crane camera shots",
        "setting": "an ancient floating stone sanctuary surrounded by golden clouds and glowing crystals",
        "chars": [
            ("อาริน (ผู้ถูกเลือก)", "@hero", "นักเดินทางหนุ่มสวมผ้าคลุมสีน้ำเงินเข้ม พกเครื่องรางคริสตัลเรืองแสง", "Character reference sheet of a young fantasy hero in deep indigo cloak carrying a glowing crystal amulet, neutral studio background, hyperrealistic"),
            ("จอมมารคาออส (ศัตรู)", "@villain", "จอมเวทชุดเกราะสีนิลและทอง แผ่รังสีพลังสีม่วงคราม", "Character reference sheet of a regal dark fantasy sorcerer in obsidian and gold armor, neutral studio background, hyperrealistic"),
            ("ไลรา (จอมเวทผู้พิทักษ์)", "@ally", "นักเวทหญิงผู้สง่างาม ชุดผ้าไหมสีเงิน ถือคทาผลึกแสง", "Character reference sheet of an elegant fantasy mage woman in silver silk robes holding a crystal staff, neutral studio background, hyperrealistic"),
            ("มหาปราชญ์ (ผู้นำทาง)", "@elder", "ปราชญ์อาวุโสเครายาว สวมชุดคลุมลายดาราศาสตร์โบราณ", "Character reference sheet of a wise ancient fantasy sage in star-embroidered robes, neutral studio background"),
        ],
    },
}

STORY_BEATS: list[tuple[str, str, str]] = [
    ("เปิดฉากบรรยากาศ", "Wide establishing crane shot slowly gliding across {setting}, setting the dramatic tone as {hero} arrives alone", "hero"),
    ("แนะนำตัวเอก", "Medium tracking shot following {hero} stepping forward with quiet determination, dramatic rim light highlighting their expression", "hero"),
    ("สัญญาณเหตุการณ์", "Close-up insert shot of a mysterious clue in {hero}'s hands, subtle camera push-in as tension rises", "hero"),
    ("พบคู่หู/พันธมิตร", "Two-shot over-the-shoulder as {ally} approaches {hero} urgently whispering critical information", "hero_ally"),
    ("การปรากฏตัวของคู่ปรับ", "Low-angle slow-motion reveal of {villain} emerging from the shadows of {setting}, commanding the room", "villain"),
    ("การเผชิญหน้าครั้งแรก", "Tense shot-reverse-shot between {hero} and {villain} locking eyes across the room, heavy atmospheric lighting", "hero_villain"),
    ("คำท้าทายและเงื่อนงำ", "Tight close-up on {villain} speaking coldly with a subtle smirk while camera slowly arcs around", "villain"),
    ("แรงกดดันที่เพิ่มขึ้น", "Handheld medium shot following {hero} reacting to the revelation, emotional conflict visible in their eyes", "hero"),
    ("การสืบค้นเบื้องหลัง", "Steadicam shot of {hero} and {ally} moving swiftly through dimly lit hallways uncovering a hidden truth", "hero_ally"),
    ("จุดพลิกผันกลางตอน", "Sudden whip-pan and dramatic lighting shift as {hero} discovers a shocking betrayal linked to {villain}", "hero_villain"),
    ("ความขัดแย้งปะทุ", "Dynamic orbiting camera capturing an intense verbal and physical confrontation between {hero} and {villain}", "hero_villain"),
    ("การช่วยเหลือทันเวลา", "Fast tracking shot as {ally} intervenes at a decisive moment, shifting the balance of power", "all"),
    ("ช่วงเวลาสะเทือนอารมณ์", "Intimate shallow-depth close-up of {hero} making a painful resolve, rain and soft backlight catching their silhouette", "hero"),
    ("แผนโต้กลับ", "Crisp medium wide shot of {hero} preparing for the final move as shadows lengthen across {setting}", "hero"),
    ("ไคลแมกซ์ประจำตอน", "Sweeping cinematic wide-to-close-up climax sequence where {hero} directly confronts {villain} amid dramatic lighting", "hero_villain"),
    ("ผลลัพธ์ที่ไม่คาดคิด", "Slow dolly-in capturing {villain}'s stunned reaction as {hero} gains the upper hand", "hero_villain"),
    ("เงื่อนงำสู่ตอนถัดไป", "Mysterious wide shot pulling back across {setting} as a new threat or secret emerges in the background", "all"),
    ("ปิดตอนแบบทิ้งปม (Cliffhanger)", "Dramatic final close-up on {hero}'s resolute eyes fading into atmospheric shadows, leaving suspense for the next episode", "hero"),
]


def format_duration_thai(total_seconds: int) -> str:
    """Format seconds into readable Thai duration, e.g. '180 วิ (3:00 นาที)'."""
    secs = max(0, int(total_seconds))
    mins, rem = divmod(secs, 60)
    if mins == 0:
        return f"{secs} วินาที"
    return f"{secs} วิ ({mins}:{rem:02d} นาที)"


def calculate_drama_budget(
    episodes_spec: list[dict[str, Any]],
    default_model_name: str,
) -> dict[str, Any]:
    """Calculate exact shot counts, clip durations, real credits, and days required."""
    quota = db.get_quota_summary()
    default_spec = db.get_model_spec(default_model_name)

    ep_breakdowns: list[dict[str, Any]] = []
    total_shots = 0
    total_target_sec = 0
    total_actual_sec = 0
    total_credits = 0

    for idx, ep in enumerate(episodes_spec, start=1):
        ep_num = int(ep.get("episode_number") or idx)
        target_sec = max(5, int(ep.get("target_duration_seconds") or 60))
        ep_model = str(ep.get("model_name") or default_model_name)
        spec = db.get_model_spec(ep_model)
        clip_sec = max(1, int(spec["duration_seconds"]))
        cost_per_shot = max(1, int(spec["credit_cost"]))

        shots = max(1, math.ceil(target_sec / clip_sec))
        actual_sec = shots * clip_sec
        ep_credits = shots * cost_per_shot

        total_shots += shots
        total_target_sec += target_sec
        total_actual_sec += actual_sec
        total_credits += ep_credits

        ep_breakdowns.append(
            {
                "episode_number": ep_num,
                "code": f"EP_{ep_num:02d}",
                "model_name": spec["name"],
                "clip_duration_seconds": clip_sec,
                "credit_per_shot": cost_per_shot,
                "target_duration_seconds": target_sec,
                "actual_duration_seconds": actual_sec,
                "shot_count": shots,
                "total_credits": ep_credits,
                "duration_label": format_duration_thai(actual_sec),
            }
        )

    daily_cap = quota["total_daily_capacity"]
    avail = quota["total_available_credits"]
    est_days = 1 if daily_cap == 0 or total_credits == 0 else max(1, math.ceil(total_credits / daily_cap))

    return {
        "default_model": default_spec["name"],
        "episode_count": len(ep_breakdowns),
        "total_shots": total_shots,
        "total_target_seconds": total_target_sec,
        "total_actual_seconds": total_actual_sec,
        "total_duration_label": format_duration_thai(total_actual_sec),
        "total_credits": total_credits,
        "available_credits": avail,
        "daily_capacity": daily_cap,
        "estimated_days": est_days,
        "episodes": ep_breakdowns,
    }


def _call_gemini_drama_planner(
    idea: str,
    genre: str,
    aspect_ratio: str,
    budget: dict[str, Any],
    character_count: int,
    api_key: str,
    gemini_model: str,
) -> dict[str, Any]:
    """Call Google Gemini API (JSON mode) to craft an original drama script, characters & exact shots."""
    ep_lines = "\n".join(
        f"- EP_{ep['episode_number']:02d}: เป้าหมาย {ep['target_duration_seconds']} วินาที "
        f"(โมเดล {ep['model_name']}, คลิปละ {ep['clip_duration_seconds']} วิ -> ต้องมีทั้งหมด {ep['shot_count']} shot เป๊ะๆ)"
        for ep in budget["episodes"]
    )

    system_prompt = (
        "You are an expert Thai serialized drama showrunner and Google Flow AI video director. "
        "Return ONLY valid JSON matching the exact schema requested."
    )
    user_prompt = f"""
สร้างแผนละครซีรีส์ฉบับสมบูรณ์จากไอเดียต่อไปนี้:
- ไอเดีย/ชื่อเรื่องตั้งต้น: {idea}
- แนวละคร: {genre}
- สัดส่วนภาพ: {aspect_ratio}
- จำนวนตัวละครหลักที่ต้องการ: {character_count} ตัว
- โครงสร้างตอนและจำนวน Shot ที่ต้องสร้างให้ครบเป๊ะทุกตอน:
{ep_lines}

ข้อกำหนดสำคัญ:
1. ชื่อเรื่อง (title), เรื่องย่อ (synopsis), ชื่อตัวละคร (name), ลักษณะตัวละคร (appearance_notes), ชื่อตอน (episodes[].title) และคำอธิบายฉากสั้นๆ (beat) ให้เขียนเป็นภาษาไทยที่สนุก น่าติดตาม
2. trigger_tag ของตัวละครต้องเป็นภาษาอังกฤษขึ้นต้นด้วย @ เช่น @hero, @villain, @ally (ไม่ซ้ำกัน)
3. visual_style_prompt, image_prompt ของแต่ละตัวละคร และ prompt ของแต่ละ shot ให้เขียนเป็นภาษาอังกฤษระดับภาพยนตร์สำหรับ Google Flow โดยต้องใส่ @trigger_tag ของตัวละครที่ปรากฏในฉากนั้นๆ ให้ตรงกับรายการตัวละครทุกครั้ง!
4. จำนวน shots ในแต่ละตอนต้องตรงตามตัวเลขที่กำหนดไว้ข้างต้นเป๊ะๆ (เช่น 18 shot สำหรับ 180 วิ) เพื่อให้ต่อกันเป็นตอนที่สมบูรณ์ตั้งแต่ต้นจนจบตอนแบบทิ้งปม

ตอบเป็น JSON รูปแบบนี้เท่านั้น:
{{
  "title": "ชื่อละครภาษาไทย",
  "synopsis": "เรื่องย่อภาษาไทย 2-4 ประโยค",
  "visual_style_prompt": "Consistent English visual style prompt for Google Flow",
  "characters": [
    {{
      "name": "ชื่อตัวละครภาษาไทย",
      "trigger_tag": "@hero",
      "appearance_notes": "ลักษณะเด่น นิสัย การแต่งกายภาษาไทย",
      "image_prompt": "Detailed English character reference sheet prompt"
    }}
  ],
  "episodes": [
    {{
      "episode_number": 1,
      "title": "ชื่อตอนที่ 1 ภาษาไทย",
      "shots": [
        {{
          "shot_number": 1,
          "beat": "สรุปเหตุการณ์สั้นๆ ภาษาไทย",
          "prompt": "Detailed cinematic English Google Flow video prompt using @hero / @villain with camera motion and lighting"
        }}
      ]
    }}
  ]
}}
""".strip()

    clean_model = gemini_model.removeprefix("models/").strip() or "gemini-3.5-flash-lite"
    candidate_models = list(dict.fromkeys([clean_model, "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]))
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.8,
            "responseMimeType": "application/json",
        },
    }
    payload_bytes = json.dumps(body).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    raw: dict[str, Any] | None = None
    last_err: RuntimeError | None = None
    for idx, candidate in enumerate(candidate_models):
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate}:generateContent"
        req = urllib.request.Request(
            endpoint,
            data=payload_bytes,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                break
        except urllib.error.HTTPError as http_err:
            detail = ""
            try:
                detail = json.loads(http_err.read().decode("utf-8")).get("error", {}).get("message", "")
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {http_err.code} [{candidate}]: {detail[:200]}")
            if idx + 1 < len(candidate_models) and http_err.code in (404, 503):
                continue
            raise last_err from http_err

    if raw is None:
        raise last_err or RuntimeError("Gemini request failed")
    text = raw["candidates"][0]["content"]["parts"][0]["text"].strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[4:] if text.lower().startswith("json") else text
    return json.loads(text)


def _generate_offline_drama_plan(
    idea: str,
    genre: str,
    aspect_ratio: str,
    budget: dict[str, Any],
    character_count: int,
) -> dict[str, Any]:
    """Generate a complete structured drama plan offline (zero API key required)."""
    preset = GENRE_PRESETS.get(genre, GENRE_PRESETS["ดราม่า"])
    clean_idea = idea.strip() or f"เงาแค้นแห่ง{genre}"
    title = clean_idea if len(clean_idea) <= 45 else clean_idea[:45].strip() + "..."

    base_chars = preset["chars"]
    characters: list[dict[str, Any]] = []
    for i in range(max(2, min(character_count, 6))):
        if i < len(base_chars):
            c_name, c_tag, c_notes, c_img_prompt = base_chars[i]
        else:
            c_name = f"ตัวละครสมทบ {i + 1}"
            c_tag = f"@cast{i + 1}"
            c_notes = f"ตัวละครสำคัญที่เกี่ยวข้องกับปมของเรื่อง {title}"
            c_img_prompt = f"Character reference sheet of supporting Thai character {i + 1} for {genre} drama, studio background, photorealistic"
        characters.append(
            {
                "name": c_name,
                "trigger_tag": c_tag,
                "appearance_notes": c_notes,
                "image_prompt": c_img_prompt,
            }
        )

    hero_tag = characters[0]["trigger_tag"]
    villain_tag = characters[1]["trigger_tag"] if len(characters) > 1 else hero_tag
    ally_tag = characters[2]["trigger_tag"] if len(characters) > 2 else hero_tag

    ep_arc_titles = [
        "จุดเริ่มต้นแห่งเงื่อนงำ",
        "ความลับที่ถูกซ่อนไว้",
        "การเผชิญหน้ากลางพายุ",
        "รอยร้าวและคำลวง",
        "แผนซ้อนแผน",
        "ความจริงที่เจ็บปวด",
        "เดิมพันครั้งสุดท้าย",
        "บทสรุปแห่งชะตากรรม",
    ]

    episodes_out: list[dict[str, Any]] = []
    for ep_budget in budget["episodes"]:
        ep_num = ep_budget["episode_number"]
        shot_count = ep_budget["shot_count"]
        clip_sec = ep_budget["clip_duration_seconds"]
        ep_model = ep_budget["model_name"]
        ep_cost = ep_budget["credit_per_shot"]

        arc_name = ep_arc_titles[(ep_num - 1) % len(ep_arc_titles)]
        shots_out: list[dict[str, Any]] = []

        for s_idx in range(shot_count):
            # Map shot index proportionally across the 18-beat dramatic arc
            beat_idx = min(
                len(STORY_BEATS) - 1,
                int(round(s_idx * (len(STORY_BEATS) - 1) / max(1, shot_count - 1))),
            )
            beat_th, prompt_tpl, _cast_key = STORY_BEATS[beat_idx]
            filled_prompt = prompt_tpl.format(
                setting=preset["setting"],
                hero=hero_tag,
                villain=villain_tag,
                ally=ally_tag,
            )
            shots_out.append(
                {
                    "shot_number": s_idx + 1,
                    "beat": f"ช็อตที่ {s_idx + 1}: {beat_th} ({clip_sec} วิ)",
                    "prompt": (
                        f"[EP{ep_num:02d} Shot {s_idx + 1:02d}/{shot_count:02d}, {clip_sec}s] "
                        f"{filled_prompt}. Story theme: {clean_idea}."
                    ),
                    "model_name": ep_model,
                    "duration_seconds": clip_sec,
                    "credit_cost": ep_cost,
                }
            )

        episodes_out.append(
            {
                "episode_number": ep_num,
                "code": f"EP_{ep_num:02d}",
                "title": f"ตอนที่ {ep_num}: {arc_name}",
                "model_name": ep_model,
                "target_duration_seconds": ep_budget["target_duration_seconds"],
                "actual_duration_seconds": ep_budget["actual_duration_seconds"],
                "shot_count": shot_count,
                "total_credits": ep_budget["total_credits"],
                "shots": shots_out,
            }
        )

    synopsis = (
        f"ละครแนว{genre}เรื่อง '{title}' บอกเล่าเรื่องราวเข้มข้นเกี่ยวกับ {clean_idea} "
        f"เมื่อ {characters[0]['name']} ({hero_tag}) ต้องเผชิญหน้ากับ {characters[1]['name']} ({villain_tag}) "
        f"ท่ามกลางความลับและจุดพลิกผันตลอดทั้ง {budget['episode_count']} ตอน"
    )

    return {
        "engine": "smart_template",
        "title": title,
        "genre": genre,
        "aspect_ratio": aspect_ratio,
        "model_name": budget["default_model"],
        "synopsis": synopsis,
        "visual_style_prompt": preset["style"],
        "characters": characters,
        "episodes": episodes_out,
        "budget": budget,
    }


def generate_drama_plan(
    idea: str,
    genre: str = "ดราม่า",
    aspect_ratio: str = "16:9",
    model_name: str | None = None,
    episodes_spec: list[dict[str, Any]] | None = None,
    character_count: int = 3,
) -> dict[str, Any]:
    """Generate a full drama plan (script, characters, episodes & exact shot/credit budget)."""
    chosen_model = model_name or db.get_default_model()
    if not episodes_spec:
        episodes_spec = [{"episode_number": 1, "target_duration_seconds": 180, "model_name": chosen_model}]

    budget = calculate_drama_budget(episodes_spec=episodes_spec, default_model_name=chosen_model)

    cfg = db.load_config()
    ai_cfg = cfg.get("ai_planner", {})
    api_key = (os.environ.get("GEMINI_API_KEY") or ai_cfg.get("gemini_api_key") or "").strip()
    gemini_model = str(ai_cfg.get("gemini_model") or "gemini-3.5-flash-lite")

    if api_key:
        try:
            raw = _call_gemini_drama_planner(
                idea=idea,
                genre=genre,
                aspect_ratio=aspect_ratio,
                budget=budget,
                character_count=character_count,
                api_key=api_key,
                gemini_model=gemini_model,
            )
            # Normalize & guarantee exact shot counts and real credit totals
            norm_chars = []
            for ch in raw.get("characters", []):
                tag = db.normalize_tag(str(ch.get("trigger_tag") or "@hero"))
                norm_chars.append(
                    {
                        "name": str(ch.get("name") or "ตัวละคร"),
                        "trigger_tag": tag,
                        "appearance_notes": str(ch.get("appearance_notes") or ""),
                        "image_prompt": str(ch.get("image_prompt") or ""),
                    }
                )
            if not norm_chars:
                raise ValueError("Gemini returned empty characters list")

            hero_tag = norm_chars[0]["trigger_tag"]
            raw_eps = raw.get("episodes", [])
            norm_eps: list[dict[str, Any]] = []
            for idx, ep_budget in enumerate(budget["episodes"]):
                src_ep = raw_eps[idx] if idx < len(raw_eps) else {}
                ep_num = ep_budget["episode_number"]
                ep_model = ep_budget["model_name"]
                clip_sec = ep_budget["clip_duration_seconds"]
                ep_cost = ep_budget["credit_per_shot"]
                target_shots = ep_budget["shot_count"]

                raw_shots = list(src_ep.get("shots", []))
                norm_shots: list[dict[str, Any]] = []
                for s_idx in range(target_shots):
                    if s_idx < len(raw_shots):
                        sh = raw_shots[s_idx]
                        prompt_txt = str(sh.get("prompt") or "").strip()
                        beat_txt = str(sh.get("beat") or f"ช็อตที่ {s_idx + 1}")
                    else:
                        beat_txt = f"ช็อตต่อเนื่องที่ {s_idx + 1}"
                        prompt_txt = (
                            f"Cinematic continuation shot of {hero_tag} in EP{ep_num:02d}, "
                            f"smooth camera motion, dramatic emotional lighting."
                        )
                    norm_shots.append(
                        {
                            "shot_number": s_idx + 1,
                            "beat": beat_txt,
                            "prompt": prompt_txt,
                            "model_name": ep_model,
                            "duration_seconds": clip_sec,
                            "credit_cost": ep_cost,
                        }
                    )

                norm_eps.append(
                    {
                        "episode_number": ep_num,
                        "code": f"EP_{ep_num:02d}",
                        "title": str(src_ep.get("title") or f"ตอนที่ {ep_num}"),
                        "model_name": ep_model,
                        "target_duration_seconds": ep_budget["target_duration_seconds"],
                        "actual_duration_seconds": ep_budget["actual_duration_seconds"],
                        "shot_count": target_shots,
                        "total_credits": ep_budget["total_credits"],
                        "shots": norm_shots,
                    }
                )

            return {
                "engine": f"gemini ({gemini_model})",
                "title": str(raw.get("title") or idea.strip() or "ละครเรื่องใหม่"),
                "genre": genre,
                "aspect_ratio": aspect_ratio,
                "model_name": budget["default_model"],
                "synopsis": str(raw.get("synopsis") or ""),
                "visual_style_prompt": str(raw.get("visual_style_prompt") or ""),
                "characters": norm_chars,
                "episodes": norm_eps,
                "budget": budget,
            }
        except Exception as exc:
            # Graceful fallback to Smart Template Engine while informing user why Gemini fell back
            plan = _generate_offline_drama_plan(idea, genre, aspect_ratio, budget, character_count)
            plan["ai_warning"] = f"เชื่อมต่อ Gemini API ไม่สำเร็จ ({exc}) จึงสร้างโครงบทด้วยระบบอัจฉริยะออฟไลน์แทน"
            return plan

    return _generate_offline_drama_plan(idea, genre, aspect_ratio, budget, character_count)
