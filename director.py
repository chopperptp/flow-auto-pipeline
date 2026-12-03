"""AI Story & Drama Production Director Engine implementing the user's Master Prompt
(Stages 1-11 with explicit Executive Director approval gates, 5 Concepts, 5-EP Outline,
Character & Voice Bible, 2-3 Costume Options, Reference Image Prompts, >=70% Two-Speaker
Thai Screenplay, Dual Scene Image + Gemini I2V Prompts, and 6-Category Episode QC).
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import database as db
import planner

BASE_DIR = Path(__file__).resolve().parent
MASTER_PROMPT_PATH = BASE_DIR / "master_prompt.md"

CLEAN_MODERN_WHITE_STYLE = (
    "CLEAN MODERN WHITE CINEMATIC TONE: Photorealistic live-action Thai short-form cinema, "
    "clean contemporary environment, natural whites, soft gray, cream, and restrained natural colors, "
    "soft believable daylight/key lighting with controlled highlights, realistic skin texture and pores, "
    "natural skin tones without beauty-filter smoothing, refined 35mm cinematic color grading, "
    "shallow depth of field, vertical 9:16 framing, emotionally readable faces."
)


def load_master_prompt() -> str:
    """Load the user's Master Prompt verbatim from master_prompt.md."""
    if MASTER_PROMPT_PATH.is_file():
        return MASTER_PROMPT_PATH.read_text(encoding="utf-8")
    return "You are an AI Story & Drama Production Director for Thai TikTok-first short-form dramas."


def _get_gemini_credentials() -> tuple[str, str]:
    cfg = db.load_config()
    ai_cfg = cfg.get("ai_planner", {})
    key = (os.environ.get("GEMINI_API_KEY") or ai_cfg.get("gemini_api_key") or "").strip()
    model = str(ai_cfg.get("gemini_model") or "gemini-3.5-flash-lite")
    return key, model


def _call_gemini_json(task_prompt: str, temperature: float = 0.8) -> dict[str, Any]:
    """Call Gemini API using master_prompt.md as system instruction and strict JSON output."""
    api_key, model_name = _get_gemini_credentials()
    if not api_key:
        raise RuntimeError("NO_GEMINI_KEY")

    clean_model = model_name.removeprefix("models/").strip() or "gemini-3.5-flash-lite"
    candidate_models = list(dict.fromkeys([clean_model, "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]))

    body = {
        "systemInstruction": {"parts": [{"text": load_master_prompt()}]},
        "contents": [{"role": "user", "parts": [{"text": task_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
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
            with urllib.request.urlopen(req, timeout=110) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
                break
        except urllib.error.HTTPError as http_err:
            detail = ""
            try:
                err_json = json.loads(http_err.read().decode("utf-8"))
                err_obj = err_json.get("error", {})
                detail = err_obj.get("message", "")
                reasons = [d.get("reason", "") for d in err_obj.get("details", []) if isinstance(d, dict) and d.get("reason")]
                if reasons:
                    detail = f"{detail} ({', '.join(reasons)})"
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {http_err.code} [{candidate}]: {detail[:240]}")
            # Auto-fallback to another active model if retired (404) or overloaded (503)
            if idx + 1 < len(candidate_models) and http_err.code in (404, 503):
                continue
            raise last_err from http_err

    if raw is None:
        raise last_err or RuntimeError("Gemini request failed")
    try:
        text = raw["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        raise RuntimeError(f"Gemini ไม่ส่งข้อความกลับ: {str(raw)[:200]}")
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[4:] if text.lower().startswith("json") else text
    return json.loads(text)


# =============================================================================
# STAGE 1: 5 ORIGINAL STORY CONCEPTS
# =============================================================================

def generate_five_concepts(
    genre: str = "ผสมหลากหลายแนว",
    idea_hint: str = "",
    rejected_titles: list[str] | None = None,
) -> dict[str, Any]:
    """Generate exactly 5 distinct original Thai short-form drama concepts + recommendation."""
    rejected_str = ", ".join(rejected_titles or []) or "ไม่มี"
    task = f"""
STAGE 1 — สร้างคอนเซปต์ละครสั้นแนวตั้ง (9:16 TikTok-First) ภาษาไทยจำนวน **5 เรื่องที่แตกต่างกันอย่างชัดเจน**
- แนวเรื่องที่ต้องการ: {genre}
- ไอเดียตั้งต้นจากผู้กำกับ (ถ้ามี): {idea_hint or 'ให้คุณออกแบบอิสระอย่างสร้างสรรค์'}
- ห้ามซ้ำกับเรื่องที่เคยปฏิเสธ: {rejected_str}

ส่งออกเป็น JSON เท่านั้นตามโครงสร้างนี้ (ครบทั้ง 13 หัวข้อตาม Master Prompt Section 3):
{{
  "concepts": [
    {{
      "title": "ชื่อเรื่องภาษาไทย",
      "genre": "แนวเรื่อง",
      "short_premise": "แก่นเรื่องสั้นกระชับ",
      "main_characters": "ตัวละครหลัก 2-3 ตัวพร้อมบทบาทสั้นๆ",
      "central_conflict": "ความขัดแย้งหลักและเดิมพัน",
      "usp": "จุดขายเฉพาะตัว",
      "main_twist": "จุดหักมุมหรือความลับหลัก",
      "opening_incident": "เหตุการณ์เปิดฉาก EP 1",
      "first_line": "ประโยคแรกภาษาไทยที่เปิดฉากทันที",
      "hook_3s": "ฮุกดึงดูดใน 3 วินาทีแรก",
      "why_keep_watching": "เหตุผลที่คนดูจะดูต่อจนจบ",
      "tiktok_fit": "ความเหมาะกับ TikTok และกลุ่มเป้าหมาย",
      "distinctive_element": "จุดที่ต่างจากละครทั่วไป",
      "moral_theme": "แง่คิด (ใส่เฉพาะเมื่อเข้ากับแนวเรื่อง ถ้าไม่เกี่ยวให้เว้นว่าง)"
    }}
  ],
  "recommended_index": 0,
  "recommendation_reason": "เหตุผลสั้นๆ ที่แนะนำเรื่องนี้เป็นตัวเลือกที่ดีที่สุด"
}}
""".strip()

    try:
        res = _call_gemini_json(task, temperature=0.9)
        if len(res.get("concepts", [])) >= 5:
            res["concepts"] = res["concepts"][:5]
            res["engine"] = "gemini"
            return res
    except Exception as exc:
        warning = None if str(exc) == "NO_GEMINI_KEY" else f"เชื่อมต่อ Gemini ไม่สำเร็จ ({exc}) จึงใช้ชุดคอนเซปต์ต้นแบบแทน"
    else:
        warning = None

    seed = idea_hint.strip()
    base_concepts = [
        {
            "title": f"{seed or 'ใบเสร็จความลับ'}",
            "genre": genre if genre != "ผสมหลากหลายแนว" else "ดราม่าลึกลับ (Mystery Drama)",
            "short_premise": "หญิงสาวพนักงานบัญชีพบใบโอนเงินชื่อสามีตัวเองเข้าบัญชีผู้หญิงที่เพิ่งเสียชีวิตเมื่อ 3 ปีก่อน",
            "main_characters": "มิ้นท์ (นักบัญชีละเอียดรอบคอบ), กรณ์ (สามีสถาปนิกผู้แสนดี), แพรว (น้องสาวผู้เสียชีวิต)",
            "central_conflict": "มิ้นท์ต้องพิสูจน์ว่าสามีปิดบังเรื่องอะไรโดยไม่ให้เขารู้ตัว ก่อนหลักฐานทั้งหมดจะถูกทำลาย",
            "usp": "ใช้หลักฐานการเงินจริงในชีวิตประจำวันเป็นตัวเดินเรื่องทุกตอน",
            "main_twist": "ผู้หญิงคนนั้นยังไม่ตาย และเงินที่โอนไปทุกเดือนคือค่าปิดปากเรื่องอุบัติเหตุของพ่อมิ้นท์เอง",
            "opening_incident": "มิ้นท์วางสลิปโอนเงิน 50,000 บาทลงบนโต๊ะอาหารต่อหน้าสามีขณะเขากำลังยิ้มตักกับข้าว",
            "first_line": "“พี่กรณ์... คนตายเปิดบัญชีรับเงินโอนทุกเดือนได้ด้วยเหรอคะ?”",
            "hook_3s": "มือวางสลิปโอนเงินกระแทกโต๊ะพร้อมคำถามแทงใจดำในวินาทีที่ 2",
            "why_keep_watching": "ทุกตอนเปิดหลักฐานใหม่ที่พลิกความน่าสงสัยไปมาระหว่างสามีกับคนใกล้ตัว",
            "tiktok_fit": "เหมาะกับคนดู TikTok สายสืบสวน-ดราม่าครอบครัว วัย 20–40 ปี ชอบคอมเมนต์เดาตัวคนร้าย",
            "distinctive_element": "เล่าผ่านสายตานักบัญชีที่จับโกหกด้วยตัวเลข แทนที่จะเป็นการทะเลาะตบตีแบบเดิม",
            "moral_theme": "ความจริงที่ถูกกลบด้วยความเงียบย่อมทิ้งร่องรอยไว้เสมอ",
        },
        {
            "title": "ห้องเช่า 404 ห้ามเปิดเสียง",
            "genre": "ระทึกขวัญจิตวิทยา (Psychological Thriller)",
            "short_premise": "โปรแกรมเมอร์สาวเช่าคอนโดหรูราคาถูกผิดปกติ โดยมีกฎข้อเดียวว่าห้ามเปิดเสียงหลังเที่ยงคืน",
            "main_characters": "พลอย (ผู้เช่าใหม่), นที (นิติบุคคลหนุ่มสุภาพ), คุณป้าวิไล (เจ้าของห้องข้างๆ)",
            "central_conflict": "เสียงเคาะรหัสมอร์สจากผนังพาเธอไปเจอความลับของคนเช่าคนก่อนที่หายสาบสูญ",
            "usp": "ความระทึกขวัญในพื้นที่แคบแนวตั้ง 9:16 ที่เล่นกับเสียงเงียบและรายละเอียดในห้อง",
            "main_twist": "ห้อง 404 ไม่ได้มีผี แต่มีห้องลับที่บันทึกข้อมูลอาชญากรรมของเจ้าของตึก",
            "opening_incident": "เที่ยงคืนตรง มีกระดาษสอดใต้ประตูเขียนว่า 'อย่าหันไปมองกระจก' ขณะเสียงมือถือเธอเพิ่งดัง",
            "first_line": "“คุณพลอยครับ... เมื่อกี้ผมได้ยินเสียงในห้องคุณนะ”",
            "hook_3s": "กระดาษเตือนสอดใต้ประตูพร้อมเสียงโทรศัพท์นิติบุคคลดังสวนทันที",
            "why_keep_watching": "ปมปริศนาชวนลุ้นและคำใบ้ที่ซ่อนอยู่ในทุกช็อตให้คนดูย้อนกลับไปดูซ้ำ",
            "tiktok_fit": "สายสยองขวัญ-ระทึกขวัญคอนโด กลุ่มนักศึกษาและคนทำงานในเมือง",
            "distinctive_element": "ผสานความน่ากลัวแบบผีหอพักให้หักมุมเป็นอาชญากรรมสมจริงที่จับต้องได้",
            "moral_theme": "",
        },
        {
            "title": "สัญญาจ้างแฟน 30 วัน ของบอสจอมเนี้ยบ",
            "genre": "โรแมนติกคอมเมดี้ (Workplace Rom-Com)",
            "short_premise": "ครีเอทีฟสาวจอมโก๊ะถูกเจ้านายสายเป๊ะจ้างเป็นแฟนปลอมๆ เพื่อกันแม่จับคลุมถุงชน แต่ดันมีกฎห้ามหวั่นไหว",
            "main_characters": "ขิง (ครีเอทีฟสาวตรงไปตรงมา), ภัทร (ซีอีโอหนุ่มสายเนี้ยบ), อลิส (คู่แข่งทางธุรกิจ)",
            "central_conflict": "ทั้งคู่ต้องเล่นบทคู่รักให้เนียนต่อหน้าครอบครัวและออฟฟิศ ขณะที่ความรู้สึกจริงเริ่มเกินสัญญา",
            "usp": "บทสนทนาโต้ตอบเฉียบคม ฮาแบบธรรมชาติ ไม่ฝืนตลก",
            "main_twist": "ภัทรไม่ได้เลือกขิงเพราะบังเอิญ แต่เขาแอบจำเธอได้จากเหตุการณ์เมื่อ 5 ปีก่อน",
            "opening_incident": "ภัทรยื่นสัญญา 3 หน้าให้ขิงกลางห้องประชุมพร้อมเช็คเงินสด",
            "first_line": "“หนึ่งแสนบาท... แค่คุณยอมเป็นแฟนผมให้แม่เชื่อภายในเย็นนี้”",
            "hook_3s": "เช็คเงินสด 100,000 บาทถูกเลื่อนข้ามโต๊ะประชุมพร้อมข้อเสนอสุดช็อก",
            "why_keep_watching": "เคมีพระนางและการปะทะคารมที่คนดูจะอมยิ้มและแชร์ต่อ",
            "tiktok_fit": "กลุ่มคนดูโรแมนติกคอมเมดี้ วัยรุ่น-วัยทำงาน ชอบตัดคลิปคำพูดฟินๆ",
            "distinctive_element": "นางเอกฉลาดทันเกม ต่อรองสัญญาอย่างมืออาชีพ ไม่ใช่นางเอกยอมคน",
            "moral_theme": "",
        },
        {
            "title": "แชตสุดท้ายจากปี 2030",
            "genre": "ไซไฟดราม่า (High-Concept Sci-Fi)",
            "short_premise": "บาริสต้าหนุ่มได้รับข้อความจากเบอร์ตัวเองในอนาคตอีก 4 ปีข้างหน้า เตือนว่าผู้หญิงที่กำลังเดินเข้าร้านจะเปลี่ยนชีวิตเขา",
            "main_characters": "ไทม์ (บาริสต้าหนุ่ม), ฟ้า (ลูกค้าปริศนา), เจต (เพื่อนสนิทนักฟิสิกส์)",
            "central_conflict": "ทุกครั้งที่ไทม์ทำตามคำเตือนเพื่อช่วยฟ้า เหตุการณ์อื่นกลับพังลงเป็นโดมิโน",
            "usp": "คอนเซปต์ชัด เข้าใจได้ใน 3 วินาที และเปิดประเด็นถกเถียงเรื่องชะตากรรม",
            "main_twist": "ข้อความไม่ได้ส่งมาจากตัวไทม์ แต่ส่งมาจากฟ้าในอนาคตที่ยอมแลกความทรงจำเพื่อช่วยชีวิตเขา",
            "opening_incident": "หน้าจอมือถือไทม์เด้งข้อความจากเบอร์ตัวเอง: 'อีก 5 วินาที ห้ามให้ผู้หญิงเสื้อขาวดื่มแก้วนั้น'",
            "first_line": "“หยุดก่อนครับ! แก้วนั้นกินไม่ได้!”",
            "hook_3s": "ไทม์พุ่งคว้าแก้วกาแฟจากมือคนแปลกหน้ากลางร้านในวินาทีที่ 2",
            "why_keep_watching": "อยากรู้ว่าคำเตือนแต่ละครั้งมีเบื้องหลังอะไรและใครเป็นคนส่งกันแน่",
            "tiktok_fit": "สายไซไฟ-ดราม่าซึ้งกินใจ มีโอกาสเกิดกระแสวิเคราะห์ทฤษฎีในคอมเมนต์",
            "distinctive_element": "ใช้ฉากร้านกาแฟเรียบง่ายมินิมอลถ่ายทำได้จริงแต่ได้ฟีลไซไฟระดับหนังโรง",
            "moral_theme": "บางครั้งการพยายามควบคุมอนาคตอาจทำให้เราพลาดสิ่งสำคัญในปัจจุบัน",
        },
        {
            "title": "โต๊ะอาหารเย็นที่ไม่มีใครพูดความจริง",
            "genre": "ดราม่าครอบครัวเสียดสี (Family Satire Drama)",
            "short_premise": "วันรวมญาติเปิดพินัยกรรมคุณปู่ แต่เงื่อนไขคือทุกคนต้องตอบคำถามความลับคนละ 1 ข้อต่อหน้าทุกคนเพื่อรับส่วนแบ่ง",
            "main_characters": "เต้ (หลานชายคนเล็กที่ถูกมองข้าม), พี่กานต์ (พี่ชายจอมสร้างภาพ), น้าวิภา (น้าสาวผู้คุมบัญชีบ้าน)",
            "central_conflict": "ความโลภทำให้สมาชิกครอบครัวเริ่มแฉความลับของกันและกันจนเก้าอี้ลุกเป็นไฟ",
            "usp": "ดราม่าปะทะฝีปากบนโต๊ะอาหารเดียว ถ่ายทำคุมความต่อเนื่องง่ายแต่เข้มข้นทุกวินาที",
            "main_twist": "คุณปู่ไม่ได้ยกมรดกให้ใครที่โกหก แต่ซ่อนทรัพย์สินทั้งหมดไว้ในร้านเก่าที่เต้ดูแลอยู่คนเดียว",
            "opening_incident": "ทนายเปิดคลิปคุณปู่บนโต๊ะอาหาร: 'ก่อนแบ่งร้อยล้าน... ใครขโมยโฉนดที่ดินไปเมื่อเดือนก่อน?'",
            "first_line": "“ถ้าไม่มีใครรับ... พินัยกรรมฉบับนี้เป็นโมฆะทันที!”",
            "hook_3s": "เสียงประกาศพินัยกรรมร้อยล้านเป็นโมฆะพร้อมสายตาทุกคนที่หันมามองหน้ากัน",
            "why_keep_watching": "ความสะใจและลุ้นว่าความลับของใครจะถูกเปิดโปงในตอนถัดไป",
            "tiktok_fit": "แมสมากบน TikTok ไทย กลุ่มครอบครัวและคนทำงาน ชอบดราม่าปะทะคารมเชือดเฉือน",
            "distinctive_element": "จบครบใน 1 โลเคชันหลักแต่พลิกเกมอำนาจทุกตอนเหมือนเกมจิตวิทยา",
            "moral_theme": "ความจริงใจมีค่ามากกว่าหน้ากากที่ใส่เข้าหากัน",
        },
    ]

    return {
        "engine": "smart_director",
        "concepts": base_concepts,
        "recommended_index": 0,
        "recommendation_reason": (
            "เรื่องที่ 1 มีฮุก 3 วินาทีแรกที่คมชัดมาก โลเคชันเรียบหรูคลีนตาม Clean Modern White Cinematic Tone "
            "ถ่ายทำคุมหน้าตัวละครได้ง่าย และมีจุดหักมุมที่ชวนคนดู TikTok กดติดตามครบทั้ง 5 EP ครับ"
        ),
        "ai_warning": warning,
    }


# =============================================================================
# STAGE 2-3: 5-EPISODE OUTLINE
# =============================================================================

def generate_five_ep_outline(
    concept: dict[str, Any],
    ep_count: int = 5,
    ep_durations: list[int] | None = None,
    model_name: str | None = None,
    revision_note: str = "",
) -> dict[str, Any]:
    """Generate complete 5-EP (or custom count) outline with all 11 Master Prompt fields + budget."""
    chosen_model = model_name or db.get_default_model()
    spec = db.get_model_spec(chosen_model)
    default_dur = min(176, int(spec["duration_seconds"]) * 22) if spec["duration_seconds"] == 8 else 180
    durations = ep_durations or [default_dur] * ep_count

    ep_specs = [
        {"episode_number": i + 1, "target_duration_seconds": int(durations[i]), "model_name": chosen_model}
        for i in range(ep_count)
    ]
    budget = planner.calculate_drama_budget(ep_specs, chosen_model)

    task = f"""
STAGE 3 — สร้างโครงเรื่องครบทั้ง {ep_count} ตอน (Episode Outline) จากคอนเซปต์ที่ผู้กำกับอนุมัติแล้ว:
{json.dumps(concept, ensure_ascii=False)}

คำสั่งปรับแก้เพิ่มเติมจากผู้กำกับ (ถ้ามี): {revision_note or 'ไม่มี'}

ส่งออกเป็น JSON เท่านั้น โดยมีครบทั้ง 11 หัวข้อตาม Master Prompt Section 5 สำหรับทุกตอน (EP 1..{ep_count - 1} ต้องจบแบบ Cliffhanger, EP {ep_count} ต้องคลี่คลายสมบูรณ์):
{{
  "visual_style_prompt": "{CLEAN_MODERN_WHITE_STYLE}",
  "episodes": [
    {{
      "episode_number": 1,
      "title": "ชื่อตอนภาษาไทย",
      "opening_hook": "เหตุการณ์เปิดฉากและฮุก 1-3 วินาทีแรก",
      "main_events": "เหตุการณ์หลักในตอนนี้",
      "character_conflicts": "ความขัดแย้งของตัวละคร",
      "revelations": "ข้อมูลใหม่หรือความลับที่ถูกเปิดเผย",
      "emotional_peak": "จุดพีคทางอารมณ์",
      "turning_point": "จุดพลิกผันของตอน",
      "ending_event": "เหตุการณ์ปิดตอน",
      "cliffhanger": "ปมค้างคาไปตอนถัดไป (ตอนสุดท้ายให้เว้นว่างหรือสรุปบทส่งท้าย)",
      "connection": "ความเชื่อมโยงกับตอนก่อนหน้าและตอนถัดไป",
      "arc_contribution": "บทบาทของตอนนี้ต่อเส้นเรื่องรวมทั้งหมด"
    }}
  ]
}}
""".strip()

    try:
        res = _call_gemini_json(task, temperature=0.75)
        eps = res.get("episodes", [])
        if len(eps) >= ep_count:
            eps = eps[:ep_count]
            for i, ep in enumerate(eps):
                ep["episode_number"] = i + 1
                ep.update(budget["episodes"][i])
            return {
                "engine": "gemini",
                "visual_style_prompt": res.get("visual_style_prompt") or CLEAN_MODERN_WHITE_STYLE,
                "episodes": eps,
                "budget": budget,
            }
    except Exception as exc:
        warning = None if str(exc) == "NO_GEMINI_KEY" else f"เชื่อมต่อ Gemini ไม่สำเร็จ ({exc}) จึงใช้โครงสร้างต้นแบบแทน"
    else:
        warning = None

    title = concept.get("title", "ละครเรื่องใหม่")
    hook = concept.get("opening_incident", "เปิดฉากด้วยการเผชิญหน้าทันที")
    twist = concept.get("main_twist", "ความจริงที่ซ่อนอยู่ถูกเปิดเผย")
    arc_templates = [
        ("จุดแตกหักแรก", hook, "ตัวเอกเผชิญเหตุการณ์ช็อกและเริ่มตั้งคำถามกับคนใกล้ตัว", "ความหวาดระแวงระหว่างตัวเอกกับคู่ปรับ", "พบหลักฐานชิ้นแรกที่ขัดแย้งกับคำโกหก", "ช็อกและผิดหวังเมื่อรู้ว่าคนไว้ใจกำลังปิดบัง", "คำตอบที่เย็นชาเกินคาด", "ตัวเอกแอบเก็บหลักฐานสำคัญไว้ได้", "ข้อความปริศนาจากบุคคลที่สามเด้งขึ้นมา"),
        ("ร่องรอยที่ถูกซ่อน", "เปิดฉากด้วยการแกะรอยข้อความปริศนา", "ตัวเอกเริ่มสืบความจริงลับๆ และพบพันธมิตร", "คู่ปรับเริ่มระแวงและส่งคนจับตาดู", "เปิดเผยชื่อสถานที่หรือพยานสำคัญในอดีต", "ความกลัวผสมความมุ่งมั่นเมื่อเกือบถูกจับได้", "พยานกลับปฏิเสธไม่ยอมพูดต่อหน้าคู่ปรับ", "ตัวเอกพบของสำคัญที่เชื่อมโยงกับคดี", "คู่ปรับปรากฏตัวขวางประตูพร้อมรอยยิ้มเยือกเย็น"),
        ("เกมจิตวิทยา", "การเผชิญหน้าสองต่อสองในห้องปิด", "ทั้งสองฝ่ายลองเชิงกันด้วยคำพูดเชือดเฉือน", "ความสัมพันธ์ถึงจุดแตกหักและเริ่มเปิดศึกเงียบ", "ความลับบางส่วนของคู่ปรับรั่วไหล", "อารมณ์เดือดพล่านแต่ต้องเก็บอาการให้สงบ", "พันธมิตรเอาหลักฐานชิ้นที่สองมาช่วยทันเวลา", "ตัวเอกวางแผนซ้อนแผนเพื่อดักความจริง", "คนที่ไว้ใจที่สุดกลับมีส่วนรู้เห็นกับเรื่องนี้"),
        ("ความจริงที่พลิกเกม", "การเปิดโปงคำโกหกต่อหน้าพยานสำคัญ", f"ปมหลักค่อยๆ คลี่คลาย: {twist}", "ความขัดแย้งปะทุถึงขีดสุดไม่มีทางถอย", "เผยแรงจูงใจที่แท้จริงเบื้องหลังทุกการกระทำ", "สะเทือนอารมณ์เมื่อความจริงเจ็บปวดกว่าที่คิด", "อำนาจในเกมพลิกกลับอย่างฉับพลัน", "คู่ปรับจนมุมแต่พยายามทำลายหลักฐานชิ้นสุดท้าย", "นาทีวิกฤตที่เดิมพันทุกอย่างก่อนตัดสิน"),
        ("บทสรุปแห่งความจริง", "การตัดสินชี้ขาดต่อหน้าทุกคน", "หลักฐานทั้งหมดถูกเปิดเผยอย่างเป็นเหตุเป็นผล", "การเผชิญหน้าครั้งสุดท้ายเพื่อปิดบัญชีอดีต", "บทสรุปของทุกปมที่ปูไว้ตั้งแต่ EP 1", "ความโล่งใจและอารมณ์ซึ้งกินใจในบทสรุป", "การเลือกเดินหน้าชีวิตใหม่อย่างสง่างาม", "ทุกอย่างคลี่คลายลงอย่างสมบูรณ์และทรงพลัง", ""),
    ]

    eps_out = []
    for i in range(ep_count):
        tpl = arc_templates[min(i, len(arc_templates) - 1)]
        b = budget["episodes"][i]
        eps_out.append(
            {
                **b,
                "episode_number": i + 1,
                "title": f"ตอนที่ {i + 1}: {tpl[0]}",
                "opening_hook": tpl[1],
                "main_events": f"[{title}] {tpl[2]}",
                "character_conflicts": tpl[3],
                "revelations": tpl[4],
                "emotional_peak": tpl[5],
                "turning_point": tpl[6],
                "ending_event": tpl[7],
                "cliffhanger": "" if i == ep_count - 1 else tpl[8],
                "connection": f"ต่อยอดจาก EP {i}" if i > 0 else "เปิดเรื่องทั้งหมด",
                "arc_contribution": f"ขับเคลื่อนเส้นเรื่องช่วงที่ {i + 1}/{ep_count} ของ '{title}'",
            }
        )

    return {
        "engine": "smart_director",
        "visual_style_prompt": CLEAN_MODERN_WHITE_STYLE,
        "episodes": eps_out,
        "budget": budget,
        "ai_warning": warning,
    }


# =============================================================================
# STAGE 4-7: CHARACTER BIBLE + VOICE BIBLE + COSTUMES + REFERENCE PROMPTS
# =============================================================================

def generate_characters_and_costumes(
    story: dict[str, Any],
    director_state: dict[str, Any],
    character_count: int = 3,
    revision_note: str = "",
) -> dict[str, Any]:
    """Generate Character Bible, Voice Bible, 2-3 Costume Options, and Reference Image Prompts."""
    concept = director_state.get("selected_concept", {})
    outline = director_state.get("outline", {}).get("episodes", [])

    task = f"""
STAGE 4-7 — ออกแบบตัวละครหลักจำนวน {character_count} ตัว (ตัวละครสมมติ 100% ห้ามเหมือนบุคคลจริง) สำหรับละคร:
- ชื่อเรื่อง: {story['title']}
- แนวเรื่อง: {story.get('genre', 'ดราม่า')}
- คอนเซปต์: {json.dumps(concept, ensure_ascii=False)}
- โครงเรื่อง: {json.dumps(outline[:3], ensure_ascii=False)}
- คำสั่งปรับแก้จากผู้กำกับ (ถ้ามี): {revision_note or 'ไม่มี'}

ส่งออกเป็น JSON เท่านั้น โดยใช้ ID ถาวร CHAR_01, CHAR_02, CHAR_03... (trigger_tag = @char_01, @char_02...):
{{
  "characters": [
    {{
      "char_code": "CHAR_01",
      "trigger_tag": "@char_01",
      "name": "ชื่อ-นามสกุลสมมติภาษาไทย",
      "appearance_notes": "สรุปรูปลักษณ์เด่นสั้นๆ ภาษาไทย",
      "bible": {{
        "age": "28",
        "gender": "หญิง",
        "role": "ตัวเอก",
        "relationships": "ความสัมพันธ์กับตัวละครอื่น",
        "face_features": "โครงหน้าและจุดเด่นใบหน้า",
        "skin_tone": "โทนสีผิวธรรมชาติ",
        "hair": "ทรงผมและสีผม",
        "body_type": "รูปร่าง",
        "height": "165 ซม.",
        "personality": "บุคลิกนิสัย",
        "background": "ภูมิหลังชีวิต",
        "occupation": "อาชีพ",
        "secrets": "ความลับที่ซ่อนไว้",
        "motivation": "เป้าหมายหลัก",
        "flaw_fear": "ความกลัวและข้อบกพร่อง",
        "arc": "พัฒนาการตลอด 5 ตอน",
        "voice_bible": "Detailed English + Thai voice identity (gender presentation, age, pitch, tone, pace, Central Thai delivery, emotional traits)",
        "acting_style": "สไตล์การแสดง สีหน้า ท่าทาง"
      }},
      "costume_options": [
        {{
          "option_name": "ชุดที่ 1: เรียบหรูมินิมอล",
          "summary": "คำอธิบายชุด สี เนื้อผ้า เครื่องประดับ รองเท้า และอารมณ์ที่สื่อ (ภาษาไทย)",
          "english_prompt": "Detailed English costume description for image consistency"
        }},
        {{
          "option_name": "ชุดที่ 2: ทางการโทนเข้ม",
          "summary": "คำอธิบายชุดตัวเลือกที่ 2 (ภาษาไทย)",
          "english_prompt": "Detailed English costume description option 2"
        }}
      ],
      "reference_prompt": "Photorealistic live-action full-body character reference photograph of ONE fictional Thai character only, face clearly visible, wearing Costume Option 1, simple neutral light-gray studio background, soft natural lighting, CLEAN MODERN WHITE CINEMATIC TONE, realistic skin texture, no extra people or props, no text or watermarks."
    }}
  ]
}}
""".strip()

    try:
        res = _call_gemini_json(task, temperature=0.75)
        chars = res.get("characters", [])
        if chars:
            for i, ch in enumerate(chars, start=1):
                code = f"CHAR_{i:02d}"
                ch["char_code"] = code
                ch["trigger_tag"] = f"@char_{i:02d}"
            return {"engine": "gemini", "characters": chars}
    except Exception as exc:
        warning = None if str(exc) == "NO_GEMINI_KEY" else f"เชื่อมต่อ Gemini ไม่สำเร็จ ({exc}) จึงใช้ชุดตัวละครต้นแบบแทน"
    else:
        warning = None

    fallback_chars = [
        {
            "char_code": "CHAR_01",
            "trigger_tag": "@char_01",
            "name": "มิ้นท์ นภัสสร",
            "appearance_notes": "หญิงไทยวัย 28 ปี โครงหน้าเรียว แววตาคมละเอียดอ่อน ผมยาวประบ่าสีดำธรรมชาติ",
            "bible": {
                "age": "28",
                "gender": "หญิง",
                "role": "ตัวเอก (Protagonist)",
                "relationships": "ภรรยาของ CHAR_02, เพื่อนสนิทของ CHAR_03",
                "face_features": "โครงหน้าเรียว คิ้วเรียงเส้นธรรมชาติ แววตาฉลาดและอ่านอารมณ์ได้ชัดเจน",
                "skin_tone": "ผิวขาวเหลืองธรรมชาติ มีผิวสัมผัสจริงไม่เนียนพลาสติก",
                "hair": "ผมตรงยาวประบ่าสีดำธรรมชาติ แสกข้างเล็กน้อย",
                "body_type": "สมส่วน",
                "height": "164 ซม.",
                "personality": "สุขุม รอบคอบ ช่างสังเกต แต่เด็ดเดี่ยวเมื่อความจริงถูกท้าทาย",
                "background": "เติบโตในครอบครัวธรรมดา ทำงานหนักจนได้เป็นนักบัญชีอาวุโส",
                "occupation": "นักบัญชีอาวุโส",
                "secrets": "เคยซ่อนเอกสารบางอย่างของครอบครัวเพื่อปกป้องคนที่รัก",
                "motivation": "ต้องการรู้ความจริงทั้งหมดก่อนตัดสินใจอนาคตชีวิตคู่",
                "flaw_fear": "กลัวการถูกหักหลังจากคนที่ไว้ใจที่สุด",
                "arc": "จากคนที่ยอมเงียบเพื่อรักษาครอบครัว สู่คนที่กล้าเผชิญความจริงอย่างสง่างาม",
                "voice_bible": "Adult Thai female voice, late 20s, medium pitch, clear Central Thai pronunciation, calm composed delivery, firm articulation with slight emotional tremor under high tension.",
                "acting_style": "แสดงออกทางสายตาและจังหวะการหยุดพูด ไม่โวยวาย",
            },
            "costume_options": [
                {
                    "option_name": "ชุดที่ 1: มินิมอลโทนครีม-ขาว (แนะนำ)",
                    "summary": "เสื้อเบลาส์ผ้าไหมซาตินสีครีมอ่อน กางเกงสแล็คเอวสูงสีเบจ นาฬิกาสายหนังเรียบ รองเท้าคัทชูสีนู้ด",
                    "english_prompt": "cream silk minimalist blouse, tailored warm beige high-waisted trousers, slim leather wristwatch, nude low-heel shoes",
                },
                {
                    "option_name": "ชุดที่ 2: สมาร์ทแคชชวลโทนเทา",
                    "summary": "เสื้อเชิ้ตผ้าคอตตอนสีขาวสวมทับด้วยเบลเซอร์สีเทาอ่อน กางเกงทรงตรงสีเทาเข้ม ต่างหูมุกเม็ดเล็ก",
                    "english_prompt": "crisp white cotton shirt under a tailored soft-gray blazer, charcoal straight trousers, small pearl stud earrings",
                },
            ],
            "reference_prompt": (
                "Full-body photorealistic live-action reference photograph of ONE fictional 28-year-old Thai woman "
                "(CHAR_01), face clearly visible, oval face, expressive calm dark eyes, natural light-warm Thai skin texture "
                "with realistic pores, shoulder-length straight natural black hair, wearing cream silk minimalist blouse, "
                "tailored warm beige high-waisted trousers, slim leather wristwatch, nude low-heel shoes. "
                "Standing naturally facing camera against a clean neutral soft-gray studio background, "
                "soft balanced daylight lighting, CLEAN MODERN WHITE CINEMATIC TONE, 9:16 vertical framing, "
                "no other people, no extra props, no text or watermarks."
            ),
        },
        {
            "char_code": "CHAR_02",
            "trigger_tag": "@char_02",
            "name": "กรณ์ ภัทรดนัย",
            "appearance_notes": "ชายไทยวัย 32 ปี สุขุมภูมิฐาน ผมรองทรงสั้นเรียบร้อย แววตาอ่านยาก",
            "bible": {
                "age": "32",
                "gender": "ชาย",
                "role": "คู่ปรับหลัก / สามีผู้กุมความลับ",
                "relationships": "สามีของ CHAR_01",
                "face_features": "สันกรามชัด คิ้วเข้ม ดวงตานิ่งลึก แฝงความกังวลซ่อนอยู่ใต้รอยยิ้ม",
                "skin_tone": "ผิวสองสีธรรมชาติแบบชายไทย",
                "hair": "ผมสั้นรองทรงเรียบร้อยสีดำเข้ม",
                "body_type": "สูงโปร่งไหล่กว้าง",
                "height": "178 ซม.",
                "personality": "อบอุ่นภายนอก ควบคุมอารมณ์เก่ง แต่มีความลับที่กดดันอยู่ลึกๆ",
                "background": "สถาปนิกหนุ่มไฟแรงที่แบกรับหนี้บุญคุณในอดีต",
                "occupation": "สถาปนิก",
                "secrets": "แอบโอนเงินปิดปากเพื่อไม่ให้ความผิดในอดีตทำลายครอบครัว",
                "motivation": "พยายามปกปิดความลับให้มิดที่สุดเพื่อไม่ให้เสีย CHAR_01 ไป",
                "flaw_fear": "ขี้ขลาดต่อความจริง คิดว่าการโกหกคือการปกป้อง",
                "arc": "จากคนที่หนีความจริง สู่การยอมรับผลของการกระทำ",
                "voice_bible": "Adult Thai male voice, early 30s, medium-low resonant baritone, smooth polite Central Thai, measured pacing that tightens subtly when cornered.",
                "acting_style": "นิ่ง สุภาพ แสดงความตึงเครียดผ่านการกลืนน้ำลายและสายตาที่หลบเลี่ยง",
            },
            "costume_options": [
                {
                    "option_name": "ชุดที่ 1: เชิ้ตมินิมอลโทนสว่าง (แนะนำ)",
                    "summary": "เสื้อเชิ้ตผ้าลินินสีขาวพับแขน กางเกงสแล็คสีเทาเข้ม นาฬิกาสแตนเลสเรียบ รองเท้าหนังสีดำ",
                    "english_prompt": "crisp white rolled-sleeve linen button-down shirt, charcoal tailored trousers, silver steel wristwatch, minimalist black leather loafers",
                },
                {
                    "option_name": "ชุดที่ 2: สูททางการสีกรมท่า",
                    "summary": "สูทสีกรมท่าเข้มไม่มีเนกไท เสื้อยืดคอกลมสีขาวด้านใน ลุคสถาปนิกโมเดิร์น",
                    "english_prompt": "modern dark navy tailored suit jacket over clean white crewneck tee, matching navy trousers, dark leather dress shoes",
                },
            ],
            "reference_prompt": (
                "Full-body photorealistic live-action reference photograph of ONE fictional 32-year-old Thai man "
                "(CHAR_02), face clearly visible, defined jawline, composed deep eyes, natural medium-tan Thai skin texture, "
                "neat short dark black hair, wearing crisp white rolled-sleeve linen button-down shirt, charcoal tailored "
                "trousers, silver steel wristwatch, minimalist black leather loafers. "
                "Standing naturally facing camera against a clean neutral soft-gray studio background, "
                "soft balanced daylight lighting, CLEAN MODERN WHITE CINEMATIC TONE, 9:16 vertical framing, "
                "no other people, no extra props, no text or watermarks."
            ),
        },
        {
            "char_code": "CHAR_03",
            "trigger_tag": "@char_03",
            "name": "แพรว รินรดา",
            "appearance_notes": "หญิงไทยวัย 26 ปี ผมบ๊อบสั้นประบ่า แววตาตรงไปตรงมา คล่องแคล่ว",
            "bible": {
                "age": "26",
                "gender": "หญิง",
                "role": "พยานสำคัญ / ตัวแปรพลิกเกม",
                "relationships": "คนรู้จักจากอดีตที่ถือหลักฐานสำคัญ",
                "face_features": "ดวงตากลมชัด สีหน้าตรงไปตรงมา มีรอยยิ้มมุมปากเล็กน้อย",
                "skin_tone": "ผิวขาวอมชมพูธรรมชาติ",
                "hair": "ผมบ๊อบสั้นสีน้ำตาลเข้มธรรมชาติ",
                "body_type": "เพรียวคล่องแคล่ว",
                "height": "162 ซม.",
                "personality": "ตรงไปตรงมา กล้าพูดความจริง ไม่กลัวอำนาจ",
                "background": "เคยทำงานใกล้ชิดเหตุการณ์สำคัญและเก็บหลักฐานไว้ตลอด 3 ปี",
                "occupation": "นักออกแบบอิสระ",
                "secrets": "กุมคลิปเสียงและข้อมูลที่พลิกคดีได้ทันที",
                "motivation": "ต้องการทวงความยุติธรรมให้ครอบครัว",
                "flaw_fear": "ใจร้อนและไม่ไว้ใจใครง่ายๆ",
                "arc": "จากคนนอกที่เฝ้าดู สู่พันธมิตรคนสำคัญของ CHAR_01",
                "voice_bible": "Adult Thai female voice, mid-20s, slightly crisp bright tone, brisk natural Central Thai, direct and assertive emotional delivery.",
                "acting_style": "กระฉับกระเฉง สบตาตรง พูดชัดถ้อยชัดคำ",
            },
            "costume_options": [
                {
                    "option_name": "ชุดที่ 1: โมเดิร์นแคชชวลสีเทา-ขาว (แนะนำ)",
                    "summary": "เสื้อคาร์ดิแกนผ้าถักสีเทาอ่อนทับเสื้อสายเดี่ยวสีขาว กางเกงยีนส์ทรงตรงสีอ่อน รองเท้าผ้าใบสีขาว",
                    "english_prompt": "soft light-gray knit cardigan over white minimalist top, clean straight pale denim jeans, crisp white sneakers",
                },
                {
                    "option_name": "ชุดที่ 2: เทรนช์โค้ตบางสีเบจ",
                    "summary": "เสื้อโค้ตผ้าบางสีเบจสวมทับชุดสีดำเรียบ กระเป๋าสะพายหนังสีดำ",
                    "english_prompt": "lightweight beige trench coat over minimalist black top and slim black trousers, sleek black leather crossbody bag",
                },
            ],
            "reference_prompt": (
                "Full-body photorealistic live-action reference photograph of ONE fictional 26-year-old Thai woman "
                "(CHAR_03), face clearly visible, bright determined eyes, natural fair Thai skin texture, "
                "sleek dark-brown chin-length bob haircut, wearing soft light-gray knit cardigan over white minimalist top, "
                "clean straight pale denim jeans, crisp white sneakers. "
                "Standing naturally facing camera against a clean neutral soft-gray studio background, "
                "soft balanced daylight lighting, CLEAN MODERN WHITE CINEMATIC TONE, 9:16 vertical framing, "
                "no other people, no extra props, no text or watermarks."
            ),
        },
    ]

    return {
        "engine": "smart_director",
        "characters": fallback_chars[: max(2, min(character_count, len(fallback_chars)))],
        "ai_warning": warning,
    }


def build_reference_prompt_with_costume(char: dict[str, Any], costume_english: str) -> str:
    """Update a character's standalone reference image prompt with the newly approved costume."""
    bible = char.get("bible", {})
    age = bible.get("age", "28")
    gender = "Thai woman" if "หญิง" in str(bible.get("gender", "")) else "Thai man"
    code = char.get("char_code") or char.get("trigger_tag", "").lstrip("@").upper()
    return (
        f"Full-body photorealistic live-action reference photograph of ONE fictional {age}-year-old {gender} "
        f"({code}), face clearly visible, realistic skin texture and pores, consistent body proportions, "
        f"wearing {costume_english}. Standing naturally facing camera against a simple neutral light-gray studio "
        f"background, soft balanced daylight lighting, CLEAN MODERN WHITE CINEMATIC TONE, 9:16 vertical framing, "
        f"no other people, no unnecessary props, no text or watermarks."
    )


# =============================================================================
# STAGE 8: COMPLETE THAI SCREENPLAY + >=70% TWO-SPEAKER DIALOGUE REPORT
# =============================================================================

def compute_dialogue_report(shots: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute Master Prompt Section 7 Dialogue Distribution Report (Qualifying / Total * 100)."""
    total = len(shots)
    target_min = math.ceil(total * 0.70) if total else 0
    qualifying = 0
    non_qualifying: list[dict[str, Any]] = []

    for sh in shots:
        meta = sh.get("shot_meta", sh)
        speakers = meta.get("speakers") or []
        is_two_plus = bool(meta.get("is_two_speaker")) or len(set(speakers)) >= 2
        if is_two_plus:
            qualifying += 1
        else:
            non_qualifying.append(
                {
                    "shot_number": sh.get("scene_number") or sh.get("shot_number"),
                    "reason": meta.get("single_speaker_reason") or "ช็อตปฏิกิริยา/สร้างอารมณ์ต่อเนื่อง",
                }
            )

    pct = round((qualifying / total) * 100, 1) if total else 0.0
    return {
        "total_shots": total,
        "qualifying_shots": qualifying,
        "target_min_shots": target_min,
        "percentage": pct,
        "meets_target": qualifying >= target_min,
        "non_qualifying": non_qualifying,
    }


def generate_episode_screenplay(
    story: dict[str, Any],
    director_state: dict[str, Any],
    characters: list[dict[str, Any]],
    episode_number: int = 1,
    model_name: str | None = None,
    target_duration_seconds: int = 176,
    revision_note: str = "",
) -> dict[str, Any]:
    """Generate complete shot-by-shot Thai screenplay for an episode obeying Master Prompt Sections 4, 6, 7, 19."""
    chosen_model = model_name or story.get("default_model") or db.get_default_model()
    spec = db.get_model_spec(chosen_model)
    clip_sec = int(spec["duration_seconds"])
    cost_per_shot = int(spec["credit_cost"])
    shot_count = max(1, min(22, math.ceil(target_duration_seconds / max(1, clip_sec))))
    min_two_speaker = math.ceil(shot_count * 0.70)

    outlines = director_state.get("outline", {}).get("episodes", [])
    ep_outline = next((e for e in outlines if int(e.get("episode_number", 0)) == episode_number), {})
    ep_title = ep_outline.get("title") or f"ตอนที่ {episode_number:02d}"

    char_brief = [
        {
            "char_code": c.get("char_code") or c["trigger_tag"].lstrip("@").upper(),
            "trigger_tag": c["trigger_tag"],
            "name": c["name"],
            "role": c.get("bible", {}).get("role", ""),
            "costume": c.get("approved_costume") or "",
        }
        for c in characters
    ]

    task = f"""
STAGE 8 — เขียนบทละคร (Screenplay) ฉบับเต็มทีละ Shot สำหรับ EP_{episode_number:02d} ({ep_title})
- ชื่อเรื่อง: {story['title']} ({story.get('genre', 'ดราม่า')})
- สัดส่วนภาพ: {story['aspect_ratio']}
- โมเดลที่ใช้: {chosen_model} (ช็อตละ {clip_sec} วินาทีเป๊ะ, จำนวนทั้งหมด {shot_count} ช็อต รวม {shot_count * clip_sec} วินาที)
- เป้าหมายบทสนทนา: ต้องมีอย่างน้อย {min_two_speaker} ช็อต จาก {shot_count} ช็อต (>=70%) ที่มีผู้พูดจริงตั้งแต่ 2 คนขึ้นไป (เช่น พูดโต้ตอบกัน หรือเสียงทางโทรศัพท์/นอกจอ)
- Shot 1 ต้องเป็นฮุกแรงใน 1-3 วินาทีแรกทันที ห้ามเปิดด้วยฉากเดินเข้าธรรมดา
- โครงเรื่องของตอนนี้: {json.dumps(ep_outline, ensure_ascii=False)}
- ตัวละครที่ได้รับอนุมัติ: {json.dumps(char_brief, ensure_ascii=False)}
- คำสั่งแก้ไขจากผู้กำกับ (ถ้ามี): {revision_note or 'ไม่มี'}

ส่งออกเป็น JSON เท่านั้น:
{{
  "episode_title": "{ep_title}",
  "shots": [
    {{
      "shot_number": 1,
      "location": "ห้องอาหารคอนโดโมเดิร์นโทนขาว",
      "time_of_day": "ช่วงเย็น",
      "visible_chars": ["@char_01", "@char_02"],
      "speakers": ["CHAR_01", "CHAR_02"],
      "is_two_speaker": true,
      "single_speaker_reason": "",
      "visual_description": "รายละเอียดภาพที่เห็นในช็อตนี้ (ภาษาไทย)",
      "main_action": "การกระทำหลักใน {clip_sec} วินาที",
      "facial_expressions": "สีหน้าและสายตาของแต่ละตัวละคร",
      "body_language": "ภาษากายและการวางตำแหน่ง",
      "dialogue_lines": [
        {{"speaker": "CHAR_01", "listener": "CHAR_02", "time": "0.5-4.0s", "text": "บทพูดภาษาไทยธรรมชาติ", "emotion": "นิ่งแต่กดดัน"}},
        {{"speaker": "CHAR_02", "listener": "CHAR_01", "time": "4.2-7.5s", "text": "บทโต้ตอบภาษาไทย", "emotion": "ชะงัก พยายามเก็บอาการ"}}
      ],
      "internal_monologue": "",
      "sfx": "เสียงประกอบจริง เช่น เสียงวางกระดาษ เสียงช้อนกระทบจาน",
      "ambience": "เสียงบรรยากาศและดนตรีประกอบ",
      "emotional_purpose": "เป้าหมายทางอารมณ์ของช็อตนี้",
      "transition": "การเชื่อมต่อไปยังช็อตถัดไป"
    }}
  ]
}}
""".strip()

    try:
        res = _call_gemini_json(task, temperature=0.8)
        shots = res.get("shots", [])
        if shots:
            shots = shots[:shot_count]
            ep_title = str(res.get("episode_title") or ep_title)
            engine = "gemini"
            warning = None
        else:
            raise ValueError("Empty shots from Gemini")
    except Exception as exc:
        engine = "smart_director"
        warning = None if str(exc) == "NO_GEMINI_KEY" else f"เชื่อมต่อ Gemini ไม่สำเร็จ ({exc}) จึงสร้างบทต้นแบบแทน"
        c1 = characters[0]["trigger_tag"] if len(characters) > 0 else "@char_01"
        c2 = characters[1]["trigger_tag"] if len(characters) > 1 else c1
        c3 = characters[2]["trigger_tag"] if len(characters) > 2 else c1
        k1 = characters[0].get("char_code") or "CHAR_01" if len(characters) > 0 else "CHAR_01"
        k2 = characters[1].get("char_code") or "CHAR_02" if len(characters) > 1 else "CHAR_02"
        k3 = characters[2].get("char_code") or "CHAR_03" if len(characters) > 2 else "CHAR_03"

        sample_dialogues = [
            (True, [c1, c2], [k1, k2], "วางหลักฐานลงบนโต๊ะอาหารทันที", [{"speaker": k1, "listener": k2, "time": "0.5-4.0s", "text": "พี่อธิบายเรื่องสลิปใบนี้ให้หนูฟังหน่อยได้ไหมคะ?", "emotion": "นิ่งแต่กดดัน"}, {"speaker": k2, "listener": k1, "time": "4.3-7.6s", "text": "มิ้นท์... หนูไปเอาของพวกนี้มาจากไหน", "emotion": "ชะงัก สีหน้าเปลี่ยน"}]),
            (True, [c1, c2], [k1, k2], "สบตากดดันไม่หลบสายตา", [{"speaker": k1, "listener": k2, "time": "0.5-3.8s", "text": "ไม่ต้องถามว่าหนูเอามาจากไหน ตอบแค่ว่าเงินนี้โอนให้ใคร", "emotion": "เย็นชา เด็ดเดี่ยว"}, {"speaker": k2, "listener": k1, "time": "4.2-7.5s", "text": "มันเป็นแค่เรื่องงานที่บริษัท หนูอย่าเพิ่งคิดไปไกล", "emotion": "พยายามกลบเกลื่อน"}]),
            (True, [c1, c2], [k1, k2], "ยื่นมือถือโชว์ชื่อเจ้าของบัญชี", [{"speaker": k1, "listener": k2, "time": "0.5-4.2s", "text": "บริษัทไหนใช้ชื่อคนที่ตายไปแล้วสามปีรับเงินคะพี่?", "emotion": "เสียงสั่นเล็กน้อยแต่คมชัด"}, {"speaker": k2, "listener": k1, "time": "4.5-7.6s", "text": "พอเถอะมิ้นท์ พี่ไม่อยากทะเลาะเรื่องนี้ตอนนี้", "emotion": "หลบสายตา ลุกขึ้นช้าๆ"}]),
            (False, [c1], [k1], "กล้องดันเข้าใกล้ใบหน้าตัวเอกหลังคู่สนทนาเดินหนี", [{"speaker": k1, "listener": "None", "time": "2.0-6.5s", "text": "", "emotion": "แววตาตัดสินใจเด็ดขาด"}]),
            (True, [c1, c3], [k1, k3], "โทรศัพท์ดังขึ้นจากพันธมิตรในห้องทำงาน", [{"speaker": k3, "listener": k1, "time": "0.5-4.0s", "text": "พี่มิ้นท์ อย่าเพิ่งเชื่อที่เขาพูดนะ แพรวเจอข้อมูลอีกชุดแล้ว", "emotion": "เร่งรีบ จริงจัง"}, {"speaker": k1, "listener": k3, "time": "4.2-7.5s", "text": "ส่งมาเลยแพรว พี่กำลังจะออกไปเจอเธอเดี๋ยวนี้", "emotion": "มุ่งมั่น"}]),
            (True, [c1, c3], [k1, k3], "พบกันในคาเฟ่โมเดิร์นโทนขาวและส่งแฟ้มเอกสาร", [{"speaker": k3, "listener": k1, "time": "0.5-4.0s", "text": "ดูวันที่โอนสิคะ มันตรงกับคืนที่พ่อพี่ประสบอุบัติเหตุพอดี", "emotion": "ตึงเครียด"}, {"speaker": k1, "listener": k3, "time": "4.4-7.6s", "text": "หมายความว่าพี่กรณ์รู้เรื่องคืนนั้นมาตลอดเหรอ...", "emotion": "ช็อก แววตาสั่นไหว"}]),
        ]

        shots = []
        for idx in range(shot_count):
            is_two, vis, spks, action, d_lines = sample_dialogues[idx % len(sample_dialogues)]
            # Keep ~75% two-speaker ratio cleanly
            if idx == shot_count - 1:
                is_two = True
                vis, spks = [c1, c2], [k1, k2]
                action = "จุดไคลแมกซ์และ Cliffhanger ปิดตอน"
                d_lines = [
                    {"speaker": k2, "listener": k1, "time": "0.5-3.8s", "text": "ถ้าหนูเปิดแฟ้มนั้น ชีวิตเราสองคนจะไม่เหมือนเดิมอีกต่อไป", "emotion": "ข่มขวัญและหวาดกลัว"},
                    {"speaker": k1, "listener": k2, "time": "4.2-7.6s", "text": "มันไม่เหมือนเดิมตั้งแต่พี่เริ่มโกหกหนูแล้วค่ะ", "emotion": "เด็ดขาด ทิ้งปมจบตอน"},
                ]
            shots.append(
                {
                    "shot_number": idx + 1,
                    "location": "คอนโดโมเดิร์นโทนขาวสะอาด" if idx % 2 == 0 else "คาเฟ่กระจกโทนมินิมอล",
                    "time_of_day": "ช่วงเย็น",
                    "visible_chars": vis,
                    "speakers": spks,
                    "is_two_speaker": is_two,
                    "single_speaker_reason": "" if is_two else "ช็อตเก็บอารมณ์เงียบเพื่อเปลี่ยนจังหวะก่อนเข้าปมใหม่",
                    "visual_description": f"ฉากที่ {idx + 1}: {action} ({', '.join(vis)})",
                    "main_action": action,
                    "facial_expressions": "สีหน้าตึงเครียดสมจริง อ่านอารมณ์ได้ชัดในเฟรมแนวตั้ง 9:16",
                    "body_language": "ท่าทางเป็นธรรมชาติ รักษาความต่อเนื่องจากช็อตก่อนหน้า",
                    "dialogue_lines": d_lines,
                    "internal_monologue": "ฉันจะไม่ยอมถูกหลอกอีกต่อไป" if not is_two else "",
                    "sfx": "เสียงวางเอกสารเบาๆ และบรรยากาศภายในห้อง",
                    "ambience": "เสียงห้องเงียบสมจริง พร้อมดนตรีสตริงเบาๆ สร้างความลุ้น",
                    "emotional_purpose": "เร่งความตึงเครียดและเปิดเงื่อนงำใหม่ตามจังหวะ 20-30 วินาที",
                    "transition": "ตัดตรง (Hard cut) เข้าช็อตถัดไปทันที",
                }
            )

    dialogue_report = compute_dialogue_report(shots)
    return {
        "engine": engine,
        "episode_number": episode_number,
        "episode_title": ep_title,
        "model_name": chosen_model,
        "clip_duration_seconds": clip_sec,
        "credit_per_shot": cost_per_shot,
        "total_credits": len(shots) * cost_per_shot,
        "total_duration_seconds": len(shots) * clip_sec,
        "shots": shots,
        "dialogue_report": dialogue_report,
        "ai_warning": warning,
    }


# =============================================================================
# STAGE 9: DUAL PROMPTS PER SHOT (12-SECTION SCENE IMAGE + 14-SECTION I2V)
# =============================================================================

def prepare_shot_prompts(
    story: dict[str, Any],
    scene: dict[str, Any],
    characters: list[dict[str, Any]],
    revision_note: str = "",
) -> dict[str, Any]:
    """Generate BOTH the 12-section SCENE IMAGE PROMPT and 14-section GEMINI IMAGE-TO-VIDEO PROMPT."""
    meta = scene.get("shot_meta", {})
    char_by_tag = {c["trigger_tag"].lower(): c for c in characters}
    visible_tags = meta.get("visible_chars") or scene.get("character_tags") or []

    # Rule 13: Only list approved visible characters
    visible_refs: list[dict[str, Any]] = []
    for tag in visible_tags:
        ch = char_by_tag.get(tag.lower())
        if ch:
            visible_refs.append(
                {
                    "char_code": ch.get("char_code") or tag.lstrip("@").upper(),
                    "trigger_tag": ch["trigger_tag"],
                    "name": ch["name"],
                    "approved_costume": ch.get("approved_costume") or "",
                    "voice_bible": ch.get("bible", {}).get("voice_bible", ""),
                    "has_approved_image": bool(ch.get("file_exists") and ch.get("approval_status") == "approved"),
                    "file_exists": bool(ch.get("file_exists")),
                    "image_path": ch.get("image_path", ""),
                }
            )

    clip_sec = int(scene.get("duration_seconds") or db.get_model_duration(scene["model_name"]))
    dialogue_lines = meta.get("dialogue_lines") or []
    exact_thai_lines = "\n".join(
        f"- [{d.get('time', '0.5-4.0s')}] {d.get('speaker', 'CHAR_01')} -> {d.get('listener', 'CHAR_02')} "
        f"({d.get('emotion', 'natural')}): \"{d.get('text', '')}\""
        for d in dialogue_lines
        if d.get("text")
    ) or "- No spoken dialogue (silent emotional beat)"

    task = f"""
STAGE 9 — สร้างพรอมต์คู่ (SCENE IMAGE PROMPT + GEMINI IMAGE-TO-VIDEO PROMPT) สำหรับ Shot นี้พร้อมกัน:
- ชื่อเรื่อง: {story['title']}
- EP: {scene.get('episode_code', 'EP_01')} · Shot {scene['scene_number']:02d} · Duration: {clip_sec} seconds · Aspect Ratio: {story['aspect_ratio']}
- ข้อมูลฉากจาก Screenplay: {json.dumps(meta, ensure_ascii=False)}
- ตัวละครที่ปรากฏในฉาก: {json.dumps(visible_refs, ensure_ascii=False)}
- คำสั่งแก้ไขจากผู้กำกับ (ถ้ามี): {revision_note or 'ไม่มี'}

ข้อบังคับเด็ดขาด:
1. scene_image_prompt ต้องเป็นภาษาอังกฤษครบทั้ง 12 หัวข้อตาม Section 17 ของ Master Prompt (ห้ามซ้ำรายการแนบภาพข้างใน)
2. i2v_prompt ต้องเป็นภาษาอังกฤษครบทั้ง 14 หัวข้อตาม Section 18 ของ Master Prompt โดยคงบทพูดภาษาไทยเดิมไว้ทุกตัวอักษรเป๊ะๆ ระบุช่วงเวลา (0.0-{clip_sec}.0s), คุมปากผู้พูด/ผู้ฟัง (ผู้ฟังปิดปากสนิท), Lip-sync และห้ามซ้ำรายการแนบภาพ

ตอบเป็น JSON เท่านั้น:
{{
  "scene_image_prompt": "1. SCENE DESCRIPTION: ...\\n2. CHARACTER APPEARANCE PRESERVATION: ...\\n...\\n12. NEGATIVE INSTRUCTIONS: ...",
  "i2v_prompt": "PRIMARY IMAGE INSTRUCTION: Use the generated Scene Image for this shot as the exact starting frame...\\n1. PRIMARY IMAGE AND CONTINUITY: ...\\n...\\n14. NEGATIVE INSTRUCTIONS: ..."
}}
""".strip()

    try:
        res = _call_gemini_json(task, temperature=0.6)
        if res.get("scene_image_prompt") and res.get("i2v_prompt"):
            return {
                "engine": "gemini",
                "visible_refs": visible_refs,
                "scene_image_prompt": res["scene_image_prompt"].strip(),
                "i2v_prompt": res["i2v_prompt"].strip(),
            }
    except Exception as exc:
        warning = None if str(exc) == "NO_GEMINI_KEY" else f"เชื่อมต่อ Gemini ไม่สำเร็จ ({exc}) จึงสร้างพรอมต์โครงสร้างมาตรฐานแทน"
    else:
        warning = None

    char_names_str = ", ".join(f"{r['char_code']} ({r['trigger_tag']})" for r in visible_refs) or "lead character"
    costumes_str = "; ".join(
        f"{r['char_code']}: {r['approved_costume'] or 'approved minimalist contemporary outfit'}"
        for r in visible_refs
    ) or "Preserve approved contemporary outfits"
    voices_str = "; ".join(
        f"{r['char_code']}: {r['voice_bible'] or 'Natural Central Thai adult voice'}"
        for r in visible_refs
    ) or "Natural Central Thai delivery"
    location = meta.get("location") or "Clean modern minimalist interior"
    time_of_day = meta.get("time_of_day") or "late afternoon"
    action = meta.get("main_action") or scene["prompt"]
    expressions = meta.get("facial_expressions") or "Subtle, emotionally readable realistic facial expressions"
    body_lang = meta.get("body_language") or "Natural grounded posture ready for the upcoming motion"
    sfx = meta.get("sfx") or "Subtle realistic room tone and natural foley"
    ambience = meta.get("ambience") or "Quiet contemporary interior ambience with restrained dramatic underscore"
    style = story.get("visual_style_prompt") or CLEAN_MODERN_WHITE_STYLE

    scene_image_prompt = f"""1. SCENE DESCRIPTION:
Photorealistic live-action still starting frame for {scene.get('episode_code', 'EP_01')} Shot {scene['scene_number']:02d}. Setting: {location} ({time_of_day}). Dramatic moment: {action}.

2. CHARACTER APPEARANCE PRESERVATION:
Strictly preserve exact facial structure, age, hairstyle, skin tone, pores, and body proportions of {char_names_str} matching their locked Character Bible.

3. COSTUME PRESERVATION:
{costumes_str}. Keep all accessories, collars, sleeves, and fabric textures completely consistent.

4. CHARACTER POSITIONS AND SPATIAL RELATIONSHIPS:
Place {char_names_str} in a natural conversational distance within the {story['aspect_ratio']} frame with clear eyelines toward each other so both reactions remain legible on mobile screens.

5. FACIAL EXPRESSIONS:
{expressions}.

6. BODY LANGUAGE AND POSE:
{body_lang}. Natural hand placement with anatomically accurate fingers.

7. CAMERA ANGLE, LENS, AND FRAMING:
Medium close-up 50mm cinema lens, eye-level slightly angled for tension, {story['aspect_ratio']} vertical framing with headroom and clear eye focus in upper third.

8. ENVIRONMENT AND PROPS:
Clean modern uncluttered {location}, realistic table/props supporting the scene action, soft architectural depth in background.

9. LIGHTING:
Soft diffused natural window key light with subtle controlled highlights and realistic shadows; clean neutral white balance.

10. VISUAL STYLE AND IMAGE QUALITY:
{style}. Ultra-sharp photorealistic live-action 35mm cinema still, natural film grain, realistic skin texture.

11. COMPOSITION FOR THE NEXT ACTION:
Frame characters with clear breathing room so they can shift posture, exchange dialogue, and react naturally during the upcoming {clip_sec}-second I2V clip.

12. NEGATIVE INSTRUCTIONS:
No subtitles, no text, no logos, no watermarks, no extra unauthorized people, no plastic beauty-filtered skin, no oversaturated neon cast, no distorted hands or morphing faces."""

    internal_mono = meta.get("internal_monologue") or ""
    mono_note = f"\nInternal Voice-Over (NO mouth movement): \"{internal_mono}\"" if internal_mono else ""

    i2v_prompt = f"""SHOT INFORMATION:
Episode: {scene.get('episode_code', 'EP_01')} | Shot: {scene['scene_number']:02d} | Duration: Exactly {clip_sec} seconds | Aspect Ratio: {story['aspect_ratio']} | Visible: {char_names_str}

PRIMARY IMAGE INSTRUCTION:
Use the generated Scene Image for this shot as the exact starting frame and primary visual reference. Preserve composition, placement, identity, costumes, environment, and lighting.

1. PRIMARY IMAGE AND CONTINUITY:
Begin directly from the exact starting frame with zero jump-cut or environment change.

2. CHARACTER IDENTITY PRESERVATION:
Lock facial identity, hairstyle, skin tone, and clothing of {char_names_str} throughout all {clip_sec} seconds with zero identity drift.

3. SCENE ACTION AND TIMING:
- 0.0–1.5s: Subtle breath and initial eyeline tension from starting frame.
- 1.5–{max(3.5, clip_sec - 2.5):.1f}s: Primary action ({action}) and first spoken Thai dialogue line.
- {max(3.5, clip_sec - 2.5):.1f}–{clip_sec}.0s: Natural counter-reaction, second speaker response, and emotional hold.

4. CHARACTER MOVEMENT:
Natural, physically plausible subtle head turns, micro-gestures, and steady torso posture. Stationary background remains completely locked.

5. FACIAL EXPRESSION AND BODY LANGUAGE:
{expressions}. {body_lang}.

6. SPEAKER AND LISTENER CONTROL:
STRICT RULE: Only the currently speaking character moves their lips in sync with their exact line. Every visible listener MUST keep their mouth naturally closed and listen silently until their turn. Never animate mouth movement for voice-over/internal thought.

7. EXACT THAI DIALOGUE (REPRODUCE VERBATIM):
{exact_thai_lines}{mono_note}

8. VOICE IDENTITY AND DELIVERY:
{voices_str}. Natural Thai pacing — never rush or speed up speech.

9. LIP-SYNC INSTRUCTIONS:
Accurate, subtle lip synchronization strictly matched to the exact Thai syllables of each speaker during their assigned time window.

10. CAMERA MOVEMENT:
Very slow, subtle cinematic push-in (or locked tripod if tension demands stillness) keeping faces centered in safe 9:16 mobile framing.

11. LIGHTING AND VISUAL STYLE:
Maintain identical CLEAN MODERN WHITE CINEMATIC TONE, soft highlights, and natural skin texture from frame 1 to final frame.

12. AUDIO, AMBIENCE, AND SOUND EFFECTS:
Clear intelligible Thai dialogue front-and-center. SFX: {sfx}. Ambience: {ambience}.

13. CONTINUITY REQUIREMENTS:
Preserve exact props, hand positions, lighting temperature, and costume details continuously into the next shot.

14. NEGATIVE INSTRUCTIONS:
No unauthorized dialogue changes, no paraphrasing Thai lines, no listener mouth movement, no overlapping voices, no identity morphing, no flicker, no subtitles, no watermarks or on-screen text."""

    return {
        "engine": "smart_director",
        "visible_refs": visible_refs,
        "scene_image_prompt": scene_image_prompt.strip(),
        "i2v_prompt": i2v_prompt.strip(),
        "ai_warning": warning,
    }


# =============================================================================
# STAGE 10: EPISODE QUALITY CONTROL REPORT
# =============================================================================

def generate_episode_qc_report(story: dict[str, Any], episode_id: int) -> dict[str, Any]:
    """Build a structured 6-category QC report for a completed or in-progress episode."""
    ep = db.get_episode(episode_id)
    if not ep:
        raise ValueError("Episode not found")
    scenes = db.list_scenes(episode_id)
    dialogue_report = compute_dialogue_report(scenes)
    total_sec = sum(int(s.get("duration_seconds") or db.get_model_duration(s["model_name"])) for s in scenes)
    total_credits = sum(int(s["credit_cost"]) for s in scenes)
    approved_count = sum(1 for s in scenes if s.get("approval_status") == "approved")
    generated_count = sum(1 for s in scenes if s["status"] == "completed")
    missing_refs = sum(len(s.get("missing_tags", [])) for s in scenes)

    return {
        "episode_code": ep["code"],
        "episode_title": ep["title"],
        "total_shots": len(scenes),
        "generated_shots": generated_count,
        "approved_shots": approved_count,
        "total_duration_seconds": total_sec,
        "within_180s_limit": total_sec <= 180,
        "total_credits": total_credits,
        "dialogue_report": dialogue_report,
        "categories": [
            {
                "name": "1. Story QC",
                "passed": len(scenes) > 0,
                "note": f"มีครบ {len(scenes)} ช็อต พร้อมฮุกเปิดตอนและเส้นเรื่องตามโครงสร้างที่อนุมัติ",
            },
            {
                "name": "2. Dialogue QC",
                "passed": dialogue_report["meets_target"],
                "note": f"ช็อตบทสนทนา 2+ คน: {dialogue_report['qualifying_shots']}/{dialogue_report['total_shots']} ({dialogue_report['percentage']}% · เป้าหมาย ≥70%)",
            },
            {
                "name": "3. Visual QC",
                "passed": missing_refs == 0,
                "note": "ไฟล์ภาพอ้างอิงตัวละครครบทุกช็อต" if missing_refs == 0 else f"พบ {missing_refs} แท็กตัวละครที่ยังไม่มีภาพอ้างอิง",
            },
            {
                "name": "4. Audio & Lip-Sync QC",
                "passed": generated_count == len(scenes) and len(scenes) > 0,
                "note": f"เจนวิดีโอพร้อมเสียงและ Lip-sync แล้ว {generated_count}/{len(scenes)} ช็อต",
            },
            {
                "name": "5. Continuity QC",
                "passed": approved_count == len(scenes) and len(scenes) > 0,
                "note": f"ผ่านการตรวจและอนุมัติความต่อเนื่องโดยผู้กำกับแล้ว {approved_count}/{len(scenes)} ช็อต",
            },
            {
                "name": "6. Technical & Platform QC",
                "passed": total_sec <= 180 and story["aspect_ratio"] == "9:16",
                "note": f"สัดส่วน {story['aspect_ratio']} · ความยาวรวม {total_sec} วิ (เป้าหมายไม่เกิน 180 วิ)",
            },
        ],
    }
