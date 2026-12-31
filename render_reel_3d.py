import asyncio
import base64
from datetime import datetime, timedelta, timezone
import functools
import http.server
import inspect
import io
import json
import math
import os
import random
import re
import socketserver
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFont

# ---------------- OUTPUT & RENDER CONSTANTS ----------------
W, H = 1080, 1920
GL_W = int(os.environ.get("GL_WIDTH", "720"))
GL_H = int(os.environ.get("GL_HEIGHT", "1280"))
FPS = int(os.environ.get("REEL_FPS", "24"))
SR = 24000
CAP_Y = 1365
WM_Y_VIDEO = 1580
WM_Y_COVER = 1545

INK = "#070B14"
WHITE = "#F8FAFC"
GOLD = "#FACC15"
EMERALD = "#10B981"
EMERALD_SOFT = "#34D399"
ORANGE = "#FF6B35"
CORAL = "#EF4444"
CYAN = "#22D3EE"
INDIGO = "#818CF8"

MOOD_ACCENTS = {
    "crimson_storm": CORAL,
    "cyber_teal": CYAN,
    "gold_breakthrough": GOLD,
    "royal_indigo": INDIGO,
    "emerald_victory": EMERALD_SOFT,
}

ARCHETYPES = (
    "storm_rejection",
    "scale_compare",
    "vault_breakthrough",
    "city_climb",
    "server_flow",
    "blueprint_monolith",
    "cta_beacon",
)

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]
FONT_BOLD = next((p for p in FONT_BOLD_CANDIDATES if os.path.exists(p)), FONT_BOLD_CANDIDATES[0])
_FONT_CACHE = {}


def load_font(size):
    sz = int(size)
    if sz not in _FONT_CACHE:
        try:
            _FONT_CACHE[sz] = ImageFont.truetype(FONT_BOLD, sz)
        except Exception:
            _FONT_CACHE[sz] = ImageFont.load_default()
    return _FONT_CACHE[sz]


_FTEST = load_font(32)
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
    return (34, 211, 238, alpha)


def ease_out_cubic(u):
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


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


def fit_wrapped(draw, text, max_w, sizes, max_lines=2):
    clean_t = clean_en(text) or " "
    total_words = len(clean_t.split())
    for sz in sizes:
        f = load_font(sz)
        lines = wrap_px(draw, clean_t, f, max_w, max_lines=max_lines)
        shown = " ".join(lines).replace("...", "").split()
        if len(lines) <= max_lines and len(shown) >= total_words and all(draw.textlength(ln, font=f) <= max_w for ln in lines):
            return f, lines
    f_min = load_font(sizes[-1])
    return f_min, wrap_px(draw, clean_t, f_min, max_w, max_lines=max_lines)


def clean_goal_label(goal_raw):
    g = clean_en(goal_raw)
    g = re.sub(r"(?i)^day\s*\d+\s*[-\u2013:|/\u2022]*\s*", "", g).strip()
    g = re.sub(r"(?i)\bDAY\s*\d+/\d+\b", "", g).strip(" \u2022-|:")
    if not g or "1.5l" in g.lower() or "ebook" in g.lower():
        return "100 DEV PLAYBOOKS"
    return g[:22].upper()


# ---------------- BEAT CHOREOGRAPHY: MAP STORY -> 3D ARCHETYPE & MOOD ----------------

def pick_scene_for_beat(beat, idx, total_beats, template_id, product_title):
    explicit_sp = str(beat.get("scene_archetype") or beat.get("archetype") or "").lower().strip()
    explicit_mood = str(beat.get("visual_mood") or beat.get("mood") or "").lower().strip()
    role = str(beat.get("role") or "").upper().strip()
    ctype = str(beat.get("cardType") or "").lower().strip()
    title_l = product_title.lower()
    is_tech_sys = any(k in title_l for k in ("hld", "lld", "machine", "rag", "genai", "system", "shader", "3d", "webgl", "pipeline"))

    if idx == total_beats - 1 or ctype == "cta_gift":
        return explicit_sp if explicit_sp in ARCHETYPES else "cta_beacon", explicit_mood if explicit_mood in MOOD_ACCENTS else "gold_breakthrough"

    if explicit_sp in ARCHETYPES and explicit_mood in MOOD_ACCENTS:
        return explicit_sp, explicit_mood

    if template_id == "template_c_diff":
        if idx == 0:
            return "storm_rejection", "crimson_storm"
        if idx == 1:
            return "scale_compare", "emerald_victory"
        return "vault_breakthrough", "gold_breakthrough"

    if template_id == "template_b_blueprint":
        if idx == 0:
            return ("server_flow" if is_tech_sys else "city_climb"), "royal_indigo"
        return "blueprint_monolith", ("cyber_teal" if idx % 2 == 1 else "royal_indigo")

    # Template A: cinematic story arc (Storm -> Twist -> Climb -> System -> Breakthrough -> CTA)
    if idx == 0 or role == "HOOK":
        return ("storm_rejection" if any(w in str(beat.get("narration", "")).lower() for w in ("reject", "zero", "0 ", "stuck", "ghost", "fail", "never", "stop", "mistake")) else "city_climb"), ("crimson_storm" if idx == 0 and ctype in ("red_pills", "chat_fail") else "cyber_teal")
    if role in ("MISTAKE", "TRAP", "PROBLEM") or ctype in ("red_pills", "chat_fail"):
        return "storm_rejection", "crimson_storm"
    if role in ("ANALOGY", "COMPARE") or ctype in ("diagram_meter", "vs_split", "doc_teardown"):
        return "scale_compare", "cyber_teal"
    if role in ("TWIST", "MINDSET") or ctype == "secret_punch":
        return "vault_breakthrough", "gold_breakthrough"
    if is_tech_sys:
        return "server_flow", "royal_indigo"
    return "city_climb", "emerald_victory"


def normalize_beat(raw_b, idx, total_beats, diff_card, template_id, product_title):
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
    b["bigStat"] = strip_noise(b.get("bigStat") or b.get("card_title") or b.get("title") or (lines[0] if lines else (clauses[0][:36] if clauses else spoken[:36])))
    b["leftPill"] = strip_noise(b.get("leftPill") or b.get("left_text") or b.get("before_text") or (lines[0] if lines else (clauses[0] if clauses else "")))
    b["rightPill"] = strip_noise(b.get("rightPill") or b.get("right_text") or b.get("after_text") or (lines[1] if len(lines) >= 2 else (clauses[1] if len(clauses) >= 2 else "")))
    b["cardBadge"] = strip_noise(b.get("cardBadge") or role)[:20].upper()
    b["cardType"] = str(b.get("cardType") or b.get("visual_tag") or "").lower().strip()

    if isinstance(diff_card, dict) and template_id == "template_c_diff":
        if not b["leftPill"]:
            b["leftPill"] = strip_noise(diff_card.get("before_text", ""))
        if not b["rightPill"]:
            b["rightPill"] = strip_noise(diff_card.get("after_text", ""))

    sp, mood = pick_scene_for_beat(b, idx, total_beats, template_id, product_title)
    b["archetype"] = sp
    b["mood"] = mood
    return b


def validate_payload(data, beats):
    blob = json.dumps(data, ensure_ascii=False)
    if "{{" in blob or "}}" in blob:
        raise ValueError("Blocked raw n8n expression ('{{' or '}}') inside REEL_PAYLOAD.")
    if not any(b.get("narration") for b in beats) and not clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or ""):
        raise ValueError("Zero speakable narration found in REEL_PAYLOAD.")


# ---------------- AUDIO: CONSISTENT VOICE + CINEMATIC SFX BED ----------------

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

    # TTS_ENGINE: 'auto' (Gemini -> Edge fallback), 'edge' (locked brand voice, zero drift!), 'gemini'
    engine_pref = os.environ.get("TTS_ENGINE", "auto").strip().lower()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if engine_pref in ("auto", "gemini") and api_key:
        tts_model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip() or "gemini-3.8-flash-tts"
        tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip() or "Puck"
        tts_lang = os.environ.get("GEMINI_TTS_LANG", "en-IN").strip()
        tts_style = os.environ.get("GEMINI_TTS_STYLE", "crisp, dramatic, confident Indian tech storyteller speaking with energy").strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{tts_model}:generateContent"

        for attempt in range(3):
            part_obj = {"text": clean_input}
            speech_cfg = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": tts_voice}}}
            if attempt == 0:
                if tts_style:
                    part_obj["speechMetadata"] = {"style": tts_style}
                if tts_lang:
                    speech_cfg["languageCode"] = tts_lang
            payload = {
                "contents": [{"parts": [part_obj]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech_cfg},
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
                    raise RuntimeError("No inlineData audio in Gemini response")
                audio_bytes = base64.b64decode(inline["data"])
                mime = str(inline.get("mimeType", "")).lower()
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
                    raise RuntimeError(proc.stderr[-400:])
                if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                    print(f"[TTS] SUCCESS {tts_model}:{tts_voice} (riff={is_riff})")
                    return [], f"{tts_model}:{tts_voice}"
            except urllib.error.HTTPError as e:
                print(f"[TTS] Gemini attempt {attempt + 1} HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')[:260]}")
            except Exception as e:
                print(f"[TTS] Gemini attempt {attempt + 1} error: {repr(e)}")
            await asyncio.sleep(2.0)

        if engine_pref == "gemini":
            raise RuntimeError("TTS_ENGINE=gemini failed after 3 attempts.")

    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": "+12%", "pitch": "+0Hz", "volume": "+0%"}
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
        await asyncio.sleep(2.0)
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
    win = int(SR * 0.04)
    rms_curve = [
        (p / float(SR), math.sqrt(sum(s * s for s in voice_samples[p:p + win]) / max(1, len(voice_samples[p:p + win]))))
        for p in range(0, len(voice_samples), win)
    ]
    min_step = min(0.9, (speech_dur / max(1, n)) * 0.55)
    splits, prev, cum = [], 0.0, 0.0
    for i in range(n - 1):
        cum += lengths[i]
        tgt = speech_dur * (cum / tot)
        lo, hi = max(prev + min_step, tgt - 1.4), min(speech_dur - (n - 1 - i) * min_step, tgt + 1.4)
        cands = [x for x in rms_curve if lo <= x[0] <= hi]
        sp = min(cands, key=lambda x: x[1])[0] if cands else max(prev + min_step, tgt)
        splits.append(sp)
        prev = sp
    wins, cur = [], 0.0
    for sp in splits:
        wins.append((cur, sp))
        cur = sp
    wins.append((cur, speech_dur))
    return wins


def build_cinema_bed():
    """Atmospheric cyberpunk/founder pulse bed (sub drone + warm chord pad + clock tick momentum)."""
    loop_sec = 8.0
    loop_n = int(SR * loop_sec)
    chords = [
        (65.41, 130.81, 155.56, 196.00, 233.08),  # Cm7
        (51.91, 103.83, 155.56, 196.00, 246.94),  # Abmaj7
        (58.27, 116.54, 174.61, 207.65, 233.08),  # Bb
        (49.00, 98.00, 146.83, 196.00, 233.08),   # Gm7
    ]
    buf = [0.0] * loop_n
    chord_n = loop_n // 4
    for ci, freqs in enumerate(chords):
        st = ci * chord_n
        sub_f, pads = freqs[0], freqs[1:]
        for i in range(chord_n):
            u = i / float(chord_n)
            t = i / float(SR)
            edge = min(1.0, u / 0.08) * min(1.0, (1.0 - u) / 0.08)
            beat = 0.65 + 0.35 * math.exp(-(t % 0.5) * 7.5)
            sub = math.sin(2.0 * math.pi * sub_f * t) * 0.28 * edge * beat
            pad = sum(math.sin(2.0 * math.pi * pf * t) * 0.055 for pf in pads) * edge
            tick = math.sin(2.0 * math.pi * pads[int(t / 0.25) % len(pads)] * t) * math.exp(-(t % 0.25) * 14.0) * 0.045
            buf[st + i] = sub + pad + tick
    return buf


def synth_sfx(kind):
    samples = []
    rng_s = random.Random(hash(kind) & 0xFFFF)

    def add_tone(freq_fn, dur, vol=0.14):
        n = int(SR * dur)
        phase = 0.0
        for i in range(n):
            t = i / float(SR)
            env = math.sin(math.pi * min(1.0, t / dur)) ** 0.75
            phase += 2.0 * math.pi * freq_fn(t, dur) / SR
            samples.append(math.sin(phase) * env * vol)

    if kind == "bass_drop":
        add_tone(lambda t, d: 118.0 * (0.28 ** (t / d)), 0.42, vol=0.28)
    elif kind == "storm_hit":
        n = int(SR * 0.45)
        for i in range(n):
            t = i / float(SR)
            env = math.exp(-t * 5.2)
            boom = math.sin(2 * math.pi * (88 * math.exp(-t * 3.0)) * t) * 0.24
            hiss = (rng_s.uniform(-1, 1)) * 0.06 * math.exp(-t * 8.0)
            samples.append((boom + hiss) * env)
    elif kind == "whoosh":
        n = int(SR * 0.26)
        lp = 0.0
        for i in range(n):
            t = i / float(SR)
            env = math.sin(math.pi * (t / 0.26)) ** 1.1
            lp = lp * 0.85 + rng_s.uniform(-1, 1) * 0.15
            samples.append(lp * env * 0.34)
    elif kind == "chime":
        for idx, base in enumerate([523.25, 659.25, 783.99, 1046.5]):
            off = int(idx * 0.055 * SR)
            tn = int(0.28 * SR)
            while len(samples) < off + tn:
                samples.append(0.0)
            for i in range(tn):
                t = i / float(SR)
                samples[off + i] += math.sin(2 * math.pi * base * t) * math.exp(-t * 8.5) * 0.10
    else:
        add_tone(lambda t, d: 520 + 280 * (t / d), 0.07, vol=0.10)
    return samples


def build_caption_timings(en_text, start_s, dur_s):
    words = [w for w in strip_noise(en_text).split(" ") if w]
    if not words or dur_s <= 0.1:
        return []
    weights = [max(2.2, len(w) * 0.88) + (2.2 if w.endswith((".", "?", "!")) else (1.1 if w.endswith((",", ";", ":")) else 0.0)) for w in words]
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
        if item[2].endswith((".", "?", "!", "\u2014")) and cur:
            chunks.append(cur)
            cur = []
        elif (item[2].endswith((",", ";", ":")) and len(cur) >= 2) or len(cur) >= max_words:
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

    fade_tail = min(len(voice_samples), int(SR * 0.05))
    for i in range(fade_tail):
        idx = len(voice_samples) - fade_tail + i
        voice_samples[idx] = int(voice_samples[idx] * (1.0 - i / float(fade_tail)))

    beat_windows = align_beats_to_audio([p or " " for p in tts_parts], boundaries, voice_samples)
    tail_n = int(SR * 0.55)  # Tight seamless loop ending!
    total_n = len(voice_samples) + tail_n
    total_sec = total_n / float(SR)

    bed = build_cinema_bed()
    bed_n = len(bed)
    mixed = [0.0] * total_n
    duck_env = 0.0
    block = 240
    fade_in_n, fade_out_n = int(SR * 0.35), int(SR * 0.55)
    for i in range(0, total_n, block):
        end = min(total_n, i + block)
        vc = voice_samples[i:end] if i < len(voice_samples) else []
        rms = math.sqrt(sum(s * s for s in vc) / max(1, len(vc))) / 32767.0 if vc else 0.0
        duck_env = duck_env * 0.88 + rms * 0.12
        gain = 0.19 if duck_env < 0.025 else max(0.07, 0.17 - duck_env * 0.65)
        for k in range(i, end):
            v = voice_samples[k] if k < len(voice_samples) else 0
            fi = min(1.0, k / float(fade_in_n)) if k < fade_in_n else 1.0
            fo = min(1.0, (total_n - k) / float(fade_out_n)) if k > total_n - fade_out_n else 1.0
            mixed[k] = v + bed[k % bed_n] * gain * fi * fo * 32767.0

    wb = [b for b in boundaries if b[0] == "WordBoundary"]
    timeline = []
    for idx, (beat, (s0, s1)) in enumerate(zip(beats, beat_windows)):
        end_s = total_sec if idx == len(beats) - 1 else s1
        sp = beat.get("archetype", "")
        sfx_kind = "storm_hit" if sp == "storm_rejection" else ("bass_drop" if idx == 0 else ("chime" if sp in ("vault_breakthrough", "cta_beacon") else "whoosh"))
        sfx_arr = synth_sfx(sfx_kind)
        pos0 = max(0, int((s0 - (0.0 if idx == 0 else 0.07)) * SR))
        for j, sv in enumerate(sfx_arr):
            if pos0 + j < total_n:
                mixed[pos0 + j] += sv * 32767.0 * 0.34

        seg_words = [(b[1], b[2], b[3]) for b in wb if b[1] >= s0 - 0.06 and b[1] < s1 + 0.02] if wb else []
        cap_timings = seg_words if len(seg_words) >= 2 else build_caption_timings(beat.get("captionEn", ""), s0, max(0.4, s1 - s0))
        timeline.append({"beat": beat, "beat_index": idx, "start_s": s0, "end_s": end_s, "dur_s": max(0.4, end_s - s0), "chunks": chunk_punchy(cap_timings, 3)})

    raw_wav, master_wav = "mix_raw.wav", "full_audio.wav"
    write_wav_samples(raw_wav, mixed)
    af = (
        "highpass=f=80,equalizer=f=210:t=q:w=1.2:g=2.4,equalizer=f=3300:t=q:w=1.4:g=2.2,"
        "acompressor=threshold=-18dB:ratio=2.9:attack=10:release=140:makeup=2,"
        "loudnorm=I=-14:TP=-1.5:LRA=9"
    )
    subprocess.run(["ffmpeg", "-y", "-i", raw_wav, "-af", af, "-ar", str(SR), "-ac", "1", master_wav], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    final_sec = len(read_wav_samples(master_wav)) / float(SR)
    return master_wav, final_sec, timeline, voice_used


# ---------------- RAZOR-SHARP 1080x1920 OVERLAYS (COMPOSITED AFTER 3D BLOOM/BLUR!) ----------------

_SCRIM_TOP = None
_SCRIM_BOT = None


def get_scrims():
    global _SCRIM_TOP, _SCRIM_BOT
    if _SCRIM_TOP is None:
        _SCRIM_TOP = Image.new("RGBA", (W, 560), (0, 0, 0, 0))
        dt = ImageDraw.Draw(_SCRIM_TOP)
        for y in range(560):
            a = int(168 * ((1.0 - y / 560.0) ** 1.45))
            dt.line([(0, y), (W, y)], fill=(4, 7, 15, a))

        _SCRIM_BOT = Image.new("RGBA", (W, 660), (0, 0, 0, 0))
        db = ImageDraw.Draw(_SCRIM_BOT)
        for y in range(660):
            a = int(192 * ((y / 660.0) ** 1.35))
            db.line([(0, y), (W, y)], fill=(4, 7, 15, a))
    return _SCRIM_TOP, _SCRIM_BOT


def draw_shadow_text(d, xy, text, font, fill=WHITE, anchor="mm", shadow_off=(0, 5), shadow_a=210):
    d.text((xy[0] + shadow_off[0], xy[1] + shadow_off[1]), text, font=font, fill=(2, 5, 12, shadow_a), anchor=anchor)
    d.text(xy, text, font=font, fill=fill, anchor=anchor)


def composite_hud_and_story(frame_rgb, seg, local_t, t_sec, day_num, series_label, keyword, progress_pct, template_id, diff_card, steps, text_hook, total_beats, handle="@skillvault.india"):
    base = frame_rgb.convert("RGBA")
    top_s, bot_s = get_scrims()
    base.alpha_composite(top_s, (0, 0))
    base.alpha_composite(bot_s, (0, H - 660))

    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    beat = seg["beat"]
    bi = int(seg["beat_index"])
    accent_hex = MOOD_ACCENTS.get(beat.get("mood", "cyber_teal"), CYAN)
    accent_rgba = parse_hex(accent_hex, 255)

    # Ultra-slim cinema top HUD (leaves maximum breathing room for 3D scene!)
    f_hud = load_font(23)
    d.rounded_rectangle([42, 62, W - 42, 118], radius=28, fill=(6, 10, 20, 168), outline=(255, 255, 255, 45), width=2)
    d.text((70, 90), f"DAY {day_num}/100", font=f_hud, fill=GOLD, anchor="lm")
    bar_x0, bar_x1 = 250, 646
    d.rounded_rectangle([bar_x0, 84, bar_x1, 96], radius=6, fill=(255, 255, 255, 42))
    if template_id == "template_b_blueprint" and len(steps) >= 2:
        step_now = max(0, min(len(steps) - 1, bi - 1 if bi > 0 else 0))
        gap = (bar_x1 - bar_x0) / max(1, len(steps) - 1)
        for i in range(len(steps)):
            cx = int(bar_x0 + i * gap)
            c_fill = accent_rgba if i == step_now else (parse_hex(EMERALD, 255) if i < step_now else (30, 41, 59, 230))
            d.ellipse([cx - 14, 76, cx + 14, 104], fill=c_fill, outline=WHITE if i == step_now else (148, 163, 184, 90), width=2)
            d.text((cx, 90), str(i + 1), font=load_font(16), fill=INK if i <= step_now else WHITE, anchor="mm")
    else:
        fw = max(bar_x0 + 14, bar_x0 + int((bar_x1 - bar_x0) * max(0.03, min(1.0, progress_pct))))
        d.rounded_rectangle([bar_x0, 84, fw, 96], radius=6, fill=accent_rgba)
    lbl = clean_goal_label(series_label)
    d.text((W - 68, 90), lbl, font=load_font(21), fill=WHITE, anchor="rm")

    # Crisp spring slide-in for story copy
    anim = ease_out_cubic(local_t / 0.28)
    dy_in = int((1.0 - anim) * 32)
    is_cta = (bi == total_beats - 1) or (str(beat.get("cardType", "")).lower() == "cta_gift")

    # ---------------- UPPER-THIRD STORY TYPOGRAPHY (NO BULKY FULL-WIDTH BOXES!) ----------------
    if is_cta:
        # Clean floating portal CTA above the glowing 3D beacon
        f_tag = load_font(24)
        d.rounded_rectangle([W // 2 - 145, 220 + dy_in, W // 2 + 145, 268 + dy_in], radius=24, fill=GOLD)
        d.text((W // 2, 244 + dy_in), "GET THE PLAYBOOK", font=f_tag, fill=INK, anchor="mm")
        cta_txt = f'COMMENT "{keyword}"'
        f_cta, cta_lines = fit_wrapped(d, cta_txt, W - 130, (88, 76, 64, 52), max_lines=1)
        d.rounded_rectangle([72, 294 + dy_in, W - 72, 434 + dy_in], radius=34, fill=(7, 11, 20, 212), outline=GOLD, width=5)
        draw_shadow_text(d, (W // 2, 364 + dy_in), cta_lines[0], f_cta, fill=GOLD, anchor="mm")
        d.text((W // 2, 480 + dy_in), "Exact Topmate link drops straight into your DM", font=load_font(28), fill=EMERALD_SOFT, anchor="mm")
    elif template_id == "template_c_diff" and isinstance(diff_card, dict) and (diff_card.get("before_text") or diff_card.get("after_text")):
        # Compact translucent glassmorphic Before / After strips in upper-third so 3D monolith shines beneath!
        top_b = strip_noise(diff_card.get("top_badge", "")) or "BEFORE \u2192 AFTER"
        f_tb, tb_l = fit_wrapped(d, top_b.upper(), W - 190, (34, 29, 25), max_lines=1)
        bw = min(W - 110, d.textlength(tb_l[0], font=f_tb) + 72)
        d.rounded_rectangle([W // 2 - bw / 2, 162, W // 2 + bw / 2, 222], radius=30, fill=GOLD)
        d.text((W // 2, 192), tb_l[0], font=f_tb, fill=INK, anchor="mm")

        b_txt = strip_noise(diff_card.get("before_text", "")) or beat.get("leftPill", "")
        a_txt = strip_noise(diff_card.get("after_text", "")) or beat.get("rightPill", "")
        if bi == 0:
            d.rounded_rectangle([54, 258 + dy_in, W - 54, 444 + dy_in], radius=26, fill=(52, 10, 18, 205), outline=CORAL, width=4)
            d.text((88, 292 + dy_in), "\u2715  REJECTED", font=load_font(23), fill="#FCA5A5", anchor="lm")
            fb, bl = fit_wrapped(d, b_txt, W - 170, (42, 36, 31), max_lines=2)
            for li, ln in enumerate(bl):
                d.text((88, 344 + dy_in + li * 48), ln, font=fb, fill=WHITE, anchor="lm")
        else:
            # Compact red strike pill + glowing emerald winner card
            d.rounded_rectangle([54, 248, W - 54, 336], radius=22, fill=(40, 10, 16, 178), outline=(239, 68, 68, 170), width=2)
            fb_s, bl_s = fit_wrapped(d, b_txt, W - 180, (28, 24, 21), max_lines=1)
            d.text((88, 292), bl_s[0], font=fb_s, fill="#FCA5A5", anchor="lm")
            lw_s = d.textlength(bl_s[0], font=fb_s)
            d.line([(88, 292), (88 + lw_s, 292)], fill=CORAL, width=4)

            d.rounded_rectangle([54, 358 + dy_in, W - 54, 548 + dy_in], radius=28, fill=(5, 42, 31, 212), outline=EMERALD, width=5)
            d.text((88, 392 + dy_in), "\u2713  WINNING MOVE", font=load_font(23), fill=EMERALD_SOFT, anchor="lm")
            fa, al = fit_wrapped(d, a_txt, W - 170, (42, 36, 31), max_lines=2)
            for li, ln in enumerate(al):
                d.text((88, 444 + dy_in + li * 48), ln, font=fa, fill="#ECFDF5", anchor="lm")
    elif template_id == "template_b_blueprint" and bi >= 1 and steps:
        s_idx = max(0, min(len(steps) - 1, bi - 1))
        st = steps[s_idx]
        s_title = strip_noise(st.get("title", f"Step {s_idx + 1}")).upper()
        s_det = strip_noise(st.get("detail", ""))
        d.rounded_rectangle([58, 174 + dy_in, 286, 224 + dy_in], radius=25, fill=accent_rgba)
        d.text((172, 199 + dy_in), f"STEP {s_idx + 1} / {len(steps)}", font=load_font(24), fill=INK, anchor="mm")
        if s_idx == 2:
            d.rounded_rectangle([W - 392, 174 + dy_in, W - 58, 224 + dy_in], radius=25, fill=GOLD)
            d.text((W - 225, 199 + dy_in), "MOST DEVS MISS THIS", font=load_font(21), fill=INK, anchor="mm")
        ft, tl = fit_wrapped(d, s_title, W - 120, (70, 58, 48), max_lines=2)
        ty = 286 + dy_in
        for ln in tl:
            draw_shadow_text(d, (58, ty), ln, ft, fill=WHITE, anchor="lm")
            ty += 76
        if s_det:
            fd, dl = fit_wrapped(d, s_det, W - 120, (34, 29, 26), max_lines=2)
            for li, ln in enumerate(dl):
                draw_shadow_text(d, (58, ty + 8 + li * 42), ln, fd, fill="#E2E8F0", anchor="lm")
    else:
        # Cinematic editorial headline floating cleanly over the 3D scene!
        badge = strip_noise(beat.get("cardBadge") or beat.get("role") or "INSIGHT").upper()[:20]
        f_b = load_font(23)
        bw = d.textlength(badge, font=f_b) + 46
        d.rounded_rectangle([W // 2 - bw / 2, 168 + dy_in, W // 2 + bw / 2, 218 + dy_in], radius=25, fill=accent_rgba)
        d.text((W // 2, 193 + dy_in), badge, font=f_b, fill=INK, anchor="mm")

        headline = (strip_noise(text_hook) if bi == 0 else strip_noise(beat.get("bigStat", ""))) or strip_noise(beat.get("leftPill", ""))
        f_h, h_lines = fit_wrapped(d, headline.upper(), W - 116, (78, 66, 54, 46), max_lines=3)
        step_y = 82 if len(h_lines) <= 2 else 66
        hy = 326 + dy_in - ((len(h_lines) - 1) * step_y) / 2
        for i, ln in enumerate(h_lines):
            col = GOLD if (i == len(h_lines) - 1 and len(h_lines) >= 2) else WHITE
            draw_shadow_text(d, (W // 2, hy + i * step_y), ln, f_h, fill=col, anchor="mm", shadow_off=(0, 6))

        sub = strip_noise(beat.get("rightPill", "")) if bi > 0 else ""
        if sub and len(sub.split()) <= 9:
            f_sub, sl = fit_wrapped(d, sub, W - 160, (30, 26), max_lines=1)
            sw = min(W - 100, d.textlength(sl[0], font=f_sub) + 54)
            py = int(hy + (len(h_lines) - 1) * step_y + 74)
            d.rounded_rectangle([W // 2 - sw / 2, py, W // 2 + sw / 2, py + 52], radius=26, fill=(7, 11, 20, 192), outline=accent_rgba, width=2)
            d.text((W // 2, py + 26), sl[0], font=f_sub, fill=WHITE, anchor="mm")

    # ---------------- KINETIC 1-3 WORD SYNCED CAPTIONS ----------------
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
            f_cap = load_font(58 if len(words) <= 2 else 50)
            sp_w = d.textlength(" ", font=f_cap)
            widths = [d.textlength(w, font=f_cap) for w in words]
            tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            if tot_w > W - 150:
                f_cap = load_font(42)
                sp_w = d.textlength(" ", font=f_cap)
                widths = [d.textlength(w, font=f_cap) for w in words]
                tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            x = (W - tot_w) / 2
            y = CAP_Y + 44
            kw_low = keyword.lower()
            hi_low = beat.get("highlightWord", "").lower()
            for wi, (w, ww) in enumerate(zip(words, widths)):
                norm = re.sub(r"[^a-z0-9]", "", w.lower())
                is_hi = (kw_low and kw_low == norm) or (hi_low and (hi_low == norm or (len(hi_low) >= 4 and hi_low in norm)))
                if wi == local_wi:
                    pill_c = parse_hex(GOLD if is_hi else accent_hex, 255)
                    d.rounded_rectangle([x - 13, y - 38, x + ww + 13, y + 38], radius=16, fill=pill_c)
                    d.text((x, y), w, font=f_cap, fill=INK, anchor="lm")
                elif is_hi:
                    draw_shadow_text(d, (x, y), w, f_cap, fill=GOLD, anchor="lm")
                else:
                    draw_shadow_text(d, (x, y), w, f_cap, fill=WHITE, anchor="lm")
                x += ww + sp_w

    # Locked subtle watermark (zero collision with captions or IG bottom UI)
    f_wm = load_font(23)
    tw = d.textlength(handle, font=f_wm)
    d.rounded_rectangle([W // 2 - tw / 2 - 20, WM_Y_VIDEO - 18, W // 2 + tw / 2 + 20, WM_Y_VIDEO + 18], radius=18, fill=(5, 8, 16, 108))
    d.text((W // 2, WM_Y_VIDEO), handle, font=f_wm, fill=(248, 250, 252, 138), anchor="mm")

    base.alpha_composite(ov)
    return base.convert("RGB")


def composite_cover_3d(gl_rgb, day_num, headline, badge, keyword, series_label, mood, handle="@skillvault.india"):
    """True 3D hero cover framed strictly inside Instagram's 3:4 profile grid crop (y=240..1680)."""
    base = gl_rgb.convert("RGBA")
    top_s, bot_s = get_scrims()
    base.alpha_composite(top_s, (0, 0))
    base.alpha_composite(bot_s, (0, H - 660))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    accent = parse_hex(MOOD_ACCENTS.get(mood, ORANGE), 255)

    # Top badge (inside y>=256 safe crop)
    tp = (strip_noise(badge) or keyword).upper()[:18]
    f_tp = load_font(32)
    tw = d.textlength(tp, font=f_tp)
    d.rounded_rectangle([W // 2 - tw / 2 - 40, 272, W // 2 + tw / 2 + 40, 334], radius=31, fill=accent)
    d.text((W // 2, 303), tp, font=f_tp, fill=INK, anchor="mm")

    # Giant 2-4 word thumbnail-stopping headline
    hl = (strip_noise(headline) or "STOP GUESSING").upper()
    f_h, lines = fit_wrapped(d, hl, W - 120, (104, 88, 74, 62), max_lines=3)
    step_y = 104 if len(lines) <= 2 else 84
    hy = 486 - ((len(lines) - 1) * step_y) / 2
    for i, ln in enumerate(lines):
        col = GOLD if i == len(lines) - 1 else WHITE
        draw_shadow_text(d, (W // 2, hy + i * step_y), ln, f_h, fill=col, anchor="mm", shadow_off=(0, 8))

    # Compact day chip
    dc = f"DAY {day_num}/100  \u2022  {clean_goal_label(series_label)}"
    d.rounded_rectangle([196, 650, W - 196, 706], radius=28, fill=(6, 10, 20, 210), outline=accent, width=3)
    d.text((W // 2, 678), dc, font=load_font(24), fill=WHITE, anchor="mm")

    # Bottom CTA pill (inside y<=1640 safe crop)
    cta = f'COMMENT "{keyword}"'
    f_c, cl = fit_wrapped(d, cta, W - 220, (54, 46, 38), max_lines=1)
    d.rounded_rectangle([118, 1372, W - 118, 1482], radius=36, fill=(7, 11, 20, 224), outline=GOLD, width=5)
    d.text((W // 2, 1427), cl[0], font=f_c, fill=GOLD, anchor="mm")

    f_wm = load_font(23)
    ww = d.textlength(handle, font=f_wm)
    d.rounded_rectangle([W // 2 - ww / 2 - 20, WM_Y_COVER - 18, W // 2 + ww / 2 + 20, WM_Y_COVER + 18], radius=18, fill=(5, 8, 16, 112))
    d.text((W // 2, WM_Y_COVER), handle, font=f_wm, fill=(248, 250, 252, 148), anchor="mm")

    base.alpha_composite(ov)
    os.makedirs("output", exist_ok=True)
    base.convert("RGB").save("output/cover.jpg", "JPEG", quality=93)


# ---------------- LOCAL HTTP SERVER + PLAYWRIGHT WEBGL CAPTURE ----------------

def start_static_server(directory="."):
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {
            **http.server.SimpleHTTPRequestHandler.extensions_map,
            ".js": "text/javascript",
            ".mjs": "text/javascript",
            ".html": "text/html",
            ".css": "text/css",
            ".json": "application/json",
            ".png": "image/png",
            ".jpg": "image/jpeg",
        }
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=directory, **kwargs)
        def log_message(self, format, *args):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


async def render_video_3d(timeline, total_sec, wav_path, day_num, series_label, keyword, template_id, diff_card, steps, text_hook, cover_headline, cover_badge, handle):
    from playwright.async_api import async_playwright

    if not os.path.exists("scene_3d.html"):
        raise FileNotFoundError("Missing scene_3d.html in repo root!")
    httpd, port = start_static_server(".")
    url = f"http://127.0.0.1:{port}/scene_3d.html?w={GL_W}&h={GL_H}"
    total_frames = max(FPS * 4, int(total_sec * FPS))
    print(f"[3D] Launching headless Chromium WebGL ({GL_W}x{GL_H} -> {W}x{H} @ {FPS}fps, {total_frames} frames)")

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-", "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "21",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", "-shortest", "output/reel.mp4",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_file,
    )

    effects_active = []
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--use-gl=angle",
                    "--use-angle=swiftshader",
                    "--enable-unsafe-swiftshader",
                    "--ignore-gpu-blocklist",
                ],
            )
            page = await browser.new_page(viewport={"width": GL_W, "height": GL_H}, device_scale_factor=1)
            page.on("pageerror", lambda err: print("[WEBGL PAGEERROR]", err))
            page.on("console", lambda msg: print("[WEBGL CONSOLE]", msg.text) if msg.type in ("error", "warning") else None)
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_function("() => window.SCENE_READY === true", timeout=45000)
            effects_active = await page.evaluate("() => window.EFFECTS_ACTIVE || []")
            print(f"[3D] Active effects ({len(effects_active)}): {effects_active}")

            # 1. Capture dedicated 3D Cover Thumbnail (zero motion blur, dramatic hero framing!)
            cover_beat = timeline[min(1, len(timeline) - 1)]["beat"] if template_id == "template_c_diff" else timeline[0]["beat"]
            cover_sp = cover_beat.get("archetype", "vault_breakthrough")
            cover_mood = cover_beat.get("mood", "gold_breakthrough")
            await page.evaluate(
                "(s) => window.renderFrame(s)",
                {"t": 1.6, "localT": 1.4, "beatDur": 3.5, "archetype": cover_sp, "mood": cover_mood, "stepIdx": 2, "cutPulse": 0.0, "isCover": True},
            )
            c_b64 = await page.evaluate("() => document.querySelector('canvas').toDataURL('image/jpeg', 0.92)")
            c_bytes = base64.b64decode(c_b64.split(",", 1)[1])
            cover_gl = Image.open(io.BytesIO(c_bytes)).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
            composite_cover_3d(cover_gl, day_num, cover_headline, cover_badge, keyword, series_label, cover_mood, handle)
            print(f"[COVER] Saved 3D cover ({cover_sp} / {cover_mood})")

            # 2. Frame-by-frame deterministic 3D render -> Lanczos 1080x1920 -> crisp 2D composite -> FFmpeg pipe
            t_idx = 0
            t_start_frames = time.time()
            for f_idx in range(total_frames):
                t_sec = f_idx / float(FPS)
                while t_idx < len(timeline) - 1 and t_sec >= timeline[t_idx]["end_s"]:
                    t_idx += 1
                seg = timeline[t_idx]
                beat = seg["beat"]
                local_t = max(0.0, t_sec - seg["start_s"])
                cut_pulse = max(0.0, 1.0 - (local_t / 0.24)) if (t_idx > 0 and local_t < 0.24) else 0.0
                step_idx = max(0, min(4, t_idx - 1 if t_idx > 0 else 0))

                state = {
                    "t": t_sec,
                    "localT": local_t,
                    "beatDur": seg["dur_s"],
                    "archetype": beat.get("archetype", "vault_breakthrough"),
                    "mood": beat.get("mood", "cyber_teal"),
                    "stepIdx": step_idx,
                    "cutPulse": cut_pulse,
                    "isCover": False,
                }
                await page.evaluate("(s) => window.renderFrame(s)", state)
                durl = await page.evaluate("() => document.querySelector('canvas').toDataURL('image/jpeg', 0.88)")
                if durl and "," in durl and len(durl) > 2000:
                    jpg_bytes = base64.b64decode(durl.split(",", 1)[1])
                else:
                    jpg_bytes = await page.screenshot(type="jpeg", quality=88)

                gl_rgb = Image.open(io.BytesIO(jpg_bytes)).convert("RGB").resize((W, H), Image.Resampling.LANCZOS)
                prog = f_idx / float(max(1, total_frames - 1))
                frame = composite_hud_and_story(
                    gl_rgb, seg, local_t, t_sec, day_num, series_label, keyword, prog,
                    template_id, diff_card, steps, text_hook, len(timeline), handle,
                )
                proc.stdin.write(frame.tobytes())

                if f_idx % 96 == 0 or f_idx == total_frames - 1:
                    elapsed = time.time() - t_start_frames
                    print(f"[3D] Frame {f_idx + 1}/{total_frames} ({elapsed:.1f}s elapsed)")

            await browser.close()
    finally:
        httpd.shutdown()
        proc.stdin.close()
        rc = proc.wait()
        log_file.close()

    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            tail = lf.read()[-1200:]
        raise RuntimeError(f"FFmpeg failed ({rc}):\n{tail}")
    return effects_active, total_frames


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

    beats = [normalize_beat(b, i, len(raw_beats), diff_card, template_id, product_title) for i, b in enumerate(raw_beats)]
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
    effects_active, total_frames = await render_video_3d(
        timeline, total_sec, wav_path, day_num, series_label, keyword,
        template_id, diff_card, steps, text_hook, cover_headline, cover_badge, handle,
    )

    report = {
        "renderer": "Three.js r170 + Playwright SwiftShader 3D Cinema",
        "template_id": template_id,
        "voice_used": voice_used,
        "duration_sec": round(total_sec, 2),
        "frames": total_frames,
        "gl_res": f"{GL_W}x{GL_H}",
        "output_res": f"{W}x{H}",
        "effects_active": effects_active,
        "beat_scenes": [{"role": b["role"], "archetype": b["archetype"], "mood": b["mood"]} for b in beats],
        "render_elapsed_sec": round(time.time() - t0, 1),
    }
    with open("output/render_report.json", "w", encoding="utf-8") as rf:
        json.dump(report, rf, indent=2)
    print(f"[RENDER] Complete: {json.dumps(report)}")


if __name__ == "__main__":
    asyncio.run(main())
