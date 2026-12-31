import asyncio
import base64
from datetime import datetime, timedelta, timezone
import inspect
import json
import math
import os
import random
import re
import struct
import subprocess
import time
import urllib.error
import urllib.request
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

# ---------------- CANVAS & TIMING CONSTANTS ----------------
W, H = 1080, 1920
FPS = 24
SR = 24000
DESK_Y = 1268
AV_X, AV_Y = 140, 682
AV_W, AV_H = 800, 620
WM_Y_VIDEO = 1575     # Safely between caption pill (<=1502) and IG bottom chrome (~1650+)
WM_Y_COVER = 1545     # Inside Instagram 3:4 profile grid crop (y=240..1680)
CAP_Y = 1365

# ---------------- BRAND PALETTES (COHESIVE YET VARIED GRID) ----------------
INK = "#090E1A"
EMERALD = "#10B981"
EMERALD_SOFT = "#34D399"
ORANGE = "#FF6B35"
GOLD = "#FACC15"
AMBER = "#F59E0B"
CORAL = "#EF4444"
CYAN = "#22D3EE"

THEMES = {
    "midnight_orange": {
        "name": "midnight_orange",
        "bg_top": (8, 12, 24), "bg_bot": (19, 27, 46),
        "glow_l": (255, 107, 53, 66), "glow_r": (16, 185, 129, 52),
        "card_bg": (11, 18, 34, 248), "card_text": "#F8FAFC", "card_muted": "#94A3B8",
        "accent": ORANGE, "accent_2": GOLD, "good": EMERALD, "bad": CORAL,
        "hud_bg": (9, 14, 26, 242), "hud_border": "#26334D", "cap_bg": (9, 14, 26, 236),
        "light_mode": False, "jacket": "#1E293B", "cuff": ORANGE,
    },
    "midnight_emerald": {
        "name": "midnight_emerald",
        "bg_top": (7, 13, 25), "bg_bot": (15, 29, 44),
        "glow_l": (16, 185, 129, 72), "glow_r": (245, 158, 11, 56),
        "card_bg": (11, 18, 34, 248), "card_text": "#F8FAFC", "card_muted": "#94A3B8",
        "accent": EMERALD, "accent_2": GOLD, "good": EMERALD_SOFT, "bad": CORAL,
        "hud_bg": (9, 14, 26, 242), "hud_border": "#1E293B", "cap_bg": (7, 13, 25, 236),
        "light_mode": False, "jacket": "#1E293B", "cuff": EMERALD,
    },
    "crimson_alert": {
        "name": "crimson_alert",
        "bg_top": (22, 8, 14), "bg_bot": (38, 14, 24),
        "glow_l": (239, 68, 68, 68), "glow_r": (250, 204, 21, 48),
        "card_bg": (24, 12, 20, 248), "card_text": "#FFF1F2", "card_muted": "#FDA4AF",
        "accent": CORAL, "accent_2": GOLD, "good": EMERALD_SOFT, "bad": CORAL,
        "hud_bg": (24, 10, 16, 242), "hud_border": "#4C1D24", "cap_bg": (20, 8, 14, 238),
        "light_mode": False, "jacket": "#27272A", "cuff": CORAL,
    },
    "electric_indigo": {
        "name": "electric_indigo",
        "bg_top": (9, 10, 28), "bg_bot": (20, 22, 54),
        "glow_l": (99, 102, 241, 74), "glow_r": (34, 211, 238, 56),
        "card_bg": (15, 17, 42, 248), "card_text": "#F8FAFC", "card_muted": "#A5B4FC",
        "accent": CYAN, "accent_2": GOLD, "good": EMERALD_SOFT, "bad": CORAL,
        "hud_bg": (12, 14, 36, 242), "hud_border": "#312E81", "cap_bg": (10, 12, 30, 238),
        "light_mode": False, "jacket": "#1E1B4B", "cuff": CYAN,
    },
    "cream_editorial": {
        "name": "cream_editorial",
        "bg_top": (246, 242, 234), "bg_bot": (235, 228, 214),
        "glow_l": (255, 107, 53, 38), "glow_r": (16, 185, 129, 32),
        "card_bg": (255, 253, 248, 252), "card_text": "#0F172A", "card_muted": "#475569",
        "accent": ORANGE, "accent_2": "#0F172A", "good": "#059669", "bad": "#DC2626",
        "hud_bg": (15, 23, 42, 244), "hud_border": "#0F172A", "cap_bg": (15, 23, 42, 240),
        "light_mode": True, "jacket": "#0F172A", "cuff": ORANGE,
    },
}

FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
FONT_CANDIDATES_REG = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def _pick_font_path(candidates):
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[0]


FONT_BOLD = _pick_font_path(FONT_CANDIDATES_BOLD)
FONT_REG = _pick_font_path(FONT_CANDIDATES_REG)
_FONT_CACHE = {}


def load_font(path, size):
    key = (path, int(size))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    try:
        f = ImageFont.truetype(path, int(size))
    except Exception:
        try:
            f = ImageFont.truetype(FONT_BOLD, int(size))
        except Exception:
            f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


FONT_TEST = load_font(FONT_BOLD, 32)
try:
    HAS_RUPEE = bytes(FONT_TEST.getmask("\u20b9")) != bytes(FONT_TEST.getmask("\u0378"))
except Exception:
    HAS_RUPEE = False


# ---------------- TEXT HYGIENE & SAFE HELPERS ----------------

def compute_default_day():
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    start = datetime(2026, 12, 15, tzinfo=ist)
    return max(1, (now.date() - start.date()).days + 1)


def clean_keyword(raw_kw):
    return re.sub(r"[^A-Za-z0-9_]", "", str(raw_kw or "").strip()).upper()


def has_raw_expr(text):
    s = str(text or "")
    return ("{{" in s) or ("}}" in s)


def clean_tts(text):
    if not text:
        return ""
    s = str(text)
    if has_raw_expr(s):
        return ""
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = s.replace("\u20b9", " rupees ")
    s = s.replace("->", " to ").replace("→", " to ")
    s = s.replace("•", ", ")
    return re.sub(r"\s+", " ", s).strip()


def clean_en(text):
    if not text:
        return ""
    s = str(text)
    if has_raw_expr(s):
        return ""
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = s.replace("->", " → ")
    if not HAS_RUPEE:
        s = s.replace("\u20b9", "Rs.")
    out = []
    for ch in s:
        cp = ord(ch)
        if (0x20 <= cp <= 0x7E) or cp in (0x20B9, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2022, 0x2192):
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def strip_noise(text):
    """Strip emoji prompts & stray ebook price pitches while preserving real salary figures (₹9L, 24 LPA, 1.5Cr)."""
    s = clean_en(text)
    if not s:
        return ""
    s = re.sub(r"(?i)\s*,?\s*\bor\s+(?:drop\s+)?(?:a\s+)?(?:fire|flame)(?:\s+emoji)?\b", "", s)
    s = re.sub(r"(?i)\b(?:drop\s+)?(?:a\s+)?(?:fire|flame)\s+emoji\b", "", s)
    s = re.sub(
        r"(?i)\b(?:for|just|only|at)\s+(?:\brs\.?|\binr|\u20b9)\s*\d[\d,]*(?:\.\d+)?(?![lLkKcC]|\s*(?:lpa|cr|crore|lakh|lakhs))\b(?:\s*only\b)?",
        "",
        s,
    )
    s = re.sub(r"(?i)\s+(?:for|at|just|only)\s*$", "", s)
    s = re.sub(r"\s*[-–—:,/]+\s*$", "", s)
    s = re.sub(r"^\s*[-–—:,/]+\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


def clean_goal_label(goal_raw):
    g = clean_en(goal_raw)
    g = re.sub(r"(?i)^day\s*\d+\s*[-–:|/•]*\s*", "", g).strip()
    g = re.sub(r"(?i)^100\s*dev\s*playbooks\s*[•|:-]*\s*", "", g).strip() or g
    if not g or "1.5l" in g.lower() or "ebook" in g.lower():
        return "100 DEV PLAYBOOKS"
    g = re.sub(r"(?i)\bDAY\s*\d+/\d+\b", "", g).strip(" •-|:")
    return (g[:22].upper() if g else "100 DEV PLAYBOOKS")


def safe_first(lines, fallback=""):
    return lines[0] if lines else fallback


def wrap_px(draw, text, font, max_w, max_lines=3):
    text = clean_en(text)
    if not text:
        return []
    words = [w for w in text.split(" ") if w]
    if not words:
        return []
    lines, cur = [], ""
    for w in words:
        cand = w if not cur else f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    last = lines[-1].rstrip(".,;:")
                    if last and draw.textlength(last + "...", font=font) <= max_w:
                        lines[-1] = last + "..."
                    return lines
            cur = w
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines or [words[0]]


def fit_font(draw, text, max_w, sizes, path=FONT_BOLD):
    t = clean_en(text) or " "
    for sz in sizes:
        f = load_font(path, sz)
        if draw.textlength(t, font=f) <= max_w:
            return f
    return load_font(path, sizes[-1])


def fit_wrapped_font(draw, text, max_w, sizes, max_lines=2, path=FONT_BOLD):
    """Pick largest font size where ALL words fit within max_lines (never silently dropping words!)."""
    clean_t = clean_en(text) or " "
    total_words = len(clean_t.split())
    for sz in sizes:
        f = load_font(path, sz)
        lines = wrap_px(draw, clean_t, f, max_w, max_lines=max_lines)
        shown = " ".join(lines).replace("...", "").split()
        if len(lines) <= max_lines and len(shown) >= total_words and all(draw.textlength(ln, font=f) <= max_w for ln in lines):
            return f, lines
    f_min = load_font(path, sizes[-1])
    return f_min, wrap_px(draw, clean_t, f_min, max_w, max_lines=max_lines)


def lerp(a, b, u):
    return a + (b - a) * u


def ease_out_cubic(u):
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


def parse_hex(hx, alpha=255):
    hx = str(hx).lstrip("#")
    if len(hx) == 6:
        try:
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), alpha)
        except ValueError:
            pass
    return (255, 107, 53, alpha)


def draw_watermark(img_rgb, handle="@skillvault.india", y_pos=WM_Y_VIDEO, light_mode=False):
    """Locked single watermark in safe zone (never jumps, never collides with cards/captions/IG chrome)."""
    layer = Image.new("RGBA", img_rgb.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f_wm = load_font(FONT_BOLD, 24)
    txt = clean_en(handle) or "@skillvault.india"
    tw = d.textlength(txt, font=f_wm)
    col = (15, 23, 42, 122) if light_mode else (248, 250, 252, 114)
    pill_bg = (255, 255, 255, 96) if light_mode else (9, 14, 26, 98)
    cx = W // 2
    d.rounded_rectangle([cx - tw / 2 - 22, y_pos - 19, cx + tw / 2 + 22, y_pos + 19], radius=19, fill=pill_bg)
    d.text((cx, y_pos), txt, fill=col, font=f_wm, anchor="mm")
    return Image.alpha_composite(img_rgb.convert("RGBA"), layer).convert("RGB")


def draw_vector_icon(d, kind, cx, cy, size, color="#FFFFFF", bg=None, scale=1.0):
    r = (size * scale) / 2.0
    if bg:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=bg)
    if kind == "check":
        pts = [
            (cx - r * 0.42, cy + r * 0.04),
            (cx - r * 0.10, cy + r * 0.36),
            (cx + r * 0.46, cy - r * 0.30),
        ]
        d.line(pts, fill=color, width=max(4, int(size * scale * 0.15)), joint="curve")
    elif kind == "cross":
        o = r * 0.35
        lw = max(4, int(size * scale * 0.15))
        d.line([(cx - o, cy - o), (cx + o, cy + o)], fill=color, width=lw)
        d.line([(cx + o, cy - o), (cx - o, cy + o)], fill=color, width=lw)
    elif kind == "sparkle":
        pts = [
            (cx, cy - r * 0.92), (cx + r * 0.23, cy - r * 0.23),
            (cx + r * 0.92, cy), (cx + r * 0.23, cy + r * 0.23),
            (cx, cy + r * 0.92), (cx - r * 0.23, cy + r * 0.23),
            (cx - r * 0.92, cy), (cx - r * 0.23, cy - r * 0.23),
        ]
        d.polygon(pts, fill=color)
    elif kind == "warning":
        pts = [(cx, cy - r * 0.8), (cx + r * 0.8, cy + r * 0.7), (cx - r * 0.8, cy + r * 0.7)]
        d.polygon(pts, fill=color)
        d.rectangle([cx - r * 0.1, cy - r * 0.28, cx + r * 0.1, cy + r * 0.22], fill=INK)
        d.ellipse([cx - r * 0.11, cy + r * 0.34, cx + r * 0.11, cy + r * 0.56], fill=INK)
    elif kind == "lock":
        s = r * 0.72
        d.arc([cx - s * 0.55, cy - s * 0.95, cx + s * 0.55, cy + s * 0.1], 180, 360, fill=color, width=max(4, int(r * 0.22)))
        d.rounded_rectangle([cx - s * 0.82, cy - s * 0.25, cx + s * 0.82, cy + s * 0.88], radius=7, fill=color)
        d.ellipse([cx - s * 0.16, cy + s * 0.12, cx + s * 0.16, cy + s * 0.44], fill=INK)
    elif kind == "gift":
        s = r * 0.78
        d.rounded_rectangle([cx - s, cy - s * 0.35, cx + s, cy + s * 0.92], radius=8, fill=color)
        d.rounded_rectangle([cx - s * 1.1, cy - s * 0.75, cx + s * 1.1, cy - s * 0.28], radius=6, fill=color)
        d.rectangle([cx - s * 0.18, cy - s * 0.75, cx + s * 0.18, cy + s * 0.92], fill=GOLD)
        d.ellipse([cx - s * 0.62, cy - s * 1.12, cx, cy - s * 0.62], outline=GOLD, width=5)
        d.ellipse([cx, cy - s * 1.12, cx + s * 0.62, cy - s * 0.62], outline=GOLD, width=5)
    elif kind == "shield_logo":
        s = size * scale * 0.5
        shield = [
            (cx, cy - s), (cx + s * 0.82, cy - s * 0.62),
            (cx + s * 0.70, cy + s * 0.25), (cx, cy + s),
            (cx - s * 0.70, cy + s * 0.25), (cx - s * 0.82, cy - s * 0.62),
        ]
        d.polygon(shield, fill="#0B1222", outline=EMERALD)
        d.polygon([
            (cx - s * 0.42, cy - s * 0.08), (cx - s * 0.04, cy + s * 0.04),
            (cx - s * 0.04, cy + s * 0.42), (cx - s * 0.42, cy + s * 0.30),
        ], fill="#F8FAFC")
        d.polygon([
            (cx + s * 0.42, cy - s * 0.08), (cx + s * 0.04, cy + s * 0.04),
            (cx + s * 0.04, cy + s * 0.42), (cx + s * 0.42, cy + s * 0.30),
        ], fill="#F8FAFC")
        draw_vector_icon(d, "sparkle", cx, cy - s * 0.35, s * 0.44, color=GOLD)


# ---------------- PAYLOAD NORMALIZATION & PRE-RENDER GUARD ----------------

def first_non_empty(d, keys, fallback=""):
    for k in keys:
        v = d.get(k)
        if isinstance(v, list):
            clean_list = [strip_noise(x) for x in v if strip_noise(x)]
            if clean_list:
                return clean_list[0]
        else:
            s = strip_noise(v)
            if s:
                return s
    return strip_noise(fallback)


POSE_TARGETS = {
    "thumb_point": {"le": (222, 515), "lw": (236, 610), "lh": "relaxed", "re": (588, 455), "rw": (608, 338), "rh": "thumb_up", "r_front": False, "hx": 0, "hy": 0, "look_x": 0, "look_y": 0},
    "arms_up": {"le": (196, 378), "lw": (166, 248), "lh": "open", "re": (604, 378), "rw": (634, 248), "rh": "open", "r_front": False, "hx": 0, "hy": -8, "look_x": 0, "look_y": -1},
    "celebrate": {"le": (192, 366), "lw": (158, 232), "lh": "open", "re": (608, 366), "rw": (642, 232), "rh": "open", "r_front": False, "hx": 0, "hy": -10, "look_x": 0, "look_y": 0, "sparkles": True},
    "hand_chest": {"le": (222, 515), "lw": (236, 610), "lh": "relaxed", "re": (568, 495), "rw": (448, 492), "rh": "open", "r_front": True, "hx": -3, "hy": 2, "look_x": 0, "look_y": 0},
    "hands_hips": {"le": (176, 510), "lw": (244, 578), "lh": "fist", "re": (624, 510), "rw": (556, 578), "rh": "fist", "r_front": False, "hx": 0, "hy": 8, "look_x": 0, "look_y": 2},
    "open_palm": {"le": (220, 515), "lw": (236, 610), "lh": "relaxed", "re": (604, 488), "rw": (648, 396), "rh": "open", "r_front": False, "hx": 3, "hy": -2, "look_x": 3, "look_y": -3},
    "high_point": {"le": (222, 515), "lw": (236, 610), "lh": "relaxed", "re": (592, 366), "rw": (582, 186), "rh": "point_up", "r_front": False, "hx": 4, "hy": -6, "look_x": 3, "look_y": -5},
    "wave": {"le": (222, 515), "lw": (236, 610), "lh": "relaxed", "re": (600, 412), "rw": (636, 266), "rh": "open", "r_front": False, "hx": 2, "hy": -4, "look_x": 0, "look_y": 0},
    "think": {"le": (222, 515), "lw": (236, 610), "lh": "relaxed", "re": (566, 466), "rw": (472, 344), "rh": "point_up", "r_front": True, "hx": -4, "hy": -2, "look_x": -4, "look_y": -4},
}

VALID_EXPRESSIONS = ("happy_d", "grin_squint", "wow_o", "curious_o", "sad_frown", "focused_smile")


def resolve_pose_name(raw_pose):
    p = str(raw_pose or "").lower().strip()
    if p == "point":
        return "thumb_point"
    if p == "chest":
        return "hand_chest"
    if p in ("thinking", "chin"):
        return "think"
    return p if p in POSE_TARGETS else "thumb_point"


def resolve_expression_name(raw_expr, role="", ctype=""):
    e = str(raw_expr or "").lower().strip()
    if e in VALID_EXPRESSIONS:
        return e
    if role in ("MISTAKE", "TRAP", "BEFORE", "PROBLEM") or ctype in ("red_pills", "chat_fail"):
        return "sad_frown"
    if role in ("HOOK",) or ctype == "counter":
        return "wow_o"
    if role in ("TWIST", "MINDSET", "RIDDLE") or ctype == "secret_punch":
        return "curious_o"
    if ctype == "cta_gift":
        return "grin_squint"
    return "focused_smile"


def normalize_beat(raw_b, idx, total_beats, diff_card=None):
    b = dict(raw_b) if isinstance(raw_b, dict) else {"narration": str(raw_b)}
    role = str(b.get("role") or b.get("cardBadge") or "").upper().strip()

    spoken = first_non_empty(b, ("narration", "ttsText", "tts_text", "captionEn", "subtitle", "text"))
    b["narration"] = spoken
    b["ttsText"] = spoken
    b["captionEn"] = spoken
    b["highlightWord"] = re.sub(r"[^A-Za-z0-9]", "", str(b.get("highlight_word") or b.get("highlightWord") or "")).lower()

    raw_type = str(b.get("cardType") or b.get("visual_tag") or "").lower().strip()
    type_map = {
        "parable_split": "vs_split",
        "diff_bad_vs_good": "doc_teardown",
        "stepper_card": "checklist",
        "proof_badge": "counter",
        "cta_pill": "cta_gift",
        "meter_bars": "diagram_meter",
        "timeline": "timeline_cut",
    }
    ctype = type_map.get(raw_type, raw_type)
    if not ctype:
        if idx == total_beats - 1:
            ctype = "cta_gift"
        elif role == "HOOK":
            ctype = "counter"
        elif role in ("MISTAKE", "TRAP"):
            ctype = "red_pills"
        elif role in ("TWIST", "MINDSET"):
            ctype = "secret_punch"
        elif role in ("BEFORE_AFTER", "DIFF"):
            ctype = "doc_teardown"
        elif role in ("STORY", "ANALOGY", "COMPARE"):
            ctype = "diagram_meter"
        else:
            ctype = "vs_split"
    b["cardType"] = ctype

    lines = b.get("card_lines") if isinstance(b.get("card_lines"), list) else []
    lines = [strip_noise(x) for x in lines if strip_noise(x)]

    clauses = [c.strip() for c in re.split(r"[.?!;—–]+", spoken) if c.strip()]
    fb_left = lines[0] if len(lines) >= 1 else (clauses[0] if clauses else spoken)
    fb_right = lines[1] if len(lines) >= 2 else (clauses[1] if len(clauses) >= 2 else "")

    b["cardBadge"] = (first_non_empty(b, ("cardBadge", "role"), f"STEP {idx + 1}"))[:22].upper()
    b["bigStat"] = first_non_empty(b, ("bigStat", "card_title", "title"), fb_left[:38])
    b["leftPill"] = first_non_empty(b, ("leftPill", "left_text", "before_text"), fb_left)
    b["rightPill"] = first_non_empty(
        b, ("rightPill", "right_text", "after_text"),
        fb_right or ("System beats guesswork" if ctype != "chat_fail" else "Zero callbacks & lower offers"),
    )

    if isinstance(diff_card, dict) and ctype == "doc_teardown":
        if not first_non_empty(b, ("leftPill",)):
            b["leftPill"] = strip_noise(diff_card.get("before_text", "")) or b["leftPill"]
        if not first_non_empty(b, ("rightPill",)):
            b["rightPill"] = strip_noise(diff_card.get("after_text", "")) or b["rightPill"]
        if not first_non_empty(b, ("bigStat",)):
            b["bigStat"] = strip_noise(diff_card.get("top_badge", "")) or "BEFORE VS AFTER"

    raw_items = b.get("listItems")
    if isinstance(raw_items, list):
        b["listItems"] = [strip_noise(x) for x in raw_items if strip_noise(x)]
    elif lines:
        b["listItems"] = lines[:5]
    else:
        b["listItems"] = []

    lt = strip_noise(b.get("laptopText", ""))
    if not b.get("laptopTop"):
        if ":" in lt:
            p1, p2 = lt.split(":", 1)
            b["laptopTop"], b["laptopBottom"] = p1.strip()[:14], p2.strip()[:14]
        else:
            b["laptopTop"] = "SKILLVAULT"
            b["laptopBottom"] = lt[:14] if lt else "LIVE SYSTEM"

    b["role"] = role
    b["pose"] = resolve_pose_name(b.get("pose"))
    b["expression"] = resolve_expression_name(b.get("expression"), role, ctype)
    return b


def validate_payload_strict(data, beats, diff_card, steps, template_id):
    """Abort loudly before rendering if a payload would generate a broken or blank Reel."""
    raw_blob = json.dumps(data, ensure_ascii=False)
    if "{{" in raw_blob or "}}" in raw_blob:
        raise ValueError("Blocked raw n8n expression ('{{' or '}}') inside REEL_PAYLOAD.")

    spoken_count = sum(1 for b in beats if b.get("narration"))
    if spoken_count == 0 and not clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or ""):
        raise ValueError("REEL_PAYLOAD has zero speakable narration text.")

    for i, b in enumerate(beats):
        ct = b.get("cardType")
        if ct in ("chat_fail", "red_pills", "vs_split", "diagram_meter", "timeline_cut") and not (b.get("leftPill") or b.get("bigStat")):
            raise ValueError(f"Beat {i + 1} ({ct}) would render blank — missing leftPill/bigStat.")
        if ct == "secret_punch" and not (b.get("bigStat") or b.get("leftPill") or b.get("rightPill")):
            raise ValueError(f"Beat {i + 1} (secret_punch) would render blank.")

    if template_id == "template_c_diff":
        bt = strip_noise((diff_card or {}).get("before_text", ""))
        at = strip_noise((diff_card or {}).get("after_text", ""))
        if not (bt and at) and not any(b.get("leftPill") and b.get("rightPill") for b in beats):
            raise ValueError("template_c_diff requires non-empty before_text & after_text.")

    if template_id == "template_b_blueprint" and len(steps) < 3:
        raise ValueError("template_b_blueprint requires at least 3 populated steps (5 recommended).")


# ---------------- AUDIO: GEMINI 3.8 FLASH TTS (WAV-SAFE) + EDGE-TTS WORD BOUNDARIES ----------------

def read_wav_samples(wav_path):
    with wave.open(wav_path, "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    if not raw:
        return []
    return list(struct.unpack(f"<{len(raw) // 2}h", raw))


def write_wav_samples(wav_path, samples):
    clamped = [max(-32767, min(32767, int(s))) for s in samples]
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))


async def synth_continuous_tts(full_text, voice, out_mp3):
    clean_input = clean_tts(full_text)
    if not clean_input:
        raise ValueError("TTS input string is empty after cleaning.")
    print(f"[TTS] Synthesizing {len(clean_input)} chars (edge fallback={voice})")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        tts_model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts"
        tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip() or "Puck"
        tts_lang = os.environ.get("GEMINI_TTS_LANG", "en-IN").strip()
        tts_style = os.environ.get("GEMINI_TTS_STYLE", "crisp, confident, energetic Indian tech mentor explaining clearly").strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{tts_model}:generateContent"

        for attempt in range(3):
            # Attempt 1 uses en-IN languageCode + speechMetadata.style; fallback retries strip optional fields on HTTP 400
            part_obj = {"text": clean_input}
            speech_cfg = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": tts_voice}}}
            if attempt == 0:
                if tts_style:
                    part_obj["speechMetadata"] = {"style": tts_style}
                if tts_lang:
                    speech_cfg["languageCode"] = tts_lang

            payload = {
                "contents": [{"parts": [part_obj]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": speech_cfg,
                },
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=75) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                parts = body["candidates"][0]["content"]["parts"]
                inline = next((p["inlineData"] for p in parts if "inlineData" in p), None)
                if not inline:
                    raise RuntimeError(f"No inlineData audio in Gemini response: {str(body)[:300]}")
                audio_bytes = base64.b64decode(inline["data"])
                mime = str(inline.get("mimeType", "")).lower()

                # Gemini 3.8 unary returns complete RIFF WAV (header + metadata trailer) — never treat as raw PCM!
                is_riff = audio_bytes[:4] == b"RIFF"
                raw_path = "gemini_tts_raw.wav" if is_riff else "gemini_tts_raw.bin"
                with open(raw_path, "wb") as rf:
                    rf.write(audio_bytes)

                if ("pcm" in mime or "l16" in mime) and not is_riff:
                    m_rate = re.search(r"rate=(\d+)", mime)
                    in_rate = m_rate.group(1) if m_rate else "24000"
                    cmd = ["ffmpeg", "-y", "-f", "s16le", "-ar", in_rate, "-ac", "1", "-i", raw_path, "-c:a", "libmp3lame", "-q:a", "2", out_mp3]
                else:
                    cmd = ["ffmpeg", "-y", "-i", raw_path, "-c:a", "libmp3lame", "-q:a", "2", out_mp3]

                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(f"FFmpeg decode failed ({mime}): {proc.stderr[-500:]}")
                if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                    print(f"[TTS] {tts_model} succeeded ({mime}, riff={is_riff}, {os.path.getsize(out_mp3)} bytes)")
                    return [], f"{tts_model}:{tts_voice}"
                raise RuntimeError("Gemini TTS output MP3 was empty.")
            except urllib.error.HTTPError as e:
                err_txt = e.read().decode("utf-8", errors="ignore")[:500]
                print(f"[TTS] {tts_model} attempt {attempt + 1} HTTP {e.code}: {err_txt}")
            except Exception as e:
                print(f"[TTS] {tts_model} attempt {attempt + 1} error: {repr(e)}")
            await asyncio.sleep(2.0)
    else:
        print("[TTS] GEMINI_API_KEY not set; using edge-tts Indian English.")

    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": "+10%", "pitch": "+0Hz", "volume": "+0%"}
            if attempt == 0 and "boundary" in sig.parameters:
                kwargs["boundary"] = "WordBoundary"
            comm = edge_tts.Communicate(clean_input, voice, **kwargs)
            boundaries = []
            with open(out_mp3, "wb") as f:
                async for chunk in comm.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        f.write(chunk["data"])
                    elif ctype in ("SentenceBoundary", "WordBoundary"):
                        off = chunk.get("offset", 0) / 1e7
                        dur = max(0.04, chunk.get("duration", 0) / 1e7)
                        boundaries.append((ctype, off, off + dur, chunk.get("text", "")))
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                print(f"[TTS] edge-tts ({voice}) succeeded with {len(boundaries)} boundaries")
                return boundaries, f"edge-tts:{voice}"
            last_err = RuntimeError("edge-tts wrote empty MP3.")
        except Exception as e:
            last_err = e
            print(f"[TTS] edge-tts attempt {attempt + 1} error: {repr(e)}")
        await asyncio.sleep(2.0)
    raise RuntimeError(f"TTS failed completely. Last error: {repr(last_err)}")


def align_beats_to_audio(tts_texts, boundaries, voice_samples):
    """Exact WordBoundary beat splits when available; otherwise RMS silence valleys near character-weighted targets."""
    n = len(tts_texts)
    speech_dur = len(voice_samples) / float(SR)
    if n <= 1:
        return [(0.0, speech_dur)]

    word_bounds = [b for b in boundaries if b[0] == "WordBoundary"]
    if word_bounds:
        beat_word_counts = [max(0, len([w for w in re.findall(r"[A-Za-z0-9]+", t)])) for t in tts_texts]
        total_bw = sum(beat_word_counts)
        if total_bw > 0:
            splits, cur_w = [], 0
            wb_len = len(word_bounds)
            for i in range(n - 1):
                cur_w += beat_word_counts[i]
                mapped_idx = min(wb_len - 1, max(0, int(round((cur_w / float(total_bw)) * wb_len))))
                t_cut = word_bounds[mapped_idx][1]
                prev_cut = splits[-1] if splits else 0.0
                splits.append(max(prev_cut + 0.5, min(speech_dur - 0.5 * (n - 1 - i), t_cut)))
            windows, cur = [], 0.0
            for sp in splits:
                windows.append((cur, sp))
                cur = sp
            windows.append((cur, speech_dur))
            return windows

    lengths = [max(8, len(t)) for t in tts_texts]
    total_len = float(sum(lengths))
    targets, cum = [], 0.0
    for i in range(n - 1):
        cum += lengths[i]
        targets.append(speech_dur * (cum / total_len))

    sent_starts = sorted({round(b[1], 3) for b in boundaries if b[0] == "SentenceBoundary" and b[1] > 0.35})
    win = int(SR * 0.04)
    rms_curve = []
    for pos in range(0, len(voice_samples), win):
        ch = voice_samples[pos:pos + win]
        rms = math.sqrt(sum(s * s for s in ch) / max(1, len(ch)))
        rms_curve.append((pos / float(SR), rms))

    min_step = min(0.9, (speech_dur / max(1, n)) * 0.55)
    splits, prev = [], 0.0
    for idx, tgt in enumerate(targets):
        min_t = prev + min_step
        max_t = max(min_t + 0.05, speech_dur - (n - 1 - idx) * min_step)
        chosen = None
        if sent_starts:
            cands = [st for st in sent_starts if min_t <= st <= max_t and abs(st - tgt) <= 2.4]
            if cands:
                chosen = min(cands, key=lambda s: abs(s - tgt))
        if chosen is None and rms_curve:
            lo, hi = max(min_t, tgt - 1.5), min(max_t, tgt + 1.5)
            valley_cands = [x for x in rms_curve if lo <= x[0] <= hi]
            if valley_cands:
                chosen = min(valley_cands, key=lambda x: x[1])[0]
        if chosen is None:
            chosen = max(min_t, min(max_t, tgt))
        splits.append(chosen)
        prev = chosen

    windows, cur = [], 0.0
    for sp in splits:
        windows.append((cur, sp))
        cur = sp
    windows.append((cur, speech_dur))
    return windows


def build_ambient_loop():
    loop_sec = 8.0
    loop_n = int(SR * loop_sec)
    chords = [
        (73.42, 146.83, 174.61, 220.00, 261.63),
        (58.27, 116.54, 174.61, 220.00, 261.63),
        (65.41, 130.81, 164.81, 196.00, 246.94),
        (55.00, 110.00, 164.81, 196.00, 261.63),
    ]
    buf = [0.0] * loop_n
    chord_n = loop_n // 4
    for c_idx, freqs in enumerate(chords):
        start = c_idx * chord_n
        sub_f, pad_fs = freqs[0], freqs[1:]
        for i in range(chord_n):
            u = i / float(chord_n)
            t = i / float(SR)
            fade_edge = min(1.0, u / 0.08) * min(1.0, (1.0 - u) / 0.08)
            pad_env = (math.sin(math.pi * u) ** 0.35) * fade_edge
            beat_env = 0.74 + 0.26 * math.exp(-(t % 0.5) * 8.0)
            sub = math.sin(2.0 * math.pi * sub_f * t) * 0.22 * fade_edge * beat_env
            pad = sum(math.sin(2.0 * math.pi * pf * t) * 0.06 for pf in pad_fs) * pad_env
            pluck_f = pad_fs[int(t / 0.5) % len(pad_fs)]
            pluck = math.sin(2.0 * math.pi * pluck_f * t) * math.exp(-(t % 0.5) * 10.0) * 0.05
            buf[start + i] = sub + pad + pluck
    return buf


def synth_sfx(kind):
    samples = []

    def add_tone(freq_fn, dur, vol=0.10):
        n = int(SR * dur)
        phase = 0.0
        for i in range(n):
            t = i / float(SR)
            env = math.sin(math.pi * min(1.0, t / dur)) ** 0.85
            phase += 2.0 * math.pi * freq_fn(t, dur) / SR
            samples.append(math.sin(phase) * env * vol)

    if kind == "pill_pop":
        add_tone(lambda t, d: 540 + 340 * (t / d), 0.06, vol=0.09)
    elif kind == "fail_thud":
        add_tone(lambda t, d: 130 * (0.42 ** (t / d)), 0.16, vol=0.14)
    elif kind == "whisper_whoosh":
        add_tone(lambda t, d: 230 - 85 * (t / d), 0.22, vol=0.06)
    elif kind == "chime":
        for idx, base in enumerate([523.25, 659.25, 783.99, 1046.5]):
            off = int(idx * 0.055 * SR)
            tn = int(0.22 * SR)
            while len(samples) < off + tn:
                samples.append(0.0)
            for i in range(tn):
                t = i / float(SR)
                samples[off + i] += math.sin(2 * math.pi * base * t) * math.exp(-t * 10.0) * 0.08
    else:
        add_tone(lambda t, d: 460 + 280 * (t / d), 0.06, vol=0.08)
    return samples


def build_caption_timings(en_text, start_s, dur_s):
    words = [w for w in strip_noise(en_text).split(" ") if w]
    if not words or dur_s <= 0.1:
        return []
    weights = []
    for w in words:
        wt = max(2.2, len(w) * 0.88)
        if w.endswith((".", "?", "!")):
            wt += 2.4
        elif w.endswith((",", ";", ":")):
            wt += 1.2
        weights.append(wt)
    total_w = float(sum(weights))
    out, cur = [], start_s
    for w, wt in zip(words, weights):
        d_s = dur_s * (wt / total_w)
        out.append((cur, cur + d_s, w))
        cur += d_s
    return out


def chunk_timings_punchy(w_timings, max_words=3):
    if not w_timings:
        return []
    chunks, cur = [], []
    for item in w_timings:
        cur.append(item)
        word = item[2]
        if word.endswith((".", "?", "!", "—")) and len(cur) >= 1:
            chunks.append(cur)
            cur = []
        elif (word.endswith((",", ";", ":")) and len(cur) >= 2) or len(cur) >= max_words:
            chunks.append(cur)
            cur = []
    if cur:
        if chunks and len(cur) == 1 and len(chunks[-1]) < 4:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)
    return chunks


async def build_master_audio(beats, fallback_script, voice):
    tts_parts = []
    for b in beats:
        p = clean_tts(b.get("ttsText") or b.get("narration") or "")
        if p and p[-1] not in ".?!\"')":
            p += "."
        tts_parts.append(p)
    full_tts = " ".join(p for p in tts_parts if p).strip()

    if not full_tts:
        fb = clean_tts(fallback_script)
        if not fb:
            raise ValueError("No speakable text found in beats or spoken_script.")
        full_tts = fb
        tts_parts = [fb] + [""] * max(0, len(beats) - 1)

    mp3_raw = "voice_continuous.mp3"
    wav_raw = "voice_continuous.wav"
    boundaries, voice_used = await synth_continuous_tts(full_tts, voice, mp3_raw)
    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_raw, "-ar", str(SR), "-ac", "1", wav_raw],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    voice_samples = read_wav_samples(wav_raw)
    if not voice_samples:
        raise RuntimeError("Decoded TTS WAV has zero samples.")

    # Smooth 50ms tail micro-fade eliminates any TTS click/pop artifact at speech end
    fade_tail = min(len(voice_samples), int(SR * 0.05))
    for i in range(fade_tail):
        idx = len(voice_samples) - fade_tail + i
        voice_samples[idx] = int(voice_samples[idx] * (1.0 - i / float(fade_tail)))

    beat_windows = align_beats_to_audio([p or " " for p in tts_parts], boundaries, voice_samples)

    # Seamless loop tail: 0.6s after the final spoken word (no 3s dead outro!)
    tail_n = int(SR * 0.60)
    total_n = len(voice_samples) + tail_n
    total_sec = total_n / float(SR)

    loop_bed = build_ambient_loop()
    loop_n = len(loop_bed)
    mixed = [0.0] * total_n
    fade_in_n = int(SR * 0.40)
    fade_out_n = int(SR * 0.60)
    duck_env = 0.0
    block = 240

    for i in range(0, total_n, block):
        end = min(total_n, i + block)
        v_chunk = voice_samples[i:end] if i < len(voice_samples) else []
        rms = math.sqrt(sum(s * s for s in v_chunk) / max(1, len(v_chunk))) / 32767.0 if v_chunk else 0.0
        duck_env = duck_env * 0.88 + rms * 0.12
        bed_gain = 0.15 if duck_env < 0.025 else max(0.06, 0.14 - duck_env * 0.58)
        for k in range(i, end):
            v = voice_samples[k] if k < len(voice_samples) else 0
            f_in = min(1.0, k / float(fade_in_n)) if k < fade_in_n else 1.0
            f_out = min(1.0, (total_n - k) / float(fade_out_n)) if k > total_n - fade_out_n else 1.0
            mixed[k] = v + loop_bed[k % loop_n] * bed_gain * f_in * f_out * 32767.0

    word_bounds = [b for b in boundaries if b[0] == "WordBoundary"]

    timeline = []
    for idx, (beat, (s0, s1)) in enumerate(zip(beats, beat_windows)):
        end_s = total_sec if idx == len(beats) - 1 else s1
        sfx_kind = str(beat.get("sfx", "")).lower().strip() or {
            "chat_fail": "fail_thud",
            "red_pills": "fail_thud",
            "secret_punch": "whisper_whoosh",
            "cta_gift": "chime",
        }.get(beat.get("cardType", ""), "pill_pop")
        if idx > 0:
            sfx_arr = synth_sfx(sfx_kind)
            start_sample = max(0, int((s0 - 0.07) * SR))
            for j, sv in enumerate(sfx_arr):
                pos = start_sample + j
                if pos < total_n:
                    mixed[pos] += sv * 32767.0 * 0.25

        en_text = beat.get("captionEn") or (fallback_script if idx == 0 else "")
        seg_words = [(b[1], b[2], b[3]) for b in word_bounds if b[1] >= s0 - 0.06 and b[1] < s1 + 0.02] if word_bounds else []
        cap_timings = seg_words if len(seg_words) >= 2 else build_caption_timings(en_text, s0, max(0.4, s1 - s0))
        timeline.append({
            "beat": beat,
            "beat_index": idx,
            "start_s": s0,
            "end_s": end_s,
            "dur_s": max(0.4, end_s - s0),
            "chunks": chunk_timings_punchy(cap_timings, max_words=3),
        })

    raw_mix_wav = "mix_raw.wav"
    master_wav = "full_audio.wav"
    write_wav_samples(raw_mix_wav, mixed)

    af = (
        "highpass=f=85,"
        "equalizer=f=220:t=q:w=1.2:g=2.2,"
        "equalizer=f=3200:t=q:w=1.4:g=2.0,"
        "acompressor=threshold=-18dB:ratio=2.8:attack=10:release=140:makeup=2,"
        "loudnorm=I=-14:TP=-1.5:LRA=9"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", raw_mix_wav, "-af", af, "-ar", str(SR), "-ac", "1", master_wav],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    m_samples = read_wav_samples(master_wav)
    final_sec = len(m_samples) / float(SR)
    spf = max(1, int(SR / FPS))
    amps = []
    for i in range(0, total_n, spf):
        ch = voice_samples[i:i + spf] if i < len(voice_samples) else []
        rms = math.sqrt(sum(s * s for s in ch) / max(1, len(ch))) if ch else 0.0
        amps.append(min(1.0, rms / 3800.0))

    return master_wav, final_sec, amps, timeline, voice_used


# ---------------- AVATAR (EXPRESSION + POSE VARIATION) ----------------

def interp_pose(prev_name, cur_name, local_t, t_sec, amp):
    a = POSE_TARGETS[resolve_pose_name(prev_name)]
    b = POSE_TARGETS[resolve_pose_name(cur_name)]
    u = ease_out_cubic(local_t / 0.28)
    wave_off = round(math.sin(t_sec * 11.0) * 24.0 / 6.0) * 6.0 if cur_name == "wave" else 0.0
    lift = round(math.sin(t_sec * 5.5) * 6.0 / 3.0) * 3.0 if cur_name in ("arms_up", "celebrate") else 0.0
    nod = round(amp * 3.0) * 1.5
    return {
        "le": (round(lerp(a["le"][0], b["le"][0], u)), round(lerp(a["le"][1], b["le"][1], u))),
        "lw": (round(lerp(a["lw"][0], b["lw"][0], u)), round(lerp(a["lw"][1], b["lw"][1], u) - lift)),
        "re": (round(lerp(a["re"][0], b["re"][0], u)), round(lerp(a["re"][1], b["re"][1], u))),
        "rw": (round(lerp(a["rw"][0], b["rw"][0], u) + wave_off), round(lerp(a["rw"][1], b["rw"][1], u) - lift)),
        "lh": b["lh"] if u >= 0.45 else a["lh"],
        "rh": b["rh"] if u >= 0.45 else a["rh"],
        "r_front": b["r_front"] if u >= 0.45 else a["r_front"],
        "hx": round(lerp(a["hx"], b["hx"], u)),
        "hy": round(lerp(a["hy"], b["hy"], u) - nod),
        "look_x": round(lerp(a["look_x"], b["look_x"], u)),
        "look_y": round(lerp(a["look_y"], b["look_y"], u)),
        "sparkles": cur_name == "celebrate",
    }


def draw_sleeve(d, pts, width, main_col="#1E293B", cuff_col=ORANGE, ink=INK):
    ow = width + 8
    d.line(pts, fill=ink, width=ow, joint="curve")
    for px, py in pts:
        r = ow / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=ink)
    d.line(pts, fill=main_col, width=width, joint="curve")
    for px, py in pts:
        r = width / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=main_col)
    d.line([pts[0], pts[1]], fill="#334155", width=max(5, int(width * 0.24)))
    wx, wy = pts[-1]
    d.ellipse([wx - width * 0.46, wy - width * 0.46, wx + width * 0.46, wy + width * 0.46],
              fill="#0F172A", outline=cuff_col, width=4)


def draw_hand(d, pt, kind="open", skin="#CF8E5D", shade="#A8693E", ink=INK, flip=1):
    cx, cy = pt
    if kind == "open":
        for dx, dy, h in [(-15, -36, 33), (-5, -45, 42), (6, -43, 39), (16, -32, 29)]:
            d.rounded_rectangle([cx + dx - 6, cy + dy, cx + dx + 6, cy + dy + h], radius=6, fill=skin, outline=ink, width=3)
        d.ellipse([cx - 26 * flip - 9, cy - 10, cx - 26 * flip + 13, cy + 12], fill=skin, outline=ink, width=3)
    elif kind == "point_up":
        for dx in (-14, 0, 12):
            d.ellipse([cx + dx - 8, cy - 14, cx + dx + 8, cy + 6], fill=shade, outline=ink, width=3)
        d.rounded_rectangle([cx - 9, cy - 68, cx + 9, cy - 2], radius=9, fill=skin, outline=ink, width=3)
        d.ellipse([cx - 24 * flip - 8, cy - 12, cx - 24 * flip + 12, cy + 10], fill=skin, outline=ink, width=3)
    elif kind == "thumb_up":
        d.rounded_rectangle([cx - 22, cy - 10, cx + 22, cy + 20], radius=10, fill=skin, outline=ink, width=3)
        d.rounded_rectangle([cx - 9, cy - 52, cx + 9, cy - 2], radius=9, fill=skin, outline=ink, width=3)
    elif kind == "fist":
        d.ellipse([cx - 24, cy - 20, cx + 24, cy + 20], fill=skin, outline=ink, width=4)
        return
    d.ellipse([cx - 22, cy - 18, cx + 22, cy + 20], fill=skin, outline=ink, width=3)
    d.ellipse([cx - 17, cy - 14, cx + 17, cy + 15], fill=skin)


def draw_eye(d, cx, cy, expr, blink, look_x, look_y, is_right, skin, ink):
    if expr == "grin_squint":
        d.arc([cx - 22, cy - 10, cx + 22, cy + 18], 190, 350, fill=ink, width=6)
        return
    if blink:
        d.arc([cx - 22, cy - 10, cx + 22, cy + 12], 14, 166, fill=ink, width=5)
        return
    if expr == "wow_o":
        rx, ry = 24, 23
    elif expr == "curious_o":
        rx, ry = (23, 22) if is_right else (21, 15)
    elif expr == "sad_frown":
        rx, ry = 21, 17
    elif expr == "focused_smile":
        rx, ry = 22, 14
    else:
        rx, ry = 23, 19
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill="#F8FAFC", outline=ink, width=3)
    pr = 11 if expr == "wow_o" else 10
    gx = max(-(rx - pr - 2), min(rx - pr - 2, look_x))
    gy = max(-(ry - pr - 2), min(ry - pr - 2, look_y))
    px, py = cx + gx, cy + gy
    d.ellipse([px - pr - 2, py - pr - 2, px + pr + 2, py + pr + 2], fill="#3B2314")
    d.ellipse([px - pr + 1, py - pr + 1, px + pr - 1, py + pr - 1], fill=ink)
    d.ellipse([px - 5, py - 6, px + 1, py], fill="#FFFFFF")
    d.ellipse([px + 2, py + 2, px + 6, py + 6], fill="#FFFFFF")
    if expr == "focused_smile":
        d.rectangle([cx - rx - 2, cy - ry - 2, cx + rx + 2, cy - 5], fill=skin)
        d.line([(cx - rx + 1, cy - 5), (cx + rx - 1, cy - 5)], fill=ink, width=4)
    elif expr == "sad_frown":
        if is_right:
            d.polygon([(cx - rx - 2, cy - ry - 2), (cx + rx + 2, cy - ry - 2), (cx + rx + 2, cy - 4)], fill=skin)
            d.line([(cx - rx + 2, cy - ry), (cx + rx - 1, cy - 4)], fill=ink, width=4)
        else:
            d.polygon([(cx - rx - 2, cy - ry - 2), (cx + rx + 2, cy - ry - 2), (cx - rx - 2, cy - 4)], fill=skin)
            d.line([(cx + rx - 1, cy - 4), (cx - rx + 2, cy - ry)], fill=ink, width=4)


def render_avatar_patch(params, expr, mouth_bucket, blink, jacket_col="#1E293B", cuff_col=ORANGE):
    img = Image.new("RGBA", (AV_W, AV_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    oy, ox = params["hy"], params["hx"]
    skin, skin_shade, skin_hi = "#CF8E5D", "#AD6E42", "#E4A879"
    rim_col = cuff_col
    jacket_dark = "#0F172A"
    jacket_hi = "#334155"

    ls, rs = (280 + ox, 442 + oy), (520 + ox, 442 + oy)
    draw_sleeve(d, [ls, params["le"], params["lw"]], 44, jacket_col, cuff_col, INK)
    if params["lh"] != "relaxed":
        draw_hand(d, params["lw"], params["lh"], skin, skin_shade, INK, flip=1)
    if not params["r_front"]:
        draw_sleeve(d, [rs, params["re"], params["rw"]], 44, jacket_col, cuff_col, INK)
        if params["rh"] != "relaxed":
            draw_hand(d, params["rw"], params["rh"], skin, skin_shade, INK, flip=-1)
    if params.get("sparkles"):
        draw_vector_icon(d, "sparkle", 112, 186 + oy, 42, color=GOLD)
        draw_vector_icon(d, "sparkle", 688, 186 + oy, 42, color=cuff_col)

    tx0, ty0, tx1, ty1 = 238 + ox, 386 + oy, 562 + ox, 650 + oy
    d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=76, fill=jacket_col, outline=INK, width=5)
    d.arc([tx0 + 2, ty0 + 2, tx0 + 180, ty0 + 210], 178, 260, fill=rim_col, width=6)
    d.polygon([(338 + ox, ty0 + 6), (462 + ox, ty0 + 6), (434 + ox, ty1), (366 + ox, ty1)], fill="#F8FAFC")
    d.pieslice([346 + ox, ty0 - 24, 454 + ox, ty0 + 50], 0, 180, fill=skin_shade, outline=INK, width=3)
    d.polygon([(332 + ox, ty0 + 4), (366 + ox, ty0 + 24), (366 + ox, ty1), (322 + ox, ty1)], fill=jacket_dark, outline=INK)
    d.polygon([(468 + ox, ty0 + 4), (434 + ox, ty0 + 24), (434 + ox, ty1), (478 + ox, ty1)], fill=jacket_dark, outline=INK)
    d.line([(366 + ox, ty0 + 26), (366 + ox, ty1)], fill=cuff_col, width=5)
    d.line([(434 + ox, ty0 + 26), (434 + ox, ty1)], fill=cuff_col, width=5)
    d.arc([tx0 + 16, ty0 + 14, tx0 + 96, ty0 + 160], 130, 210, fill=jacket_hi, width=6)
    draw_vector_icon(d, "shield_logo", 494 + ox, 474 + oy, 56)

    if params["r_front"]:
        draw_sleeve(d, [rs, params["re"], params["rw"]], 42, jacket_col, cuff_col, INK)
        draw_hand(d, params["rw"], params["rh"], skin, skin_shade, INK, flip=-1)

    d.rectangle([364 + ox, 336 + oy, 436 + ox, 408 + oy], fill=skin_shade, outline=INK, width=4)
    d.ellipse([364 + ox, 336 + oy, 436 + ox, 378 + oy], fill="#965B33")
    d.ellipse([254 + ox, 224 + oy, 290 + ox, 276 + oy], fill=skin_shade, outline=INK, width=4)
    d.ellipse([510 + ox, 224 + oy, 546 + ox, 276 + oy], fill=skin_shade, outline=INK, width=4)

    face_pts = [
        (282 + ox, 180 + oy), (296 + ox, 128 + oy), (348 + ox, 106 + oy),
        (452 + ox, 106 + oy), (504 + ox, 128 + oy), (518 + ox, 180 + oy),
        (514 + ox, 268 + oy), (492 + ox, 326 + oy), (446 + ox, 362 + oy),
        (400 + ox, 372 + oy), (354 + ox, 362 + oy), (308 + ox, 326 + oy),
        (286 + ox, 268 + oy),
    ]
    d.polygon(face_pts, fill=skin, outline=INK)
    d.line(face_pts + [face_pts[0]], fill=INK, width=5, joint="curve")
    d.line([(286 + ox, 200 + oy), (292 + ox, 272 + oy), (314 + ox, 322 + oy)], fill=rim_col, width=6, joint="curve")
    d.ellipse([392 + ox, 130 + oy, 482 + ox, 182 + oy], fill=skin_hi)
    # Solid warm blush ovals (zero alpha-punching holes!)
    d.ellipse([300 + ox, 274 + oy, 344 + ox, 298 + oy], fill="#D9876A")
    d.ellipse([456 + ox, 274 + oy, 500 + ox, 298 + oy], fill="#D9876A")
    d.line([(402 + ox, 232 + oy), (398 + ox, 262 + oy)], fill="#C07E50", width=4)
    d.arc([387 + ox, 252 + oy, 415 + ox, 274 + oy], 15, 165, fill=skin_shade, width=4)

    hair_main = [
        (278 + ox, 210 + oy), (268 + ox, 152 + oy), (290 + ox, 102 + oy),
        (344 + ox, 74 + oy), (416 + ox, 66 + oy), (484 + ox, 84 + oy),
        (526 + ox, 126 + oy), (528 + ox, 186 + oy), (512 + ox, 218 + oy),
        (500 + ox, 164 + oy), (456 + ox, 146 + oy), (392 + ox, 140 + oy),
        (332 + ox, 148 + oy), (294 + ox, 168 + oy),
    ]
    d.polygon(hair_main, fill="#111827", outline=INK)
    d.ellipse([296 + ox, 82 + oy, 430 + ox, 148 + oy], fill="#111827")
    d.ellipse([378 + ox, 72 + oy, 514 + ox, 146 + oy], fill="#111827")
    d.arc([314 + ox, 88 + oy, 444 + ox, 134 + oy], 190, 320, fill="#334155", width=7)
    d.arc([284 + ox, 104 + oy, 356 + ox, 170 + oy], 165, 250, fill=rim_col, width=5)

    draw_eye(d, 344 + ox, 236 + oy, expr, blink, params["look_x"], params["look_y"], False, skin, INK)
    draw_eye(d, 456 + ox, 236 + oy, expr, blink, params["look_x"], params["look_y"], True, skin, INK)

    d.rounded_rectangle([294 + ox, 204 + oy, 392 + ox, 270 + oy], radius=15, outline="#0F172A", width=7)
    d.rounded_rectangle([408 + ox, 204 + oy, 506 + ox, 270 + oy], radius=15, outline="#0F172A", width=7)
    d.line([(392 + ox, 232 + oy), (408 + ox, 232 + oy)], fill="#0F172A", width=7)
    d.line([(302 + ox, 250 + oy), (312 + ox, 260 + oy)], fill=cuff_col, width=4)
    d.line([(488 + ox, 250 + oy), (498 + ox, 260 + oy)], fill=GOLD, width=4)

    if expr == "sad_frown":
        d.line([(312 + ox, 194 + oy), (374 + ox, 176 + oy)], fill="#0F172A", width=8)
        d.line([(426 + ox, 176 + oy), (488 + ox, 194 + oy)], fill="#0F172A", width=8)
    elif expr == "wow_o":
        d.arc([310 + ox, 160 + oy, 376 + ox, 192 + oy], 185, 355, fill="#0F172A", width=8)
        d.arc([424 + ox, 160 + oy, 490 + ox, 192 + oy], 185, 355, fill="#0F172A", width=8)
    elif expr == "curious_o":
        d.line([(312 + ox, 188 + oy), (374 + ox, 192 + oy)], fill="#0F172A", width=8)
        d.arc([424 + ox, 154 + oy, 490 + ox, 188 + oy], 185, 355, fill="#0F172A", width=8)
    elif expr == "focused_smile":
        d.line([(312 + ox, 186 + oy), (376 + ox, 196 + oy)], fill="#0F172A", width=8)
        d.line([(424 + ox, 196 + oy), (488 + ox, 186 + oy)], fill="#0F172A", width=8)
    else:
        d.arc([312 + ox, 172 + oy, 376 + ox, 198 + oy], 190, 350, fill="#0F172A", width=8)
        d.arc([424 + ox, 172 + oy, 488 + ox, 198 + oy], 190, 350, fill="#0F172A", width=8)

    mcx, mcy = 400 + ox, 308 + oy
    if expr == "sad_frown" and mouth_bucket <= 1:
        d.arc([mcx - 28, mcy - 4, mcx + 28, mcy + 24], 195, 345, fill=INK, width=7)
    elif expr == "focused_smile" and mouth_bucket == 0:
        d.arc([mcx - 26, mcy - 18, mcx + 30, mcy + 14], 8, 148, fill=INK, width=7)
    elif mouth_bucket == 3:
        d.pieslice([mcx - 38, mcy - 22, mcx + 38, mcy + 34], 0, 180, fill="#7F1D1D", outline=INK, width=4)
        d.pieslice([mcx - 22, mcy + 6, mcx + 22, mcy + 32], 0, 180, fill="#F43F5E")
        d.rectangle([mcx - 24, mcy - 18, mcx + 24, mcy - 8], fill="#FFFFFF")
    elif expr in ("wow_o", "curious_o") or mouth_bucket == 2:
        mr = 17 if expr == "wow_o" else 13
        d.ellipse([mcx - mr, mcy - mr * 0.85, mcx + mr, mcy + mr * 0.85], fill="#7F1D1D", outline=INK, width=4)
    elif mouth_bucket == 1:
        d.ellipse([mcx - 19, mcy - 10, mcx + 19, mcy + 11], fill="#7F1D1D", outline=INK, width=3)
    else:
        d.arc([mcx - 30, mcy - 22, mcx + 30, mcy + 18], 10, 170, fill=INK, width=7)

    if expr == "wow_o":
        d.text((228 + ox, 146 + oy), "!", fill=GOLD, font=load_font(FONT_BOLD, 66), anchor="mm")
    elif expr == "curious_o":
        d.text((228 + ox, 146 + oy), "?", fill=cuff_col, font=load_font(FONT_BOLD, 62), anchor="mm")
    elif expr == "sad_frown":
        d.polygon([(548 + ox, 162 + oy), (562 + ox, 196 + oy), (534 + ox, 196 + oy)], fill="#38BDF8")
        d.ellipse([534 + ox, 182 + oy, 562 + ox, 210 + oy], fill="#38BDF8", outline="#0284C7", width=3)
    return img


# ---------------- CACHED THEMED STUDIO BACKGROUNDS & DESKS (20x FASTER RENDER!) ----------------

_ROOM_CACHE = {}
_DESK_CACHE = {}


def get_static_room(theme):
    key = theme["name"]
    if key in _ROOM_CACHE:
        return _ROOM_CACHE[key]
    img = Image.new("RGBA", (W, H), theme["bg_top"] + (255,))
    d = ImageDraw.Draw(img, "RGBA")
    for y in range(0, H, 16):
        u = y / float(H)
        r = int(lerp(theme["bg_top"][0], theme["bg_bot"][0], u))
        g = int(lerp(theme["bg_top"][1], theme["bg_bot"][1], u))
        b = int(lerp(theme["bg_top"][2], theme["bg_bot"][2], u))
        d.rectangle([0, y, W, y + 16], fill=(r, g, b, 255))

    grid_col = (15, 23, 42, 14) if theme["light_mode"] else (148, 163, 184, 16)
    for x in range(0, W, 90):
        d.line([(x, 0), (x, 1280)], fill=grid_col, width=2)
    for y in range(0, 1280, 90):
        d.line([(0, y), (W, y)], fill=grid_col, width=2)

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-120, 620, 600, 1340], fill=theme["glow_l"])
    gd.ellipse([580, 660, 1240, 1320], fill=theme["glow_r"])
    gd.ellipse([260, -100, 820, 480], fill=theme["glow_l"])
    glow = glow.filter(ImageFilter.GaussianBlur(radius=95))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img, "RGBA")

    if not theme["light_mode"]:
        d.rounded_rectangle([38, 968, 396, 996], radius=8, fill="#1E293B", outline="#334155", width=3)
        for col, x1, y1, x2 in [
            (theme["accent"], 62, 862, 92), ("#334155", 98, 874, 128),
            (GOLD, 134, 850, 164), (EMERALD, 170, 866, 200),
        ]:
            d.rounded_rectangle([x1, y1, x2, 968], radius=4, fill=col, outline=INK, width=2)
        d.rounded_rectangle([726, 744, 1038, 984], radius=14, fill="#0B1222", outline="#334155", width=8)
        d.ellipse([918, 774, 974, 830], fill=GOLD)
        d.ellipse([936, 766, 992, 822], fill="#0B1222")
        for bx1, by1, bx2 in [(740, 888, 792), (796, 856, 846), (850, 902, 906), (912, 870, 974), (978, 898, 1028)]:
            d.rectangle([bx1, by1, bx2, 976], fill="#1E293B")
    out = img.convert("RGB")
    _ROOM_CACHE[key] = out
    return out


def get_static_desk(theme):
    key = theme["name"]
    if key in _DESK_CACHE:
        return _DESK_CACHE[key]
    img = Image.new("RGBA", (W, H - 1120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    oy = 1120
    desk_fill = "#1E293B" if theme["light_mode"] else "#111827"
    d.rectangle([0, 1262 - oy, W, DESK_Y - oy + 6], fill="#0F172A")
    d.rectangle([0, DESK_Y - oy, W, H - oy], fill=desk_fill)
    d.rectangle([0, DESK_Y - oy, W, DESK_Y - oy + 8], fill=theme["accent"])
    d.rectangle([0, DESK_Y - oy + 8, W, DESK_Y - oy + 20], fill="#334155")

    d.line([(20, 1340 - oy), (190, 1188 - oy), (336, 1148 - oy)], fill="#0B0F19", width=16, joint="curve")
    d.line([(20, 1340 - oy), (190, 1188 - oy), (336, 1148 - oy)], fill="#334155", width=8, joint="curve")
    d.rounded_rectangle([320, 1124 - oy, 392, 1180 - oy], radius=24, fill="#0F172A", outline="#475569", width=4)
    d.ellipse([326, 1148 - oy, 338, 1160 - oy], fill=theme["accent"])

    d.rounded_rectangle([730, 1142 - oy, 1044, 1302 - oy], radius=14, fill="#334155", outline="#64748B", width=4)
    d.rounded_rectangle([746, 1158 - oy, 1028, 1286 - oy], radius=8, fill=INK)
    d.text((792, 1172 - oy), "SKILLVAULT", fill="#64748B", font=load_font(FONT_BOLD, 18))
    _DESK_CACHE[key] = img
    return img


def build_hud_patch(day_num, series_label, progress_pct, theme, stepper_idx=None, stepper_total=5):
    patch = Image.new("RGBA", (W - 76, 86), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    pw = patch.width
    d.rounded_rectangle([0, 0, pw, 78], radius=39, fill=theme["hud_bg"], outline=theme["hud_border"], width=3)
    f_top = load_font(FONT_BOLD, 26)
    d.text((32, 24), f"DAY {day_num}/100", fill=GOLD, font=f_top)

    if stepper_idx is not None and stepper_total >= 2:
        sx0 = 264
        step_gap = min(66, int(290 / max(1, stepper_total - 1)))
        for i in range(stepper_total):
            cx = sx0 + i * step_gap
            cy = 39
            if i < stepper_total - 1:
                lc = theme["accent"] if i < stepper_idx else "#334155"
                d.line([(cx + 18, cy), (cx + step_gap - 18, cy)], fill=lc, width=5)
            is_done = i < stepper_idx
            is_cur = i == stepper_idx
            fill_c = theme["accent"] if is_cur else (EMERALD if is_done else "#1E293B")
            out_c = GOLD if is_cur else ("#10B981" if is_done else "#475569")
            d.ellipse([cx - 20, cy - 20, cx + 20, cy + 20], fill=fill_c, outline=out_c, width=3)
            d.text((cx, cy), str(i + 1), fill=INK if (is_cur or is_done) else "#94A3B8", font=load_font(FONT_BOLD, 20), anchor="mm")
    else:
        bar_x0, bar_x1 = 248, 616
        d.rounded_rectangle([bar_x0, 31, bar_x1, 49], radius=9, fill="#1E293B")
        fill_w = max(bar_x0 + 18, bar_x0 + int((bar_x1 - bar_x0) * max(0.03, min(1.0, progress_pct))))
        bar_col = theme["accent"] if progress_pct < 0.85 else GOLD
        d.rounded_rectangle([bar_x0, 31, fill_w, 49], radius=9, fill=bar_col)

    goal_txt = clean_goal_label(series_label)
    f_g = fit_font(d, goal_txt, 330, (24, 21, 19))
    gw = d.textlength(goal_txt, font=f_g)
    d.text((pw - 30 - gw, 26), goal_txt, fill="#F8FAFC", font=f_g)
    return patch


RNG = random.Random(29)
BOKEH = [(RNG.randint(100, 980), RNG.randint(180, 1080), RNG.uniform(0.0, 6.28), RNG.uniform(12.0, 24.0), RNG.randint(4, 9)) for _ in range(10)]


def draw_live_ambient(scene_rgb, t_sec, theme):
    d = ImageDraw.Draw(scene_rgb, "RGBA")
    c1 = parse_hex(theme["accent"], 38)
    c2 = parse_hex(EMERALD_SOFT, 30)
    for idx, (mx, my, ph, spd, rad) in enumerate(BOKEH):
        y = my - ((t_sec * spd + ph * 22) % 260)
        x = mx + math.sin(t_sec * 0.85 + ph) * 16
        if 150 < y < 1100:
            d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=c1 if idx % 2 == 0 else c2)


def draw_live_desk_overlays(scene_rgb, t_sec, laptop_top, laptop_bottom, status_ok, theme):
    d = ImageDraw.Draw(scene_rgb, "RGBA")
    led_col = EMERALD_SOFT if status_ok else "#F87171"
    r = 8 if (int(t_sec * 2) % 2) == 0 else 6
    d.ellipse([772 - r, 1184 - r, 772 + r, 1184 + r], fill=led_col)
    d.text((766, 1206), strip_noise(laptop_top)[:14] or "SKILLVAULT", fill="#F8FAFC", font=load_font(FONT_BOLD, 24))
    d.text((766, 1238), strip_noise(laptop_bottom)[:14] or "LIVE SYSTEM", fill=led_col, font=load_font(FONT_BOLD, 24))


# ---------------- TEMPLATE A (PARABLE STORY + VISUAL METER/TIMELINE CARDS) ----------------

def build_card_patch(beat, phase, day_num, keyword, is_hook_frame, text_hook, theme):
    ctype = str(beat.get("cardType", "vs_split")).lower().strip()
    cw, ch = 1000, 590
    patch = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch, "RGBA")
    x0, y0, x1, y1 = 14, 10, 986, 558
    mid_x = cw // 2

    border_col = theme["bad"] if ctype in ("red_pills", "chat_fail") else (GOLD if ctype in ("secret_punch", "cta_gift") else theme["accent"])
    d.rounded_rectangle([x0, y0 + 14, x1, y1 + 14], radius=34, fill=(2, 6, 23, 140))
    d.rounded_rectangle([x0, y0, x1, y1], radius=34, fill=theme["card_bg"], outline=border_col, width=4)

    badge_txt = (strip_noise(beat.get("cardBadge", "SKILLVAULT")) or "SKILLVAULT").upper()
    f_badge = load_font(FONT_BOLD, 23)
    bw = d.textlength(badge_txt, font=f_badge)
    badge_bg = "#DC2626" if ctype in ("red_pills", "chat_fail") else (GOLD if ctype in ("secret_punch", "cta_gift") else theme["accent"])
    d.rounded_rectangle([x0 + 34, y0 + 28, x0 + 34 + bw + 40, y0 + 76], radius=24, fill=badge_bg)
    d.text((x0 + 54, y0 + 40), badge_txt, fill="#FFFFFF" if ctype in ("red_pills", "chat_fail") else INK, font=f_badge)

    clean_hook = strip_noise(text_hook)
    y_shift = 0
    if is_hook_frame and clean_hook:
        f_hk, hk_lines = fit_wrapped_font(d, clean_hook, x1 - x0 - 110, (32, 28, 25), max_lines=1)
        hk_disp = safe_first(hk_lines, clean_hook)
        d.rounded_rectangle([x0 + 36, y0 + 94, x1 - 36, y0 + 158], radius=20, fill=parse_hex(GOLD, 32), outline=GOLD, width=2)
        d.text((mid_x, y0 + 126), hk_disp, fill=GOLD if not theme["light_mode"] else INK, font=f_hk, anchor="mm")
        y_shift = 50

    stat_raw = strip_noise(beat.get("bigStat", ""))
    left_txt = strip_noise(beat.get("leftPill", ""))
    right_txt = strip_noise(beat.get("rightPill", ""))
    fg_main = theme["card_text"]
    fg_muted = theme["card_muted"]

    if ctype == "counter":
        disp_stat = stat_raw or "KEY INSIGHT"
        # Animate ONLY standalone integers >= 3 (never corrupt "2.5X", "0 -> 4", or decimals!)
        m = re.search(r"(?<![.\d])(\d[\d,]*)(?![.\d])", disp_stat)
        if m and phase["counter_p"] < 1.0:
            raw_num = int(m.group(1).replace(",", ""))
            if raw_num >= 3 and "->" not in disp_stat and "→" not in disp_stat:
                cur_val = max(1, int(raw_num * ease_out_cubic(phase["counter_p"])))
                disp_stat = disp_stat[:m.start()] + f"{cur_val:,}" + disp_stat[m.end():]
        f_stat, st_lines = fit_wrapped_font(d, disp_stat, x1 - x0 - 170, (82 if not y_shift else 68, 62, 50, 40), max_lines=1)
        d.text((mid_x, y0 + 190 + y_shift), safe_first(st_lines, disp_stat), fill=GOLD if not theme["light_mode"] else theme["accent"], font=f_stat, anchor="mm")
        draw_vector_icon(d, "sparkle", x0 + 82, y0 + 190 + y_shift, 38, color=theme["accent"], scale=phase["pulse"])
        draw_vector_icon(d, "sparkle", x1 - 82, y0 + 190 + y_shift, 38, color=theme["accent"], scale=phase["pulse"])
        f_sub = load_font(FONT_BOLD, 34)
        for idx, line in enumerate(wrap_px(d, left_txt or "Real system breakdown inside", f_sub, x1 - x0 - 110, max_lines=2)):
            d.text((mid_x, y0 + 306 + y_shift * 0.62 + idx * 46), line, fill=fg_main, font=f_sub, anchor="mm")
        if right_txt:
            f_pill, p_lines = fit_wrapped_font(d, right_txt, x1 - x0 - 150, (28, 24, 21), max_lines=1)
            pill_s = safe_first(p_lines, right_txt)
            pw = min(x1 - x0 - 100, d.textlength(pill_s, font=f_pill) + 64)
            d.rounded_rectangle([mid_x - pw / 2, y0 + 432, mid_x + pw / 2, y0 + 494], radius=31, fill=theme["good"])
            d.text((mid_x, y0 + 463), pill_s, fill=INK, font=f_pill, anchor="mm")

    elif ctype == "diagram_meter":
        # Physical animated comparison bars (e.g. pots vs pipe / 200 applies vs 10 DMs!)
        f_t, t_lines = fit_wrapped_font(d, stat_raw or "EFFORT VS OUTCOME", x1 - x0 - 110, (46, 38, 32), max_lines=1)
        d.text((mid_x, y0 + 132), safe_first(t_lines, "EFFORT VS OUTCOME"), fill=fg_main, font=f_t, anchor="mm")
        bar_max_w = x1 - x0 - 130
        prog = ease_out_cubic(phase["counter_p"])
        # Row 1: Weak path (low result bar)
        d.text((x0 + 62, y0 + 210), safe_first(wrap_px(d, left_txt or "Old brute-force way", load_font(FONT_BOLD, 30), bar_max_w, max_lines=1)), fill="#FCA5A5", font=load_font(FONT_BOLD, 30))
        d.rounded_rectangle([x0 + 62, y0 + 256, x0 + 62 + bar_max_w, y0 + 306], radius=25, fill="#1F2937")
        w_bad = max(60, int(bar_max_w * 0.24 * prog))
        d.rounded_rectangle([x0 + 62, y0 + 256, x0 + 62 + w_bad, y0 + 306], radius=25, fill="#DC2626")
        # Row 2: System path (full result bar)
        d.text((x0 + 62, y0 + 344), safe_first(wrap_px(d, right_txt or "Systemized playbook", load_font(FONT_BOLD, 30), bar_max_w, max_lines=1)), fill="#D1FAE5", font=load_font(FONT_BOLD, 30))
        d.rounded_rectangle([x0 + 62, y0 + 390, x0 + 62 + bar_max_w, y0 + 440], radius=25, fill="#1F2937")
        w_good = max(70, int(bar_max_w * 0.88 * prog))
        d.rounded_rectangle([x0 + 62, y0 + 390, x0 + 62 + w_good, y0 + 440], radius=25, fill=EMERALD)
        draw_vector_icon(d, "check", x0 + 62 + w_good - 24, y0 + 415, 32, color=INK)
        d.text((mid_x, y1 - 36), "Same effort. Completely different leverage.", fill=GOLD, font=load_font(FONT_BOLD, 24), anchor="mm")

    elif ctype == "timeline_cut":
        # Horizontal milestone timeline (e.g. Week 1 -> Week 4 -> The Hidden Offer Wall)
        f_t, t_lines = fit_wrapped_font(d, stat_raw or "WHERE MOST DEVS STOP", x1 - x0 - 110, (44, 36, 32), max_lines=1)
        d.text((mid_x, y0 + 138), safe_first(t_lines, "WHERE MOST DEVS STOP"), fill=fg_main, font=f_t, anchor="mm")
        ty = y0 + 290
        d.line([(x0 + 96, ty), (x1 - 96, ty)], fill="#334155", width=10)
        prog_x = int(lerp(x0 + 96, x1 - 96, ease_out_cubic(phase["counter_p"])))
        d.line([(x0 + 96, ty), (prog_x, ty)], fill=theme["accent"], width=10)
        nodes = [
            (x0 + 140, "#475569", "START", left_txt[:22] or "Random prep"),
            (mid_x, "#DC2626", "WALL", "Most quit here"),
            (x1 - 140, EMERALD, "RESULT", right_txt[:22] or "Offer unlocked"),
        ]
        for nx, ncol, tag, lbl in nodes:
            d.ellipse([nx - 28, ty - 28, nx + 28, ty + 28], fill=ncol, outline="#F8FAFC", width=4)
            d.text((nx, ty - 56), tag, fill=GOLD if ncol == EMERALD else fg_muted, font=load_font(FONT_BOLD, 21), anchor="mm")
            f_n = load_font(FONT_BOLD, 24)
            for li, ln in enumerate(wrap_px(d, lbl, f_n, 230, max_lines=2)):
                d.text((nx, ty + 58 + li * 30), ln, fill=fg_main, font=f_n, anchor="mm")

    elif ctype == "chat_fail":
        f_bub = load_font(FONT_BOLD, 30)
        u_lines = wrap_px(d, left_txt or "What most devs try first", f_bub, 610, max_lines=2)
        uh = 56 + max(1, len(u_lines)) * 40
        d.rounded_rectangle([x0 + 40, y0 + 122, x0 + 704, y0 + 122 + uh], radius=24, fill="#1E293B", outline="#475569", width=3)
        d.text((x0 + 66, y0 + 136), "COMMON MOVE:", fill="#94A3B8", font=load_font(FONT_BOLD, 19))
        for li, ltxt in enumerate(u_lines):
            d.text((x0 + 66, y0 + 164 + li * 40), ltxt, fill="#F8FAFC", font=f_bub)
        if phase["show_second"]:
            r_lines = wrap_px(d, right_txt or "No interview calls back", f_bub, 630, max_lines=3)
            rh = 58 + max(1, len(r_lines)) * 40
            ry = min(y1 - rh - 24, y0 + 150 + uh)
            d.rounded_rectangle([x1 - 712, ry, x1 - 40, ry + rh], radius=24, fill="#450A0A", outline="#EF4444", width=3)
            d.text((x1 - 682, ry + 14), "REAL RESULT:", fill="#FCA5A5", font=load_font(FONT_BOLD, 19))
            for li, ltxt in enumerate(r_lines):
                d.text((x1 - 682, ry + 42 + li * 40), ltxt, fill="#FEE2E2", font=f_bub)

    elif ctype == "red_pills":
        if stat_raw:
            f_st, st_lines = fit_wrapped_font(d, stat_raw, x1 - x0 - 120, (52, 44, 36), max_lines=1)
            d.text((mid_x, y0 + 144), safe_first(st_lines, stat_raw), fill=fg_main, font=f_st, anchor="mm")
        f_p1 = load_font(FONT_BOLD, 30)
        p1_lines = wrap_px(d, left_txt or "Skipping core fundamentals", f_p1, x1 - x0 - 250, max_lines=2)
        d.rounded_rectangle([x0 + 50, y0 + 216, x1 - 50, y0 + 332], radius=26, fill="#7F1D1D", outline="#EF4444", width=3)
        draw_vector_icon(d, "cross", x0 + 110, y0 + 274, 46, color="#FFFFFF", bg="#DC2626")
        y_start = y0 + 274 - (len(p1_lines) - 1) * 19
        for li, ln in enumerate(p1_lines):
            d.text((x0 + 160, y_start + li * 38), ln, fill="#FFFFFF", font=f_p1, anchor="lm")
        if phase["show_second"]:
            p2_lines = wrap_px(d, right_txt or "Silent rejection in Round 1", f_p1, x1 - x0 - 250, max_lines=2)
            d.rounded_rectangle([x0 + 50, y0 + 362, x1 - 50, y0 + 478], radius=26, fill="#450A0A", outline="#F59E0B", width=3)
            draw_vector_icon(d, "warning", x0 + 110, y0 + 420, 46, color=GOLD)
            y_start2 = y0 + 420 - (len(p2_lines) - 1) * 19
            for li, ln in enumerate(p2_lines):
                d.text((x0 + 160, y_start2 + li * 38), ln, fill="#FEF08A", font=f_p1, anchor="lm")

    elif ctype == "secret_punch":
        if left_txt:
            f_lt, lt_lines = fit_wrapped_font(d, left_txt, x1 - x0 - 110, (32, 28, 25), max_lines=1)
            d.text((mid_x, y0 + 164), safe_first(lt_lines, left_txt), fill=fg_muted, font=f_lt, anchor="mm")
        main_punch = stat_raw or left_txt or "THE HIDDEN RULE"
        f_mp, mp_lines = fit_wrapped_font(d, main_punch, x1 - x0 - 110, (68, 56, 46, 38, 32), max_lines=2)
        for li, ln in enumerate(mp_lines):
            d.text((mid_x, y0 + 266 + li * 54), ln, fill=GOLD if not theme["light_mode"] else theme["accent"], font=f_mp, anchor="mm")
        d.rounded_rectangle([mid_x - 180, y0 + 382, mid_x + 180, y0 + 392], radius=5, fill=theme["good"])
        r_show = right_txt or "Build the repeatable system once"
        f_rt = load_font(FONT_BOLD, 32)
        for li, ln in enumerate(wrap_px(d, r_show, f_rt, x1 - x0 - 110, max_lines=2)):
            d.text((mid_x, y0 + 440 + li * 40), ln, fill=fg_main, font=f_rt, anchor="mm")

    elif ctype == "doc_teardown":
        if stat_raw:
            f_st, st_lines = fit_wrapped_font(d, stat_raw, x1 - x0 - 110, (40, 34, 30), max_lines=1)
            d.text((mid_x, y0 + 120), safe_first(st_lines, stat_raw), fill=fg_main, font=f_st, anchor="mm")
        lx0, ly0, lx1, ly1 = x0 + 36, y0 + 162, mid_x - 16, y1 - 60
        d.rounded_rectangle([lx0, ly0, lx1, ly1], radius=20, fill="#1F2937", outline="#EF4444", width=3)
        d.rounded_rectangle([lx0, ly0, lx1, ly0 + 50], radius=16, fill="#7F1D1D")
        d.text(((lx0 + lx1) // 2, ly0 + 25), "BEFORE  (WEAK)", fill="#FEE2E2", font=load_font(FONT_BOLD, 22), anchor="mm")
        bad_lines = [s.strip() for s in re.split(r"[|;]", left_txt) if s.strip()] or [left_txt or "Generic template"]
        f_doc = load_font(FONT_BOLD, 24)
        for idx, bl in enumerate(bad_lines[:3]):
            ry = ly0 + 86 + idx * 78
            draw_vector_icon(d, "cross", lx0 + 32, ry + 14, 26, color="#FFFFFF", bg="#DC2626")
            for li, ln in enumerate(wrap_px(d, bl, f_doc, (lx1 - lx0) - 82, max_lines=2)):
                d.text((lx0 + 58, ry - 4 + li * 30), ln, fill="#FCA5A5", font=f_doc)
        rx0, ry0, rx1, ry1 = mid_x + 16, y0 + 162, x1 - 36, y1 - 60
        d.rounded_rectangle([rx0, ry0, rx1, ry1], radius=20, fill="#06281F", outline=EMERALD, width=3)
        d.rounded_rectangle([rx0, ry0, rx1, ry0 + 50], radius=16, fill="#065F46")
        d.text(((rx0 + rx1) // 2, ry0 + 25), "AFTER  (FIXED)", fill="#D1FAE5", font=load_font(FONT_BOLD, 22), anchor="mm")
        good_lines = [s.strip() for s in re.split(r"[|;]", right_txt) if s.strip()] or [right_txt or "Clear outcome proof"]
        for idx, gl in enumerate(good_lines[:3]):
            ry = ry0 + 86 + idx * 78
            draw_vector_icon(d, "check", rx0 + 32, ry + 14, 26, color=INK, bg=EMERALD_SOFT)
            for li, ln in enumerate(wrap_px(d, gl, f_doc, (rx1 - rx0) - 82, max_lines=2)):
                d.text((rx0 + 58, ry - 4 + li * 30), ln, fill="#ECFDF5", font=f_doc)
        d.text((mid_x, y1 - 28), "Screenshot or Send to a friend prepping now", fill=fg_muted, font=load_font(FONT_BOLD, 22), anchor="mm")

    elif ctype == "checklist":
        items = beat.get("listItems") or [left_txt or "Lock the core rule", right_txt or "Apply consistently"]
        n = len(items)
        row_h = 62 if n >= 5 else 74
        gap = 11 if n >= 5 else 15
        f_row = load_font(FONT_BOLD, 27 if n >= 5 else 30)
        for idx in range(min(n, max(1, phase["list_n"]))):
            ry = y0 + 102 + idx * (row_h + gap)
            d.rounded_rectangle([x0 + 40, ry, x1 - 40, ry + row_h], radius=18, fill="#1E293B" if not theme["light_mode"] else "#F1F5F9", outline=theme["accent"], width=2)
            ncx, ncy = x0 + 80, ry + row_h // 2
            nr = (row_h - 16) // 2
            d.ellipse([ncx - nr, ncy - nr, ncx + nr, ncy + nr], fill=theme["accent"])
            d.text((ncx, ncy), str(idx + 1), fill=INK, font=load_font(FONT_BOLD, 24), anchor="mm")
            disp = safe_first(wrap_px(d, items[idx], f_row, x1 - x0 - 180, max_lines=1), items[idx])
            d.text((x0 + 122, ncy), disp, fill=fg_main, font=f_row, anchor="lm")
        d.text((mid_x, y1 - 30), "Save this checklist before you close IG", fill=theme["good"], font=load_font(FONT_BOLD, 23), anchor="mm")

    elif ctype == "cta_gift":
        draw_vector_icon(d, "gift", x1 - 88, y0 + 68, 62, color=theme["accent"])
        kw_label = f'COMMENT "{keyword}"'
        f_kw = fit_font(d, kw_label, x1 - x0 - 150, (62, 54, 48, 42, 36))
        kw_w = d.textlength(kw_label, font=f_kw)
        box_w = min(x1 - x0 - 80, kw_w + 116)
        glow_w = int(5 + (phase["pulse"] - 0.9) * 16)
        d.rounded_rectangle([mid_x - box_w / 2, y0 + 126, mid_x + box_w / 2, y0 + 258], radius=38, fill="#020617", outline=GOLD, width=max(5, glow_w))
        d.text((mid_x, y0 + 192), kw_label, fill=GOLD, font=f_kw, anchor="mm")
        sub_line = f'Drop "{keyword}" below for the full playbook'
        f_sl = fit_font(d, sub_line, x1 - x0 - 90, (32, 28, 24))
        d.text((mid_x, y0 + 306), sub_line, fill=fg_main, font=f_sl, anchor="mm")
        if phase["show_second"]:
            d.rounded_rectangle([x0 + 96, y0 + 350, x1 - 96, y0 + 424], radius=37, fill=theme["good"])
            draw_vector_icon(d, "check", x0 + 146, y0 + 387, 42, color="#FFFFFF", bg="#065F46")
            d.text((mid_x + 22, y0 + 387), "Instant DM link sent automatically", fill=INK, font=load_font(FONT_BOLD, 30), anchor="mm")
        d.text((mid_x, y0 + 482), f"Day {day_num}/100  •  Follow for Day {day_num + 1}", fill=fg_muted, font=load_font(FONT_BOLD, 26), anchor="mm")

    else:  # vs_split
        if stat_raw:
            f_st, st_lines = fit_wrapped_font(d, stat_raw, x1 - x0 - 110, (48, 40, 34), max_lines=1)
            d.text((mid_x, y0 + 136), safe_first(st_lines, stat_raw), fill=fg_main, font=f_st, anchor="mm")
        d.rounded_rectangle([x0 + 36, y0 + 192, mid_x - 14, y1 - 54], radius=24, fill="#450A0A", outline="#EF4444", width=3)
        d.rounded_rectangle([mid_x + 14, y0 + 192, x1 - 36, y1 - 54], radius=24, fill="#06281F", outline=EMERALD, width=3)
        draw_vector_icon(d, "cross", x0 + 88, y0 + 242, 42, color="#FFFFFF", bg="#DC2626")
        draw_vector_icon(d, "check", mid_x + 66, y0 + 242, 42, color=INK, bg=EMERALD_SOFT)
        f_p = load_font(FONT_BOLD, 30)
        for li, ln in enumerate(wrap_px(d, left_txt or "Old slow way", f_p, 385, max_lines=3)):
            d.text((x0 + 62, y0 + 294 + li * 44), ln, fill="#FEE2E2", font=f_p)
        for li, ln in enumerate(wrap_px(d, right_txt or "Systemized fast way", f_p, 385, max_lines=3)):
            d.text((mid_x + 40, y0 + 294 + li * 44), ln, fill="#D1FAE5", font=f_p)
    return patch


# ---------------- TEMPLATE C: PROGRESSIVE RED VS. GREEN DIFF (HIGH SHARES!) ----------------

def render_diff_scene(diff_card, seg, local_t, t_sec, day_num, series_label, keyword, progress_pct, theme, av_patch, total_beats):
    scene = get_static_room(theme).copy()
    d = ImageDraw.Draw(scene, "RGBA")
    top_badge = strip_noise((diff_card or {}).get("top_badge", "")) or strip_noise(seg["beat"].get("bigStat", "")) or "BEFORE VS AFTER"
    before_lbl = (strip_noise((diff_card or {}).get("before_label", "")) or "REJECTED / WEAK").upper()[:24]
    before_txt = strip_noise((diff_card or {}).get("before_text", "")) or strip_noise(seg["beat"].get("leftPill", "")) or "Generic approach with zero metrics"
    after_lbl = (strip_noise((diff_card or {}).get("after_label", "")) or "SHORTLISTED / HIRED").upper()[:24]
    after_txt = strip_noise((diff_card or {}).get("after_text", "")) or strip_noise(seg["beat"].get("rightPill", "")) or "Quantified outcome with exact role keywords"
    why_txt = strip_noise((diff_card or {}).get("why_it_wins", "")) or "Clear proof beats paragraphs every time."

    beat_i = int(seg.get("beat_index", 0))
    is_cta = str(seg["beat"].get("cardType", "")).lower() == "cta_gift"

    # Top proof badge (@segmentzerostories yellow pill!)
    f_tb = fit_font(d, top_badge.upper(), W - 180, (46, 38, 32, 28))
    bw = min(W - 104, d.textlength(top_badge.upper(), font=f_tb) + 84)
    d.rounded_rectangle([W // 2 - bw / 2, 166, W // 2 + bw / 2, 246], radius=40, fill=GOLD, outline=INK, width=4)
    d.text((W // 2, 206), top_badge.upper(), fill=INK, font=f_tb, anchor="mm")

    if not is_cta:
        # Progressive choreography: Beat 0 locks green card for curiosity -> Beat 1+ slams GREEN open & spotlights WHY
        reveal_green = (beat_i >= 1) or (local_t >= 1.1 and total_beats <= 2)

        # RED BEFORE CARD (dynamic badge width prevents overflow!)
        ry0 = 282
        red_border = "#EF4444" if not reveal_green else "#991B1B"
        red_fill = "#3B0A10" if not reveal_green else "#240B10"
        d.rounded_rectangle([54, ry0, W - 54, ry0 + 356], radius=34, fill=red_fill, outline=red_border, width=5)
        f_lbl = load_font(FONT_BOLD, 24)
        blw = d.textlength(before_lbl, font=f_lbl)
        d.rounded_rectangle([88, ry0 + 30, min(W - 110, 174 + blw + 26), ry0 + 88], radius=24, fill="#DC2626")
        draw_vector_icon(d, "cross", 122, ry0 + 59, 34, color="#FFFFFF")
        d.text((152, ry0 + 59), before_lbl, fill="#FFFFFF", font=f_lbl, anchor="lm")
        f_b, b_lines = fit_wrapped_font(d, before_txt, W - 190, (44, 38, 32), max_lines=3)
        for li, ln in enumerate(b_lines):
            ly = ry0 + 130 + li * 60
            d.text((92, ly), ln, fill="#FCA5A5" if reveal_green else "#FEE2E2", font=f_b)
            if reveal_green and li < len(b_lines):
                # Animated red strike-through line across the rejected example
                lw_line = min(W - 190, d.textlength(ln, font=f_b))
                strike_p = ease_out_cubic(local_t / 0.35) if beat_i == 1 else 1.0
                d.line([(92, ly + 26), (92 + lw_line * strike_p, ly + 26)], fill="#EF4444", width=5)

        gy0 = 674
        if not reveal_green:
            # Locked curiosity teaser box during Beat 0 hook
            d.rounded_rectangle([54, gy0, W - 54, gy0 + 392], radius=34, fill="#0B1918", outline=theme["accent"], width=4)
            draw_vector_icon(d, "lock", W // 2, gy0 + 138, 92, color=GOLD)
            d.text((W // 2, gy0 + 236), "WINNING REWRITE UNLOCKS NEXT", fill=EMERALD_SOFT, font=load_font(FONT_BOLD, 34), anchor="mm")
            d.text((W // 2, gy0 + 292), "Watch the exact 1-line fix below", fill="#94A3B8", font=load_font(FONT_BOLD, 26), anchor="mm")
        else:
            slide_g = int((1.0 - ease_out_cubic(local_t / 0.28)) * 38) if beat_i == 1 else 0
            d.rounded_rectangle([54, gy0 + slide_g, W - 54, gy0 + 402 + slide_g], radius=34, fill="#052E22", outline=EMERALD, width=6)
            alw = d.textlength(after_lbl, font=f_lbl)
            d.rounded_rectangle([88, gy0 + 30 + slide_g, min(W - 110, 174 + alw + 26), gy0 + 88 + slide_g], radius=24, fill=EMERALD)
            draw_vector_icon(d, "check", 122, gy0 + 59 + slide_g, 34, color=INK)
            d.text((152, gy0 + 59 + slide_g), after_lbl, fill=INK, font=f_lbl, anchor="lm")
            f_a, a_lines = fit_wrapped_font(d, after_txt, W - 190, (46, 39, 33), max_lines=3)
            for li, ln in enumerate(a_lines):
                d.text((92, gy0 + 130 + slide_g + li * 60), ln, fill="#ECFDF5", font=f_a)
            # Bottom takeaway highlight strip
            d.rounded_rectangle([82, gy0 + 324 + slide_g, W - 82, gy0 + 382 + slide_g], radius=20, fill="#064E3B")
            f_w = fit_font(d, f"WHY IT WINS: {why_txt}", W - 200, (24, 21, 19))
            d.text((W // 2, gy0 + 353 + slide_g), safe_first(wrap_px(d, f"WHY IT WINS: {why_txt}", f_w, W - 200, max_lines=1)), fill=GOLD, font=f_w, anchor="mm")

        # Sleek circular studio avatar medallion + share callout bar (zero flat torso cutoff!)
        cx_m, cy_m, r_m = 198, 1212, 86
        d.ellipse([cx_m - r_m - 6, cy_m - r_m - 6, cx_m + r_m + 6, cy_m + r_m + 6], fill=theme["accent"])
        d.ellipse([cx_m - r_m, cy_m - r_m, cx_m + r_m, cy_m + r_m], fill="#0B1222")
        # Crop tightly around the head & shoulders (upper avatar region) and mask to circle
        av_crop = av_patch.crop((145, 55, 655, 565)).resize((r_m * 2, r_m * 2), Image.Resampling.LANCZOS)
        mask = Image.new("L", (r_m * 2, r_m * 2), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, r_m * 2, r_m * 2], fill=255)
        scene.paste(av_crop, (cx_m - r_m, cy_m - r_m), mask)
        d = ImageDraw.Draw(scene, "RGBA")
        d.ellipse([cx_m - r_m - 3, cy_m - r_m - 3, cx_m + r_m + 3, cy_m + r_m + 3], outline=GOLD if reveal_green else theme["accent"], width=5)
        d.rounded_rectangle([320, 1158, W - 56, 1266], radius=30, fill=theme["card_bg"], outline=theme["accent"], width=4)
        q_line = f'Send to a dev  •  Comment "{keyword}"'
        d.text(((320 + W - 56) // 2, 1212), q_line, fill=GOLD, font=fit_font(d, q_line, W - 420, (29, 26, 23)), anchor="mm")
    else:
        cta_p = build_card_patch(seg["beat"], {"counter_p": 1.0, "show_second": True, "list_n": 0, "pulse": round(0.94 + 0.12 * math.sin(t_sec * 5.0), 2)}, day_num, keyword, False, "", theme)
        scene.paste(cta_p, (40, 280), cta_p)
        scene.paste(av_patch, (AV_X, 740), av_patch)
        desk = get_static_desk(theme)
        scene.paste(desk, (0, 1120), desk)
        draw_live_desk_overlays(scene, t_sec, keyword, "IN DM NOW", True, theme)

    hud = build_hud_patch(day_num, series_label, progress_pct, theme)
    scene.paste(hud, (38, 60), hud)
    return scene


# ---------------- TEMPLATE B: 5-STEP PROGRESS BLUEPRINT (HOOK CARD + DARK/CREAM ALTERNATING!) ----------------

def render_blueprint_scene(steps, seg, local_t, t_sec, day_num, series_label, keyword, progress_pct, theme, av_patch, text_hook):
    beat_i = int(seg.get("beat_index", 0))
    role = str(seg["beat"].get("role", "")).upper()
    is_cta = str(seg["beat"].get("cardType", "")).lower() == "cta_gift"
    # Detect whether Beat 0 is a Hook card (so Step 1 is NEVER shown twice!)
    is_hook_beat = (beat_i == 0) and (role in ("HOOK", "INTRO", "SETUP") or len(steps) >= 4)

    if is_hook_beat:
        cur_theme = theme
        scene = get_static_room(cur_theme).copy()
        draw_live_ambient(scene, t_sec, cur_theme)
        d = ImageDraw.Draw(scene, "RGBA")
        slide_y = int((1.0 - ease_out_cubic(local_t / 0.24)) * 28)
        cx0, cy0, cx1, cy1 = 54, 210 + slide_y, W - 54, 780 + slide_y
        d.rounded_rectangle([cx0, cy0, cx1, cy1], radius=38, fill=cur_theme["card_bg"], outline=GOLD, width=5)
        b_lbl = f"{len(steps)}-STEP BLUEPRINT"
        d.rounded_rectangle([cx0 + 42, cy0 + 40, cx0 + 380, cy0 + 106], radius=33, fill=GOLD)
        d.text((cx0 + 211, cy0 + 73), b_lbl, fill=INK, font=load_font(FONT_BOLD, 30), anchor="mm")
        hl = strip_noise(text_hook) or strip_noise(seg["beat"].get("bigStat", "")) or "Follow this exact order"
        f_h, h_lines = fit_wrapped_font(d, hl.upper(), cx1 - cx0 - 96, (66, 56, 46, 38), max_lines=3)
        ty = cy0 + 178
        for ln in h_lines:
            d.text((W // 2, ty), ln, fill="#F8FAFC", font=f_h, anchor="mm")
            ty += 80
        d.rounded_rectangle([cx0 + 120, cy1 - 116, cx1 - 120, cy1 - 46], radius=35, fill=cur_theme["accent"])
        d.text((W // 2, cy1 - 81), "SAVE THIS BEFORE STEP 1", fill=INK, font=load_font(FONT_BOLD, 28), anchor="mm")
        scene.paste(av_patch, (AV_X, 740), av_patch)
        desk = get_static_desk(cur_theme)
        scene.paste(desk, (0, 1120), desk)
        draw_live_desk_overlays(scene, t_sec, f"{len(steps)} STEPS", "BLUEPRINT", True, cur_theme)
        hud = build_hud_patch(day_num, series_label, progress_pct, cur_theme, stepper_idx=0, stepper_total=len(steps))
        scene.paste(hud, (38, 60), hud)
        return scene, cur_theme["light_mode"]

    step_idx = max(0, min(len(steps) - 1, beat_i - 1 if len(steps) >= 3 else beat_i))
    alt_cream = (step_idx % 2 == 1) and (not is_cta)
    cur_theme = THEMES["cream_editorial"] if alt_cream else theme
    scene = get_static_room(cur_theme).copy()
    d = ImageDraw.Draw(scene, "RGBA")

    if not is_cta and steps:
        cur_step = steps[step_idx]
        s_num = cur_step.get("num", step_idx + 1)
        s_title = strip_noise(cur_step.get("title", f"Step {s_num}"))
        s_detail = strip_noise(cur_step.get("detail", "")) or strip_noise(seg["beat"].get("narration", ""))

        slide_x = int((1.0 - ease_out_cubic(local_t / 0.24)) * 34)
        cx0, cy0, cx1, cy1 = 56 + slide_x, 210, W - 56 + slide_x, 790
        d.rounded_rectangle([cx0, cy0 + 14, cx1, cy1 + 14], radius=38, fill=(2, 6, 23, 80 if alt_cream else 150))
        d.rounded_rectangle([cx0, cy0, cx1, cy1], radius=38, fill=cur_theme["card_bg"], outline=cur_theme["accent"], width=5)

        d.rounded_rectangle([cx0 + 42, cy0 + 40, cx0 + 258, cy0 + 108], radius=34, fill=cur_theme["accent"])
        d.text((cx0 + 150, cy0 + 74), f"STEP {s_num}/{len(steps)}", fill=INK if not alt_cream else "#FFFFFF", font=load_font(FONT_BOLD, 30), anchor="mm")

        # Retention callout stamp on Step 2 or Step 3
        if s_num == 3 or (len(steps) <= 3 and s_num == 2):
            d.rounded_rectangle([cx1 - 378, cy0 + 44, cx1 - 42, cy0 + 102], radius=29, fill=GOLD)
            d.text((cx1 - 210, cy0 + 73), "MOST DEVS MISS THIS", fill=INK, font=load_font(FONT_BOLD, 21), anchor="mm")

        f_t, t_lines = fit_wrapped_font(d, s_title.upper(), cx1 - cx0 - 96, (58, 48, 40), max_lines=2)
        ty = cy0 + 150
        for ln in t_lines:
            d.text((cx0 + 46, ty), ln, fill=cur_theme["card_text"], font=f_t)
            ty += 68
        d.rounded_rectangle([cx0 + 46, ty + 14, cx0 + 280, ty + 24], radius=5, fill=cur_theme["good"])
        f_d, d_lines = fit_wrapped_font(d, s_detail, cx1 - cx0 - 96, (36, 31, 27), max_lines=3)
        dy = ty + 52
        for ln in d_lines:
            d.text((cx0 + 46, dy), ln, fill=cur_theme["card_muted"], font=f_d)
            dy += 48

        chip_y = cy1 - 92
        chip_w = (cx1 - cx0 - 96 - (len(steps) - 1) * 14) / max(1, len(steps))
        for i in range(len(steps)):
            bx0 = cx0 + 48 + i * (chip_w + 14)
            active_c = cur_theme["accent"] if i == step_idx else (EMERALD if i < step_idx else ("#E2E8F0" if alt_cream else "#1E293B"))
            d.rounded_rectangle([bx0, chip_y, bx0 + chip_w, chip_y + 42], radius=12, fill=active_c)
            d.text((bx0 + chip_w / 2, chip_y + 21), str(i + 1), fill=INK if i <= step_idx else cur_theme["card_muted"], font=load_font(FONT_BOLD, 22), anchor="mm")

        scene.paste(av_patch, (AV_X, 740), av_patch)
        desk = get_static_desk(cur_theme)
        scene.paste(desk, (0, 1120), desk)
        draw_live_desk_overlays(scene, t_sec, f"STEP {s_num}/{len(steps)}", "BLUEPRINT", True, cur_theme)
    else:
        cta_p = build_card_patch(seg["beat"], {"counter_p": 1.0, "show_second": True, "list_n": 0, "pulse": round(0.94 + 0.12 * math.sin(t_sec * 5.0), 2)}, day_num, keyword, False, "", theme)
        scene.paste(cta_p, (40, 220), cta_p)
        scene.paste(av_patch, (AV_X, 740), av_patch)
        desk = get_static_desk(theme)
        scene.paste(desk, (0, 1120), desk)
        draw_live_desk_overlays(scene, t_sec, keyword, "IN DM NOW", True, theme)

    hud = build_hud_patch(day_num, series_label, progress_pct, cur_theme, stepper_idx=len(steps) - 1 if is_cta else step_idx, stepper_total=max(1, len(steps)))
    scene.paste(hud, (38, 60), hud)
    return scene, cur_theme["light_mode"]


# ---------------- CLEAN KINETIC 1-3 WORD CAPTIONS ----------------

def build_caption_patch(active_chunk, local_idx, keyword, highlight_word="", accent_hex=ORANGE):
    words = [strip_noise(item[2]) for item in active_chunk if strip_noise(item[2])]
    if not words:
        return Image.new("RGBA", (980, 175), (0, 0, 0, 0))
    pw, ph = 980, 175
    patch = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    f_sub = load_font(FONT_BOLD, 56 if len(words) <= 2 else 48)
    space_w = d.textlength(" ", font=f_sub)
    measured = [(idx, w, d.textlength(w, font=f_sub)) for idx, w in enumerate(words)]
    total_w = sum(m[2] for m in measured) + space_w * max(0, len(measured) - 1)
    if total_w > 880:
        f_sub = load_font(FONT_BOLD, 40)
        space_w = d.textlength(" ", font=f_sub)
        measured = [(idx, w, d.textlength(w, font=f_sub)) for idx, w in enumerate(words)]
        total_w = sum(m[2] for m in measured) + space_w * max(0, len(measured) - 1)

    box_w = min(pw - 24, total_w + 68)
    bx0 = (pw - box_w) / 2
    d.rounded_rectangle([bx0, 18, bx0 + box_w, 128], radius=32, fill=(9, 14, 26, 234))

    x = (pw - total_w) / 2
    y = 42
    kw_low = keyword.lower()
    hi_low = highlight_word.lower()
    for idx, w, ww in measured:
        norm = re.sub(r"[^a-z0-9]", "", w.lower())
        is_hi = (kw_low and kw_low == norm) or (hi_low and (hi_low == norm or (len(hi_low) >= 4 and hi_low in norm)))
        if idx == local_idx:
            fill_bg = GOLD if is_hi else parse_hex(accent_hex, 255)
            d.rounded_rectangle([x - 10, y - 8, x + ww + 10, y + 66], radius=16, fill=fill_bg)
            d.text((x, y - 2), w, fill=INK, font=f_sub)
        elif is_hi:
            d.text((x, y), w, fill=GOLD, font=f_sub)
        else:
            d.text((x, y), w, fill="#F8FAFC", font=f_sub)
        x += ww + space_w
    return patch


# ---------------- VARIED DYNAMIC COVER PHOTO ENGINE (IG 3:4 PROFILE-GRID SAFE!) ----------------

COVER_PRESETS = [
    {"theme": "midnight_orange", "pose": "high_point", "expr": "wow_o", "layout": "bold_hook"},
    {"theme": "crimson_alert", "pose": "hands_hips", "expr": "sad_frown", "layout": "stop_mistake"},
    {"theme": "cream_editorial", "pose": "think", "expr": "curious_o", "layout": "editorial_card"},
    {"theme": "electric_indigo", "pose": "thumb_point", "expr": "focused_smile", "layout": "blueprint_stamp"},
    {"theme": "midnight_emerald", "pose": "arms_up", "expr": "grin_squint", "layout": "diff_split"},
    {"theme": "midnight_orange", "pose": "open_palm", "expr": "curious_o", "layout": "question_pill"},
]


def pick_cover_preset(template_id, day_num, hook_text, explicit_pose=None, explicit_expr=None, slot_idx=0):
    if template_id == "template_c_diff":
        order = [4, 1]
    elif template_id == "template_b_blueprint":
        order = [2, 3]
    else:
        order = [0, 5]
    preset = dict(COVER_PRESETS[order[(day_num + slot_idx) % len(order)]])
    if "?" in str(hook_text or "") and not explicit_expr:
        preset["expr"] = "curious_o"
        preset["pose"] = "think"
    if explicit_pose:
        preset["pose"] = resolve_pose_name(explicit_pose)
    if explicit_expr:
        preset["expr"] = resolve_expression_name(explicit_expr)
    return preset


def generate_cover(day_num, headline, badge, keyword, series_label, template_id, diff_card=None, cover_pose=None, cover_expr=None, cover_theme=None, slot_idx=0):
    preset = pick_cover_preset(template_id, day_num, headline, cover_pose, cover_expr, slot_idx=slot_idx)
    t_name = cover_theme if (cover_theme in THEMES) else preset["theme"]
    theme = THEMES[t_name]

    cov = get_static_room(theme).copy()
    draw_live_ambient(cov, 1.0, theme)
    d = ImageDraw.Draw(cov, "RGBA")

    # ALL essential cover elements sit inside y=248..1635 (Instagram 3:4 profile grid crop = y=240..1680!)
    top_pill = (strip_noise(badge) or keyword or f"DAY {day_num}").upper()[:18]
    f_tp = load_font(FONT_BOLD, 32)
    tw = d.textlength(top_pill, font=f_tp)
    d.rounded_rectangle([W // 2 - tw / 2 - 38, 256, W // 2 + tw / 2 + 38, 320], radius=32, fill=theme["accent"], outline=INK, width=4)
    d.text((W // 2, 288), top_pill, fill=INK if not theme["light_mode"] else "#FFFFFF", font=f_tp, anchor="mm")

    clean_hl = (strip_noise(headline) or "STOP GUESSING").upper()
    layout = preset["layout"]

    if layout in ("editorial_card", "blueprint_stamp"):
        f_h, hl_lines = fit_wrapped_font(d, clean_hl, W - 210, (86, 74, 62, 52), max_lines=3)
        d.rounded_rectangle([62, 344, W - 62, 692], radius=38, fill=theme["card_bg"], outline=theme["accent"], width=6)
        step_y = 92 if len(hl_lines) <= 2 else 74
        total_h = (len(hl_lines) - 1) * step_y
        hy = 480 - total_h / 2
        for i, line in enumerate(hl_lines):
            col = theme["accent"] if i == len(hl_lines) - 1 else theme["card_text"]
            d.text((W // 2, hy + i * step_y), line, fill=col, font=f_h, anchor="mm")
        sub_tag = f"DAY {day_num}/100  •  {clean_goal_label(series_label)}"
        d.rounded_rectangle([140, 602, W - 140, 666], radius=32, fill=theme["good"])
        d.text((W // 2, 634), sub_tag, fill=INK, font=fit_font(d, sub_tag, W - 320, (26, 22)), anchor="mm")
    elif layout == "diff_split" and isinstance(diff_card, dict):
        f_h, hl_lines = fit_wrapped_font(d, clean_hl, W - 130, (80, 68, 56, 46), max_lines=2)
        hy = 382 if len(hl_lines) == 1 else 362
        for i, line in enumerate(hl_lines):
            d.text((W // 2, hy + i * 74), line, fill=GOLD if i == len(hl_lines) - 1 else "#F8FAFC", font=f_h, anchor="mm")
        d.rounded_rectangle([64, 488, W // 2 - 14, 704], radius=26, fill="#450A0A", outline="#EF4444", width=5)
        d.rounded_rectangle([W // 2 + 14, 488, W - 64, 704], radius=26, fill="#052E22", outline=EMERALD, width=5)
        draw_vector_icon(d, "cross", 114, 536, 36, color="#FFFFFF", bg="#DC2626")
        draw_vector_icon(d, "check", W // 2 + 64, 536, 36, color=INK, bg=EMERALD_SOFT)
        f_sm = load_font(FONT_BOLD, 28)
        bt = strip_noise(diff_card.get("before_text", "")) or "OLD WAY"
        at = strip_noise(diff_card.get("after_text", "")) or "SYSTEM FIX"
        for li, ln in enumerate(wrap_px(d, bt, f_sm, 370, max_lines=3)):
            d.text((90, 574 + li * 36), ln, fill="#FEE2E2", font=f_sm)
        for li, ln in enumerate(wrap_px(d, at, f_sm, 370, max_lines=3)):
            d.text((W // 2 + 40, 574 + li * 36), ln, fill="#ECFDF5", font=f_sm)
    else:
        f_h, hl_lines = fit_wrapped_font(d, clean_hl, W - 130, (92, 80, 68, 56), max_lines=3)
        step_y = 98 if len(hl_lines) <= 2 else 82
        hy = 446 - ((len(hl_lines) - 1) * step_y) / 2
        for i, line in enumerate(hl_lines):
            col = GOLD if i == len(hl_lines) - 1 else ("#0F172A" if theme["light_mode"] else "#FFFFFF")
            d.text((W // 2 + 5, hy + i * step_y + 6), line, fill=(0, 0, 0, 190), font=f_h, anchor="mm")
            d.text((W // 2, hy + i * step_y), line, fill=col, font=f_h, anchor="mm")
        day_chip = f"DAY {day_num}/100  •  {clean_goal_label(series_label)}"
        chip_y = min(614, int(hy + (len(hl_lines) - 1) * step_y + 72))
        d.rounded_rectangle([190, chip_y, W - 190, chip_y + 62], radius=31, fill=(9, 14, 26, 232), outline=theme["accent"], width=3)
        d.text((W // 2, chip_y + 31), day_chip, fill="#F8FAFC", font=fit_font(d, day_chip, W - 430, (24, 21)), anchor="mm")

    av = render_avatar_patch(
        POSE_TARGETS[preset["pose"]],
        preset["expr"],
        2 if preset["expr"] in ("wow_o", "curious_o") else 0,
        False,
        jacket_col=theme["jacket"],
        cuff_col=theme["cuff"],
    )
    av_hero = av.resize((880, 682), Image.Resampling.LANCZOS)
    cov.paste(av_hero, (100, 712), av_hero)
    desk = get_static_desk(theme)
    cov.paste(desk, (0, 1120), desk)

    cta = f'COMMENT "{keyword}"'
    f_c = fit_font(d, cta, W - 260, (52, 44, 38))
    d.rounded_rectangle([110, 1368, W - 110, 1482], radius=38, fill="#020617", outline=GOLD, width=6)
    d.text((W // 2, 1425), cta, fill=GOLD, font=f_c, anchor="mm")

    cov = draw_watermark(cov, "@skillvault.india", y_pos=WM_Y_COVER, light_mode=theme["light_mode"])
    os.makedirs("output", exist_ok=True)
    cov.save("output/cover.jpg", "JPEG", quality=93)
    meta = {"preset": preset["layout"], "theme": t_name, "pose": preset["pose"], "expression": preset["expr"]}
    print(f"[COVER] {meta}")
    return meta


# ---------------- MAIN PIPELINE ----------------

def pick_reel_theme(template_id, day_num, explicit_theme=None):
    if explicit_theme in THEMES:
        return THEMES[explicit_theme]
    if template_id == "template_c_diff":
        return THEMES["crimson_alert"] if day_num % 2 == 0 else THEMES["midnight_orange"]
    if template_id == "template_b_blueprint":
        return THEMES["electric_indigo"] if day_num % 2 == 0 else THEMES["midnight_emerald"]
    return [THEMES["midnight_orange"], THEMES["midnight_emerald"], THEMES["electric_indigo"]][day_num % 3]


async def main():
    t0 = time.time()
    raw_env = os.environ.get("REEL_PAYLOAD", "{}").strip()
    data = json.loads(raw_env) if raw_env else {}

    product_title = clean_en(data.get("productTitle", ""))
    keyword = clean_keyword(data.get("cta_keyword") or data.get("dmKeyword") or "")
    raw_beats = data.get("beats")
    diff_card = data.get("diff_card") if isinstance(data.get("diff_card"), dict) else {}
    steps = [s for s in (data.get("steps") or []) if isinstance(s, dict) and strip_noise(s.get("title", ""))]
    template_id = str(data.get("template_id") or data.get("templateId") or "template_a_parable").lower().strip()
    if template_id not in ("template_a_parable", "template_c_diff", "template_b_blueprint"):
        template_id = "template_a_parable"

    if not product_title or not keyword or not isinstance(raw_beats, list) or not raw_beats:
        raise ValueError("Missing required REEL_PAYLOAD fields (productTitle, cta_keyword/dmKeyword, beats).")

    beats = [normalize_beat(b, i, len(raw_beats), diff_card) for i, b in enumerate(raw_beats)]
    validate_payload_strict(data, beats, diff_card, steps, template_id)

    day_num = int(data.get("challengeDay") or data.get("dayNumber") or compute_default_day())
    lang_mode = str(data.get("langMode", "ENGLISH")).upper().strip()
    voice = data.get("voiceId") or ("te-IN-MohanNeural" if lang_mode == "TELUGU" else "en-IN-PrabhatNeural")
    series_label = clean_goal_label(data.get("series_bar") or data.get("challengeGoal") or "100 DEV PLAYBOOKS")
    text_hook = strip_noise(data.get("textHook") or data.get("hook") or beats[0].get("narration", ""))
    cover_headline = data.get("cover_headline") or data.get("coverHeadline") or text_hook or product_title
    cover_badge = data.get("cover_badge") or keyword
    watermark_handle = data.get("watermark") or "@skillvault.india"
    fallback_script = clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or data.get("script") or text_hook)
    slot_idx = int(data.get("slotIndex") or data.get("slot_index") or 0)

    theme = pick_reel_theme(template_id, day_num, data.get("cover_theme"))
    caption_accent = data.get("accent_color") if data.get("accent_color") and data.get("accent_color") != "#FF6B35" else theme["accent"]

    wav_path, total_sec, amps, timeline, voice_used = await build_master_audio(beats, fallback_script, voice)
    total_frames = max(FPS * 4, int(total_sec * FPS))
    print(f"[RENDER] template={template_id} theme={theme['name']} audio={total_sec:.2f}s frames={total_frames} voice={voice_used}")

    cover_meta = generate_cover(
        day_num, cover_headline, cover_badge, keyword, series_label, template_id,
        diff_card=diff_card,
        cover_pose=data.get("cover_pose"),
        cover_expr=data.get("cover_expression"),
        cover_theme=data.get("cover_theme"),
        slot_idx=slot_idx,
    )

    room_static = get_static_room(theme)
    desk_static = get_static_desk(theme)

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-", "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", "-shortest", "output/reel.mp4",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_file,
    )

    dim_cur, zoom_cur, t_idx = 0.0, 1.0, 0
    prev_pose = beats[0]["pose"]
    av_cache_key, av_patch = None, None
    card_cache_key, card_patch = None, None
    cap_cache_key, cap_patch = None, None
    hud_cache_key, hud_patch = None, None

    for f_idx in range(total_frames):
        t_sec = f_idx / float(FPS)
        prev_idx = t_idx
        while t_idx < len(timeline) - 1 and t_sec >= timeline[t_idx]["end_s"]:
            t_idx += 1
        if t_idx != prev_idx:
            prev_pose = timeline[prev_idx]["beat"].get("pose", "thumb_point")

        seg = timeline[t_idx]
        beat = seg["beat"]
        local_t = max(0.0, t_sec - seg["start_s"])
        ctype = str(beat.get("cardType", "vs_split")).lower().strip()

        cur_pose = beat.get("pose", "thumb_point")
        amp = amps[f_idx] if f_idx < len(amps) else 0.0
        mouth_bucket = 3 if amp > 0.52 else (2 if amp > 0.28 else (1 if amp > 0.12 else 0))
        blink = (f_idx % 74) in (0, 1, 2)
        p_params = interp_pose(prev_pose, cur_pose, local_t, t_sec, amp)
        bob_y = int(math.sin(t_sec * 2.5) * 4.0)

        a_key = (
            p_params["le"], p_params["lw"], p_params["re"], p_params["rw"],
            p_params["lh"], p_params["rh"], p_params["hx"], p_params["hy"],
            p_params["look_x"], p_params["look_y"], p_params["sparkles"],
            beat.get("expression", "focused_smile"), mouth_bucket, blink,
        )
        if a_key != av_cache_key:
            av_cache_key = a_key
            av_patch = render_avatar_patch(p_params, beat.get("expression", "focused_smile"), mouth_bucket, blink, theme["jacket"], theme["cuff"])

        prog_step = round((f_idx / float(max(1, total_frames - 1))) * 50) / 50.0
        wm_light = theme["light_mode"]

        if template_id == "template_c_diff":
            scene = render_diff_scene(diff_card, seg, local_t, t_sec, day_num, series_label, keyword, prog_step, theme, av_patch, len(timeline))
        elif template_id == "template_b_blueprint":
            scene, wm_light = render_blueprint_scene(steps, seg, local_t, t_sec, day_num, series_label, keyword, prog_step, theme, av_patch, text_hook)
        else:
            scene = room_static.copy()
            draw_live_ambient(scene, t_sec, theme)
            scene.paste(av_patch, (AV_X, AV_Y + bob_y), av_patch)
            scene.paste(desk_static, (0, 1120), desk_static)
            status_ok = "fail" not in ctype and "red" not in ctype
            draw_live_desk_overlays(scene, t_sec, beat.get("laptopTop", "SKILLVAULT"), beat.get("laptopBottom", "LIVE SYSTEM"), status_ok, theme)

            wants_dim = bool(beat.get("dimRoom")) or str(beat.get("emotion", "")).lower() in ("whisper", "warm_whisper")
            dim_cur += ((1.0 if wants_dim else 0.0) - dim_cur) * 0.14
            zoom_cur += ((1.04 if wants_dim else 1.0) - zoom_cur) * 0.12
            if zoom_cur > 1.003:
                nw, nh = int(W / zoom_cur), int(H / zoom_cur)
                left, top = (W - nw) // 2, (H - nh) // 2
                scene = scene.crop((left, top, left + nw, top + nh)).resize((W, H), Image.Resampling.BILINEAR)
            if dim_cur > 0.02:
                scene = ImageEnhance.Brightness(scene).enhance(1.0 - 0.22 * dim_cur)

            if prog_step != hud_cache_key:
                hud_cache_key = prog_step
                hud_patch = build_hud_patch(day_num, series_label, prog_step, theme)
            scene.paste(hud_patch, (38, 60), hud_patch)

            n_items = len(beat.get("listItems") or []) if ctype == "checklist" else 0
            step_gap = (seg["dur_s"] * 0.56) / max(1, n_items) if n_items else 1.0
            list_n = min(n_items, int(local_t / max(0.05, step_gap * 0.72)) + 1) if n_items else 0
            counter_p = round(min(1.0, local_t / 0.85), 2) if ctype in ("counter", "diagram_meter", "timeline_cut") else 1.0
            pulse_val = round(0.92 + 0.14 * math.sin(t_sec * 5.0), 2) if ctype in ("counter", "cta_gift") else 1.0
            show_second = local_t >= 0.26
            c_key = (t_idx, counter_p, show_second, list_n, pulse_val)
            if c_key != card_cache_key:
                card_cache_key = c_key
                card_patch = build_card_patch(
                    beat,
                    {"counter_p": counter_p, "show_second": show_second, "list_n": list_n, "pulse": pulse_val},
                    day_num, keyword, is_hook_frame=(t_idx == 0), text_hook=text_hook, theme=theme,
                )
            slide_y = int((1.0 - ease_out_cubic(local_t / 0.22)) * 24)
            scene.paste(card_patch, (40, 152 + slide_y), card_patch)

        chunks = seg["chunks"]
        if chunks:
            active_ci = len(chunks) - 1
            for ci, ch in enumerate(chunks):
                if t_sec <= ch[-1][1] + 0.10:
                    active_ci = ci
                    break
            active_chunk = chunks[active_ci]
            local_wi = 0
            for wi, (s0, _, _) in enumerate(active_chunk):
                if t_sec >= s0:
                    local_wi = wi
            k_key = (t_idx, active_ci, local_wi)
            if k_key != cap_cache_key:
                cap_cache_key = k_key
                cap_patch = build_caption_patch(active_chunk, local_wi, keyword, beat.get("highlightWord", ""), caption_accent)
            scene.paste(cap_patch, (50, CAP_Y), cap_patch)

        scene = draw_watermark(scene, watermark_handle, y_pos=WM_Y_VIDEO, light_mode=wm_light)
        proc.stdin.write(scene.tobytes())

    proc.stdin.close()
    rc = proc.wait()
    log_file.close()
    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            tail = lf.read()[-1200:]
        raise RuntimeError(f"FFmpeg failed ({rc}):\n{tail}")

    report = {
        "template_id": template_id,
        "theme": theme["name"],
        "voice_used": voice_used,
        "duration_sec": round(total_sec, 2),
        "frames": total_frames,
        "cover": cover_meta,
        "render_elapsed_sec": round(time.time() - t0, 1),
    }
    with open("output/render_report.json", "w", encoding="utf-8") as rf:
        json.dump(report, rf, indent=2)
    print(f"[RENDER] Complete: {json.dumps(report)}")


if __name__ == "__main__":
    asyncio.run(main())
