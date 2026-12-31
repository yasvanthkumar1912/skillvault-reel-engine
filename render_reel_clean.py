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
from PIL import Image, ImageDraw, ImageFont

# ---------------- OUTPUT & AUDIO CONSTANTS ----------------
W, H = 1080, 1920
FPS = int(os.environ.get("REEL_FPS", "24"))
SR = 24000
CAP_Y = 1455
WM_Y_VIDEO = 1665
WM_Y_COVER = 1585

# Calm editorial + dark-slate palette (zero neon glare, zero bloom)
BG_DARK = "#0B111E"
BG_SLATE = "#121B2E"
BG_CREAM = "#F4F1EA"
BG_WARM = "#EFECE4"
SURFACE_DARK = "#162238"
SURFACE_LIGHT = "#FFFFFF"
INK = "#0F172A"
MUTED_LIGHT = "#475569"
WHITE = "#F8FAFC"
MUTED_DARK = "#94A3B8"
ACCENT_BLUE = "#2563EB"
ACCENT_TEAL = "#0D9488"
ACCENT_AMBER = "#D97706"
ACCENT_RED = "#DC2626"
ACCENT_GREEN = "#16A34A"

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
FONT_REG_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans.ttf",
]
FONT_BOLD = next((p for p in FONT_BOLD_CANDIDATES if os.path.exists(p)), FONT_BOLD_CANDIDATES[0])
FONT_REG = next((p for p in FONT_REG_CANDIDATES if os.path.exists(p)), FONT_REG_CANDIDATES[0])
_FONT_CACHE = {}


def load_font(size, bold=True):
    key = (int(size), bool(bold))
    if key not in _FONT_CACHE:
        path = FONT_BOLD if bold else FONT_REG
        try:
            _FONT_CACHE[key] = ImageFont.truetype(path, key[0])
        except Exception:
            _FONT_CACHE[key] = ImageFont.load_default()
    return _FONT_CACHE[key]


_FTEST = load_font(32, True)
try:
    HAS_RUPEE = bytes(_FTEST.getmask("\u20b9")) != bytes(_FTEST.getmask("\u0378"))
except Exception:
    HAS_RUPEE = False


# ---------------- TEXT HYGIENE ----------------

def compute_default_day():
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    start = datetime(2026, 12, 15, tzinfo=ist)
    return max(1, (now.date() - start.date()).days + 1)


def has_raw_expr(text):
    s = str(text or "")
    return ("{{" in s) or ("}}" in s)


def clean_keyword(raw_kw):
    return re.sub(r"[^A-Za-z0-9_]", "", str(raw_kw or "").strip()).upper()


def clean_en(text):
    if not text:
        return ""
    s = str(text)
    if has_raw_expr(s):
        return ""
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = s.replace("->", " \u2192 ")
    if not HAS_RUPEE:
        s = s.replace("\u20b9", "Rs.")
    out = []
    for ch in s:
        cp = ord(ch)
        if (0x20 <= cp <= 0x7E) or cp in (0x20B9, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2022, 0x2192):
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def clean_tts(text):
    if not text:
        return ""
    s = str(text)
    if has_raw_expr(s):
        return ""
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = s.replace("\u20b9", " rupees ").replace("->", " to ").replace("\u2192", " to ").replace("\u2022", ", ")
    return re.sub(r"\s+", " ", s).strip()


def strip_noise(text):
    s = clean_en(text)
    if not s:
        return ""
    s = re.sub(r"(?i)\s*,?\s*\bor\s+(?:drop\s+)?(?:a\s+)?(?:fire|flame)(?:\s+emoji)?\b", "", s)
    s = re.sub(r"(?i)\b(?:drop\s+)?(?:a\s+)?(?:fire|flame)\s+emoji\b", "", s)
    s = re.sub(
        r"(?i)\b(?:for|just|only|at)\s+(?:\brs\.?|\binr|\u20b9)\s*\d[\d,]*(?:\.\d+)?(?![lLkKcC]|\s*(?:lpa|cr|crore|lakh|lakhs))\b(?:\s*only\b)?",
        "", s,
    )
    s = re.sub(r"(?i)\s+(?:for|at|just|only)\s*$", "", s)
    s = re.sub(r"\s*[-\u2013\u2014:,/]+\s*$", "", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_hex(hx, alpha=255):
    hx = str(hx or "").lstrip("#")
    if len(hx) == 6:
        try:
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), alpha)
        except ValueError:
            pass
    return (37, 99, 235, alpha)


def ease_out_cubic(u):
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


def ease_in_out_sine(u):
    u = max(0.0, min(1.0, u))
    return 0.5 - 0.5 * math.cos(math.pi * u)


def wrap_px(draw, text, font, max_w, max_lines=3):
    text = clean_en(text)
    if not text:
        return []
    words = [w for w in text.split(" ") if w]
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
    return lines or ([words[0]] if words else [])


def fit_wrapped(draw, text, max_w, sizes, max_lines=2, bold=True):
    clean_t = clean_en(text) or " "
    total_words = len(clean_t.split())
    for sz in sizes:
        f = load_font(sz, bold)
        lines = wrap_px(draw, clean_t, f, max_w, max_lines=max_lines)
        shown = " ".join(lines).replace("...", "").split()
        if len(lines) <= max_lines and len(shown) >= total_words and all(draw.textlength(ln, font=f) <= max_w for ln in lines):
            return f, lines
    f_min = load_font(sizes[-1], bold)
    return f_min, wrap_px(draw, clean_t, f_min, max_w, max_lines=max_lines)


def clean_goal_label(goal_raw):
    g = clean_en(goal_raw)
    g = re.sub(r"(?i)^day\s*\d+\s*[-\u2013:|/\u2022]*\s*", "", g).strip()
    g = re.sub(r"(?i)\bDAY\s*\d+/\d+\b", "", g).strip(" \u2022-|:")
    if not g or "1.5l" in g.lower() or "ebook" in g.lower():
        return "100 DEV PLAYBOOKS"
    return g[:24]


# ---------------- CARD ARCHETYPE ROUTER (SCRIPT -> VISUAL CARD) ----------------

def pick_card_style(beat, idx, total_beats, template_id, diff_card, steps):
    ctype = str(beat.get("cardType") or beat.get("visual_tag") or "").lower().strip()
    role = str(beat.get("role") or "").upper().strip()
    nar = str(beat.get("narration") or "").lower()

    if idx == total_beats - 1 or ctype == "cta_gift" or role == "CTA":
        return "cta_card"
    if template_id == "template_c_diff" and isinstance(diff_card, dict) and (diff_card.get("before_text") or diff_card.get("after_text")):
        return "diff_card"
    if ctype in ("chat_fail", "chat", "dm_card") or any(w in nar for w in ("hr ", "recruiter", "reply", "message", "email", "ghost", "notice period")):
        return "chat_card"
    if ctype in ("diagram_meter", "vs_split", "counter") or any(w in nar for w in ("vs ", "versus", "200", "10 ", "lpa", "ctc", "in-hand", "compare")):
        return "compare_bars"
    if template_id == "template_b_blueprint" or ctype == "checklist" or (steps and idx >= 1):
        return "steps_card"
    if idx == 0 or role == "HOOK":
        return "hook_editorial"
    return "insight_card"


def normalize_beat(raw_b, idx, total_beats, diff_card, template_id, steps):
    b = dict(raw_b) if isinstance(raw_b, dict) else {"narration": str(raw_b)}
    role = str(b.get("role") or b.get("cardBadge") or ("HOOK" if idx == 0 else ("CTA" if idx == total_beats - 1 else f"BEAT {idx + 1}"))).upper().strip()
    spoken = ""
    for k in ("narration", "ttsText", "tts_text", "captionEn", "subtitle", "text"):
        val = strip_noise(b.get(k, ""))
        if val:
            spoken = val
            break
    b["narration"] = spoken
    b["ttsText"] = spoken
    b["captionEn"] = spoken
    b["role"] = role
    b["highlightWord"] = re.sub(r"[^A-Za-z0-9]", "", str(b.get("highlight_word") or b.get("highlightWord") or "")).lower()

    clauses = [c.strip() for c in re.split(r"[.?!;\u2013\u2014]+", spoken) if c.strip()]
    lines = [strip_noise(x) for x in (b.get("card_lines") or []) if strip_noise(x)]
    b["bigStat"] = strip_noise(b.get("bigStat") or b.get("card_title") or b.get("title") or (lines[0] if lines else (clauses[0][:44] if clauses else spoken[:44])))
    b["leftPill"] = strip_noise(b.get("leftPill") or b.get("left_text") or b.get("before_text") or (lines[0] if lines else (clauses[0] if clauses else "")))
    b["rightPill"] = strip_noise(b.get("rightPill") or b.get("right_text") or b.get("after_text") or (lines[1] if len(lines) >= 2 else (clauses[1] if len(clauses) >= 2 else "")))
    b["cardBadge"] = strip_noise(b.get("cardBadge") or role)[:22]
    b["cardStyle"] = pick_card_style(b, idx, total_beats, template_id, diff_card, steps)
    return b


def validate_payload(data, beats):
    blob = json.dumps(data, ensure_ascii=False)
    if "{{" in blob or "}}" in blob:
        raise ValueError("Blocked raw n8n expression ('{{' or '}}') inside REEL_PAYLOAD.")
    if not any(b.get("narration") for b in beats) and not clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or ""):
        raise ValueError("Zero speakable narration found in REEL_PAYLOAD.")


# ---------------- AUDIO: LOCKED CONSISTENT VOICE + SOFT AMBIENT BED ----------------

def read_wav_samples(wav_path):
    with wave.open(wav_path, "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return list(struct.unpack(f"<{len(raw) // 2}h", raw)) if raw else []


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
        raise ValueError("TTS input string is empty.")

    # Default to 'edge' for rock-solid, consistent Indian English voice across every Reel.
    engine_pref = os.environ.get("TTS_ENGINE", "edge").strip().lower()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if engine_pref == "gemini" and api_key:
        tts_model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts"
        tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip() or "Puck"
        tts_lang = os.environ.get("GEMINI_TTS_LANG", "en-IN").strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{tts_model}:generateContent"
        for attempt in range(2):
            payload = {
                "contents": [{"parts": [{"text": clean_input}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "languageCode": tts_lang,
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": tts_voice}},
                    },
                },
            }
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key}, method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                inline = next((p["inlineData"] for p in body["candidates"][0]["content"]["parts"] if "inlineData" in p), None)
                if inline:
                    raw_path = "gemini_tts_raw.bin"
                    with open(raw_path, "wb") as rf:
                        rf.write(base64.b64decode(inline["data"]))
                    cmd = ["ffmpeg", "-y", "-i", raw_path, "-c:a", "libmp3lame", "-q:a", "2", out_mp3]
                    if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0 and os.path.getsize(out_mp3) > 500:
                        return [], f"{tts_model}:{tts_voice}"
            except Exception as e:
                print(f"[TTS] Gemini attempt {attempt + 1} fallback: {repr(e)}")
            await asyncio.sleep(1.5)

    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": "+8%", "pitch": "+0Hz", "volume": "+0%"}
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
                print(f"[TTS] SUCCESS edge-tts:{voice} ({len(boundaries)} boundaries)")
                return boundaries, f"edge-tts:{voice}"
        except Exception as e:
            last_err = e
            print(f"[TTS] edge-tts attempt {attempt + 1} error: {repr(e)}")
        await asyncio.sleep(1.5)
    raise RuntimeError(f"TTS failed completely: {repr(last_err)}")


def align_beats_to_audio(tts_texts, boundaries, voice_samples):
    n = len(tts_texts)
    speech_dur = len(voice_samples) / float(SR)
    if n <= 1:
        return [(0.0, speech_dur)]
    wb = [b for b in boundaries if b[0] == "WordBoundary"]
    if wb:
        counts = [max(0, len(re.findall(r"[A-Za-z0-9]+", t))) for t in tts_texts]
        total_w = sum(counts)
        if total_w > 0:
            splits, acc = [], 0
            for i in range(n - 1):
                acc += counts[i]
                mi = min(len(wb) - 1, max(0, int(round((acc / float(total_w)) * len(wb)))))
                prev_s = splits[-1] if splits else 0.0
                splits.append(max(prev_s + 0.55, min(speech_dur - 0.55 * (n - 1 - i), wb[mi][1])))
            wins, cur = [], 0.0
            for sp in splits:
                wins.append((cur, sp))
                cur = sp
            wins.append((cur, speech_dur))
            return wins

    lengths = [max(8, len(t)) for t in tts_texts]
    tot = float(sum(lengths))
    wins, cur = [], 0.0
    for i in range(n - 1):
        cur += speech_dur * (lengths[i] / tot)
        wins.append((wins[-1][1] if wins else 0.0, cur))
    wins.append((wins[-1][1] if wins else 0.0, speech_dur))
    return wins


def build_soft_bed():
    loop_sec = 8.0
    loop_n = int(SR * loop_sec)
    chords = [
        (130.81, 196.00, 261.63),
        (103.83, 155.56, 207.65),
        (116.54, 174.61, 233.08),
        (98.00, 146.83, 196.00),
    ]
    buf = [0.0] * loop_n
    cn = loop_n // 4
    for ci, freqs in enumerate(chords):
        st = ci * cn
        for i in range(cn):
            u = i / float(cn)
            t = i / float(SR)
            env = min(1.0, u / 0.12) * min(1.0, (1.0 - u) / 0.12)
            buf[st + i] = sum(math.sin(2 * math.pi * f * t) * (0.045 if j == 0 else 0.022) for j, f in enumerate(freqs)) * env
    return buf


def synth_soft_pop(kind="pop"):
    n = int(SR * 0.11)
    out = []
    f0, f1 = (440.0, 620.0) if kind == "pop" else (320.0, 480.0)
    for i in range(n):
        t = i / float(SR)
        env = math.sin(math.pi * (t / 0.11)) ** 1.4
        out.append(math.sin(2 * math.pi * (f0 + (f1 - f0) * (t / 0.11)) * t) * env * 0.08)
    return out


def build_caption_timings(en_text, start_s, dur_s):
    words = [w for w in strip_noise(en_text).split(" ") if w]
    if not words or dur_s <= 0.1:
        return []
    weights = [max(2.2, len(w) * 0.85) for w in words]
    tot = float(sum(weights))
    out, cur = [], start_s
    for w, wt in zip(words, weights):
        ds = dur_s * (wt / tot)
        out.append((cur, cur + ds, w))
        cur += ds
    return out


def chunk_punchy(w_timings, max_words=3):
    chunks, cur = [], []
    for item in w_timings:
        cur.append(item)
        if item[2].endswith((".", "?", "!")) and cur:
            chunks.append(cur)
            cur = []
        elif len(cur) >= max_words:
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
    full_tts = " ".join(p for p in tts_parts if p).strip() or clean_tts(fallback_script)
    if not full_tts:
        raise ValueError("No speakable text.")
    if not any(tts_parts):
        tts_parts = [full_tts] + [""] * max(0, len(beats) - 1)

    mp3_raw, wav_raw = "voice_continuous.mp3", "voice_continuous.wav"
    boundaries, voice_used = await synth_continuous_tts(full_tts, voice, mp3_raw)
    subprocess.run(["ffmpeg", "-y", "-i", mp3_raw, "-ar", str(SR), "-ac", "1", wav_raw], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    voice_samples = read_wav_samples(wav_raw)
    if not voice_samples:
        raise RuntimeError("Decoded TTS WAV is empty.")

    beat_windows = align_beats_to_audio([p or " " for p in tts_parts], boundaries, voice_samples)
    tail_n = int(SR * 0.45)
    total_n = len(voice_samples) + tail_n
    total_sec = total_n / float(SR)

    bed = build_soft_bed()
    mixed = [0.0] * total_n
    for k in range(total_n):
        v = voice_samples[k] if k < len(voice_samples) else 0
        mixed[k] = v + bed[k % len(bed)] * 0.11 * 32767.0

    pop = synth_soft_pop("pop")
    wb = [b for b in boundaries if b[0] == "WordBoundary"]
    timeline = []
    for idx, (beat, (s0, s1)) in enumerate(zip(beats, beat_windows)):
        if idx > 0:
            pos0 = int(s0 * SR)
            for j, sv in enumerate(pop):
                if pos0 + j < total_n:
                    mixed[pos0 + j] += sv * 32767.0
        end_s = total_sec if idx == len(beats) - 1 else s1
        seg_words = [(b[1], b[2], b[3]) for b in wb if b[1] >= s0 - 0.06 and b[1] < s1 + 0.02] if wb else []
        cap_timings = seg_words if len(seg_words) >= 2 else build_caption_timings(beat.get("captionEn", ""), s0, max(0.4, s1 - s0))
        timeline.append({"beat": beat, "beat_index": idx, "start_s": s0, "end_s": end_s, "dur_s": max(0.4, end_s - s0), "chunks": chunk_punchy(cap_timings, 3)})

    raw_wav, master_wav = "mix_raw.wav", "full_audio.wav"
    write_wav_samples(raw_wav, mixed)
    af = "highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=12:release=140:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=9"
    subprocess.run(["ffmpeg", "-y", "-i", raw_wav, "-af", af, "-ar", str(SR), "-ac", "1", master_wav], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    final_sec = len(read_wav_samples(master_wav)) / float(SR)
    return master_wav, final_sec, timeline, voice_used


# ---------------- CLEAN EDITORIAL / UI CARD RENDERER (NO AVATAR, NO GLARE) ----------------

def draw_background(d, dark_mode=True, accent_hex=ACCENT_BLUE, t_sec=0.0):
    bg = parse_hex(BG_DARK if dark_mode else BG_CREAM, 255)
    d.rectangle([0, 0, W, H], fill=bg)
    # Very subtle dot grid for depth without clutter
    dot_c = (255, 255, 255, 13) if dark_mode else (15, 23, 42, 14)
    shift_y = int((t_sec * 18) % 64)
    for y in range(-64 + shift_y, H + 64, 64):
        for x in range(44, W, 64):
            d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=dot_c)
    # Soft top accent bar (subtle, never neon)
    d.rectangle([0, 0, W, 10], fill=parse_hex(accent_hex, 255))


def draw_top_hud(d, day_num, series_label, progress_pct, dark_mode=True, accent_hex=ACCENT_BLUE):
    fg = WHITE if dark_mode else INK
    sub_fg = MUTED_DARK if dark_mode else MUTED_LIGHT
    pill_bg = (22, 34, 56, 230) if dark_mode else (255, 255, 255, 235)
    border_c = (255, 255, 255, 26) if dark_mode else (15, 23, 42, 24)
    d.rounded_rectangle([54, 72, W - 54, 134], radius=31, fill=pill_bg, outline=border_c, width=2)
    d.text((84, 103), f"DAY {day_num}/100", font=load_font(24, True), fill=parse_hex(accent_hex, 255), anchor="lm")
    bx0, bx1 = 278, 690
    d.rounded_rectangle([bx0, 97, bx1, 109], radius=6, fill=(255, 255, 255, 24) if dark_mode else (15, 23, 42, 22))
    fw = max(bx0 + 16, bx0 + int((bx1 - bx0) * max(0.04, min(1.0, progress_pct))))
    d.rounded_rectangle([bx0, 97, fw, 109], radius=6, fill=parse_hex(accent_hex, 255))
    d.text((W - 84, 103), clean_goal_label(series_label), font=load_font(21, True), fill=sub_fg, anchor="rm")


def render_story_frame(seg, local_t, t_sec, day_num, series_label, keyword, progress_pct, template_id, diff_card, steps, text_hook, total_beats, product_title, handle="@skillvault.india"):
    beat = seg["beat"]
    bi = int(seg["beat_index"])
    style = beat.get("cardStyle", "insight_card")
    is_cta = (style == "cta_card") or (bi == total_beats - 1)

    dark_mode = style in ("hook_editorial", "compare_bars", "cta_card")
    accent_hex = ACCENT_AMBER if is_cta else (ACCENT_RED if style == "chat_card" else (ACCENT_TEAL if style == "compare_bars" else ACCENT_BLUE))

    # Gentle zoom-in (1.00 -> 1.045) for alive motion without jarring cuts
    zoom = 1.0 + 0.045 * ease_in_out_sine(min(1.0, local_t / max(1.0, seg["dur_s"])))
    anim = ease_out_cubic(local_t / 0.26)
    dy = int((1.0 - anim) * 34)

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    draw_background(d, dark_mode=dark_mode, accent_hex=accent_hex, t_sec=t_sec)
    draw_top_hud(d, day_num, series_label, progress_pct, dark_mode=dark_mode, accent_hex=accent_hex)

    card_bg = parse_hex(SURFACE_DARK if dark_mode else SURFACE_LIGHT, 248)
    card_border = (255, 255, 255, 28) if dark_mode else (15, 23, 42, 26)
    fg = WHITE if dark_mode else INK
    muted = MUTED_DARK if dark_mode else MUTED_LIGHT

    if is_cta:
        d.rounded_rectangle([290, 390 + dy, W - 290, 444 + dy], radius=27, fill=parse_hex(ACCENT_AMBER, 255))
        d.text((W // 2, 417 + dy), "FREE PLAYBOOK IN DM", font=load_font(23, True), fill=INK, anchor="mm")

        d.rounded_rectangle([74, 492 + dy, W - 74, 1180 + dy], radius=38, fill=card_bg, outline=parse_hex(ACCENT_AMBER, 220), width=3)
        f_pt, pt_l = fit_wrapped(d, product_title, W - 180, (44, 38, 32), max_lines=2, bold=True)
        py = 595 + dy
        for ln in pt_l:
            d.text((W // 2, py), ln, font=f_pt, fill=WHITE, anchor="mm")
            py += 58

        d.text((W // 2, 760 + dy), "Comment this keyword below:", font=load_font(30, False), fill=muted, anchor="mm")
        d.rounded_rectangle([140, 815 + dy, W - 140, 965 + dy], radius=30, fill=parse_hex(ACCENT_AMBER, 255))
        d.text((W // 2, 890 + dy), keyword, font=load_font(68, True), fill=INK, anchor="mm")
        d.text((W // 2, 1055 + dy), "Exact Topmate link sent straight to your inbox", font=load_font(28, False), fill="#FDE68A", anchor="mm")

    elif style == "diff_card":
        badge = strip_noise(diff_card.get("top_badge", "")) or "BEFORE \u2192 AFTER"
        d.rounded_rectangle([74, 210 + dy, W - 74, 272 + dy], radius=31, fill=INK)
        d.text((W // 2, 241 + dy), badge, font=load_font(25, True), fill=WHITE, anchor="mm")

        b_txt = strip_noise(diff_card.get("before_text", "")) or beat.get("leftPill", "")
        a_txt = strip_noise(diff_card.get("after_text", "")) or beat.get("rightPill", "")
        why_txt = strip_noise(diff_card.get("why_it_wins", ""))

        # Before card (always visible, struck through after beat 0)
        d.rounded_rectangle([74, 320 + dy, W - 74, 650 + dy], radius=30, fill=card_bg, outline=parse_hex(ACCENT_RED, 200), width=3)
        d.rounded_rectangle([114, 354 + dy, 285, 396 + dy], radius=20, fill=(220, 38, 38, 30))
        d.text((200, 375 + dy), "BEFORE", font=load_font(21, True), fill=ACCENT_RED, anchor="mm")
        fb, bl = fit_wrapped(d, b_txt, W - 220, (44, 38, 34), max_lines=3, bold=True)
        by = 455 + dy
        for ln in bl:
            d.text((114, by), ln, font=fb, fill=INK, anchor="lm")
            if bi >= 1:
                lw = d.textlength(ln, font=fb)
                d.line([(114, by + 2), (114 + lw, by + 2)], fill=ACCENT_RED, width=5)
            by += 58

        # After card (reveals smoothly)
        reveal = 1.0 if bi >= 1 else max(0.0, min(1.0, (local_t - 0.5) / 0.4))
        if reveal > 0:
            a_col = parse_hex(ACCENT_GREEN, int(255 * reveal))
            d.rounded_rectangle([74, 700 + dy, W - 74, 1140 + dy], radius=30, fill=card_bg, outline=a_col, width=4)
            d.rounded_rectangle([114, 736 + dy, 276, 778 + dy], radius=20, fill=(22, 163, 74, 32))
            d.text((195, 757 + dy), "AFTER", font=load_font(21, True), fill=ACCENT_GREEN, anchor="mm")
            fa, al = fit_wrapped(d, a_txt, W - 220, (46, 40, 34), max_lines=3, bold=True)
            ay = 838 + dy
            for ln in al:
                d.text((114, ay), ln, font=fa, fill=INK, anchor="lm")
                ay += 60
            if why_txt:
                d.text((114, 1068 + dy), f"Why it works: {why_txt}", font=load_font(25, False), fill=MUTED_LIGHT, anchor="lm")

    elif style == "chat_card":
        d.rounded_rectangle([74, 230 + dy, W - 74, 1120 + dy], radius=34, fill=card_bg, outline=card_border, width=2)
        d.text((120, 290 + dy), "RECRUITER / HR THREAD", font=load_font(22, True), fill=MUTED_LIGHT, anchor="lm")
        d.line([(114, 336 + dy), (W - 114, 336 + dy)], fill=(15, 23, 42, 22), width=2)

        # Bubble 1: Candidate message
        m1 = strip_noise(beat.get("leftPill", "")) or "Sharing my updated profile & notice details."
        d.rounded_rectangle([124, 392 + dy, W - 180, 565 + dy], radius=26, fill=(226, 232, 240, 255))
        f1, l1 = fit_wrapped(d, m1, W - 340, (34, 30), max_lines=3, bold=False)
        for i, ln in enumerate(l1):
            d.text((156, 442 + dy + i * 44), ln, font=f1, fill=INK, anchor="lm")

        # Bubble 2: Reality / Reply
        m2 = strip_noise(beat.get("rightPill", "")) or "No reply for 14 days."
        d.rounded_rectangle([190, 625 + dy, W - 124, 865 + dy], radius=26, fill=(254, 226, 226, 255))
        d.text((226, 668 + dy), "STATUS", font=load_font(20, True), fill=ACCENT_RED, anchor="lm")
        f2, l2 = fit_wrapped(d, m2, W - 350, (38, 32), max_lines=3, bold=True)
        for i, ln in enumerate(l2):
            d.text((226, 725 + dy + i * 48), ln, font=f2, fill=INK, anchor="lm")

        note = strip_noise(beat.get("bigStat", ""))
        if note:
            d.rounded_rectangle([124, 935 + dy, W - 124, 1045 + dy], radius=22, fill=(15, 23, 42, 245))
            d.text((W // 2, 990 + dy), note, font=load_font(30, True), fill="#FDE68A", anchor="mm")

    elif style == "compare_bars":
        d.text((74, 235 + dy), "SIGNAL VS NOISE", font=load_font(24, True), fill="#5EEAD4", anchor="lm")
        title = strip_noise(beat.get("bigStat", "")) or "What actually gets callbacks"
        ft, tl = fit_wrapped(d, title, W - 148, (54, 46, 40), max_lines=2, bold=True)
        for i, ln in enumerate(tl):
            d.text((74, 305 + dy + i * 64), ln, font=ft, fill=WHITE, anchor="lm")

        # Bar A (Low)
        d.rounded_rectangle([74, 480 + dy, W - 74, 710 + dy], radius=28, fill=card_bg, outline=card_border, width=2)
        d.text((112, 532 + dy), strip_noise(beat.get("leftPill", "")) or "Generic mass applies", font=load_font(28, True), fill=MUTED_DARK, anchor="lm")
        d.rounded_rectangle([112, 586 + dy, W - 112, 628 + dy], radius=21, fill=(255, 255, 255, 22))
        w_a = int((W - 224) * (0.24 * ease_out_cubic(local_t / 0.5)))
        if w_a > 12:
            d.rounded_rectangle([112, 586 + dy, 112 + w_a, 628 + dy], radius=21, fill=ACCENT_RED)
        d.text((112, 666 + dy), "Very low reply rate", font=load_font(23, False), fill="#FCA5A5", anchor="lm")

        # Bar B (High)
        d.rounded_rectangle([74, 760 + dy, W - 74, 1020 + dy], radius=28, fill=card_bg, outline=parse_hex(ACCENT_TEAL, 200), width=3)
        d.text((112, 814 + dy), strip_noise(beat.get("rightPill", "")) or "Targeted outreach + proof", font=load_font(28, True), fill=WHITE, anchor="lm")
        d.rounded_rectangle([112, 874 + dy, W - 112, 918 + dy], radius=22, fill=(255, 255, 255, 22))
        w_b = int((W - 224) * (0.86 * ease_out_cubic(max(0.0, (local_t - 0.15) / 0.55))))
        if w_b > 12:
            d.rounded_rectangle([112, 874 + dy, 112 + w_b, 918 + dy], radius=22, fill=ACCENT_TEAL)
        d.text((112, 962 + dy), "Higher shortlist conversion", font=load_font(24, True), fill="#5EEAD4", anchor="lm")

    elif style == "steps_card" and steps:
        active_i = max(0, min(len(steps) - 1, bi - 1 if bi > 0 else 0))
        d.text((74, 225 + dy), f"STEP {active_i + 1} OF {len(steps)}", font=load_font(24, True), fill=ACCENT_BLUE, anchor="lm")
        top_h = strip_noise(steps[active_i].get("title", "")) or strip_noise(beat.get("bigStat", ""))
        fh, hl = fit_wrapped(d, top_h, W - 148, (54, 46, 40), max_lines=2, bold=True)
        for i, ln in enumerate(hl):
            d.text((74, 292 + dy + i * 64), ln, font=fh, fill=INK, anchor="lm")

        start_y = 450 + dy
        for i, st in enumerate(steps[:5]):
            y0 = start_y + i * 136
            is_cur = (i == active_i)
            bg_c = (37, 99, 235, 24) if is_cur else (255, 255, 255, 235)
            out_c = parse_hex(ACCENT_BLUE, 230) if is_cur else (15, 23, 42, 22)
            d.rounded_rectangle([74, y0, W - 74, y0 + 116], radius=24, fill=bg_c, outline=out_c, width=3 if is_cur else 2)
            d.ellipse([104, y0 + 30, 160, y0 + 86], fill=parse_hex(ACCENT_BLUE if is_cur else "#94A3B8", 255))
            d.text((132, y0 + 58), str(i + 1), font=load_font(28, True), fill=WHITE, anchor="mm")
            t_txt = strip_noise(st.get("title", ""))
            d_txt = strip_noise(st.get("detail", ""))
            d.text((186, y0 + 38), t_txt, font=load_font(31, True), fill=INK, anchor="lm")
            if d_txt:
                d.text((186, y0 + 80), d_txt, font=load_font(23, False), fill=MUTED_LIGHT, anchor="lm")

    else:
        # Hook / Editorial card
        tag = beat.get("cardBadge") or ("THE REAL PROBLEM" if bi == 0 else "KEY TAKEAWAY")
        d.rounded_rectangle([74, 255 + dy, 360, 311 + dy], radius=28, fill=parse_hex(accent_hex, 255))
        d.text((217, 283 + dy), tag, font=load_font(22, True), fill=WHITE, anchor="mm")

        main_txt = (strip_noise(text_hook) if bi == 0 else strip_noise(beat.get("bigStat", ""))) or strip_noise(beat.get("leftPill", ""))
        fm, ml = fit_wrapped(d, main_txt, W - 148, (76, 66, 56, 48), max_lines=4, bold=True)
        my = 460 + dy
        for i, ln in enumerate(ml):
            col = "#FDE68A" if (i == len(ml) - 1 and len(ml) >= 2) else WHITE
            d.text((74, my + i * 94), ln, font=fm, fill=col, anchor="lm")

        sub = strip_noise(beat.get("rightPill", ""))
        if sub:
            d.rounded_rectangle([74, 940 + dy, W - 74, 1075 + dy], radius=26, fill=card_bg, outline=card_border, width=2)
            fs, sl = fit_wrapped(d, sub, W - 150, (32, 28), max_lines=2, bold=False)
            for i, ln in enumerate(sl):
                d.text((112, 988 + dy + i * 44), ln, font=fs, fill=MUTED_DARK, anchor="lm")

    # ---------------- BOTTOM 1-3 WORD SYNCED CAPTIONS (HIGH CONTRAST, ZERO GLARE) ----------------
    chunks = seg.get("chunks") or []
    if chunks:
        active_ci = len(chunks) - 1
        for ci, ch in enumerate(chunks):
            if t_sec <= ch[-1][1] + 0.10:
                active_ci = ci
                break
        active_ch = chunks[active_ci]
        local_wi = 0
        for wi, (s0, _, _) in enumerate(active_ch):
            if t_sec >= s0:
                local_wi = wi
        words = [strip_noise(it[2]) for it in active_ch if strip_noise(it[2])]
        if words:
            d.rounded_rectangle([66, CAP_Y - 68, W - 66, CAP_Y + 68], radius=34, fill=(9, 13, 24, 232))
            f_cap = load_font(54 if len(words) <= 2 else 46, True)
            sp_w = d.textlength(" ", font=f_cap)
            widths = [d.textlength(w, font=f_cap) for w in words]
            tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            if tot_w > W - 190:
                f_cap = load_font(38, True)
                sp_w = d.textlength(" ", font=f_cap)
                widths = [d.textlength(w, font=f_cap) for w in words]
                tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            x = (W - tot_w) / 2
            kw_low = keyword.lower()
            hi_low = beat.get("highlightWord", "").lower()
            for wi, (w, ww) in enumerate(zip(words, widths)):
                norm = re.sub(r"[^a-z0-9]", "", w.lower())
                is_hi = (kw_low and kw_low == norm) or (hi_low and (hi_low == norm or (len(hi_low) >= 4 and hi_low in norm)))
                if wi == local_wi:
                    d.rounded_rectangle([x - 12, CAP_Y - 38, x + ww + 12, CAP_Y + 38], radius=16, fill=(250, 204, 21, 255))
                    d.text((x, CAP_Y), w, font=f_cap, fill=INK, anchor="lm")
                elif is_hi:
                    d.text((x, CAP_Y), w, font=f_cap, fill="#FDE68A", anchor="lm")
                else:
                    d.text((x, CAP_Y), w, font=f_cap, fill=WHITE, anchor="lm")
                x += ww + sp_w

    # Single clean watermark pill at bottom safe zone
    d.text((W // 2, WM_Y_VIDEO), handle, font=load_font(24, True), fill=(255, 255, 255, 130) if dark_mode else (15, 23, 42, 120), anchor="mm")

    # Subtle zoom around center
    if zoom > 1.002:
        zw, zh = int(W / zoom), int(H / zoom)
        zx, zy = (W - zw) // 2, (H - zh) // 2
        canvas = canvas.crop((zx, zy, zx + zw, zy + zh)).resize((W, H), Image.Resampling.BILINEAR)
    return canvas.convert("RGB")


def render_cover_clean(day_num, headline, badge, keyword, series_label, product_title, handle="@skillvault.india"):
    im = Image.new("RGB", (W, H), parse_hex(BG_DARK, 255))
    d = ImageDraw.Draw(im, "RGBA")
    draw_background(d, dark_mode=True, accent_hex=ACCENT_AMBER, t_sec=0.0)

    tp = (strip_noise(badge) or keyword).upper()[:18]
    d.rounded_rectangle([320, 280, W - 320, 344], radius=32, fill=(217, 119, 6, 255))
    d.text((W // 2, 312), tp, font=load_font(28, True), fill=WHITE, anchor="mm")

    hl = (strip_noise(headline) or product_title).upper()
    fh, lines = fit_wrapped(d, hl, W - 130, (92, 76, 62), max_lines=3, bold=True)
    hy = 485
    for i, ln in enumerate(lines):
        d.text((W // 2, hy + i * 98), ln, font=fh, fill="#FDE68A" if i == len(lines) - 1 else WHITE, anchor="mm")

    d.rounded_rectangle([160, 745, W - 160, 815], radius=35, fill=(22, 34, 56, 240), outline=(255, 255, 255, 36), width=2)
    d.text((W // 2, 780), f"DAY {day_num}/100  \u2022  {clean_goal_label(series_label)}", font=load_font(25, True), fill="#CBD5E1", anchor="mm")

    d.rounded_rectangle([118, 1345, W - 118, 1475], radius=38, fill=(250, 204, 21, 255))
    d.text((W // 2, 1410), f'COMMENT "{keyword}"', font=load_font(54, True), fill=INK, anchor="mm")
    d.text((W // 2, WM_Y_COVER), handle, font=load_font(25, True), fill=(255, 255, 255, 145), anchor="mm")

    os.makedirs("output", exist_ok=True)
    im.save("output/cover.jpg", "JPEG", quality=93)


def render_video_clean(timeline, total_sec, wav_path, day_num, series_label, keyword, template_id, diff_card, steps, text_hook, product_title, cover_headline, cover_badge, handle):
    render_cover_clean(day_num, cover_headline, cover_badge, keyword, series_label, product_title, handle)
    total_frames = max(FPS * 4, int(total_sec * FPS))
    print(f"[CLEAN-UI] Rendering {total_frames} frames @ {FPS}fps ({W}x{H}, no WebGL/bloom)")

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-", "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "20",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", "-shortest", "output/reel.mp4",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_file,
    )

    t_idx = 0
    t0 = time.time()
    try:
        for f_idx in range(total_frames):
            t_sec = f_idx / float(FPS)
            while t_idx < len(timeline) - 1 and t_sec >= timeline[t_idx]["end_s"]:
                t_idx += 1
            seg = timeline[t_idx]
            local_t = max(0.0, t_sec - seg["start_s"])
            prog = f_idx / float(max(1, total_frames - 1))
            frame = render_story_frame(
                seg, local_t, t_sec, day_num, series_label, keyword, prog,
                template_id, diff_card, steps, text_hook, len(timeline), product_title, handle,
            )
            proc.stdin.write(frame.tobytes())
            if f_idx % 120 == 0 or f_idx == total_frames - 1:
                print(f"[CLEAN-UI] Frame {f_idx + 1}/{total_frames} ({time.time() - t0:.1f}s)")
    finally:
        proc.stdin.close()
        rc = proc.wait()
        log_file.close()

    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            raise RuntimeError(f"FFmpeg failed ({rc}):\n{lf.read()[-1200:]}")
    return total_frames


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

    beats = [normalize_beat(b, i, len(raw_beats), diff_card, template_id, steps) for i, b in enumerate(raw_beats)]
    validate_payload(data, beats)

    day_num = int(data.get("challengeDay") or data.get("dayNumber") or compute_default_day())
    voice = data.get("voiceId") or "en-IN-PrabhatNeural"
    series_label = clean_goal_label(data.get("series_bar") or data.get("challengeGoal") or "100 DEV PLAYBOOKS")
    text_hook = strip_noise(data.get("textHook") or data.get("hook") or beats[0].get("narration", ""))
    cover_headline = data.get("cover_headline") or data.get("coverHeadline") or text_hook or product_title
    cover_badge = data.get("cover_badge") or keyword
    handle = data.get("watermark") or "@skillvault.india"
    fallback_script = clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or text_hook)

    wav_path, total_sec, timeline, voice_used = await build_master_audio(beats, fallback_script, voice)
    total_frames = render_video_clean(
        timeline, total_sec, wav_path, day_num, series_label, keyword,
        template_id, diff_card, steps, text_hook, product_title, cover_headline, cover_badge, handle,
    )

    report = {
        "renderer": "SkillVault Clean Editorial UI Cards (no WebGL/bloom)",
        "template_id": template_id,
        "voice_used": voice_used,
        "duration_sec": round(total_sec, 2),
        "frames": total_frames,
        "output_res": f"{W}x{H}",
        "styles_used": [b["cardStyle"] for b in beats],
        "render_elapsed_sec": round(time.time() - t0, 1),
    }
    with open("output/render_report.json", "w", encoding="utf-8") as rf:
        json.dump(report, rf, indent=2)
    print(f"[RENDER] Complete: {json.dumps(report)}")


if __name__ == "__main__":
    asyncio.run(main())
