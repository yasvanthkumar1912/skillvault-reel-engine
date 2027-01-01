import asyncio
import base64
from datetime import datetime, timedelta, timezone
import inspect
import json
import math
import os
import re
import struct
import subprocess
import time
import urllib.error
import urllib.request
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
FPS = int(os.environ.get("REEL_FPS", "24"))
SR = 24000
CAP_Y = 1525
WM_Y_VIDEO = 1735
WM_Y_COVER = 1655

BG_DARK = "#0A101D"
BG_CREAM = "#F4F1EA"
SURFACE_DARK = "#131F36"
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


# ---------------- EMOTION MODULATION (ONE VOICE, COHESIVE DELIVERY) ----------------

DELIVERY_PRESETS = {
    "tense": {"rate": "+15%", "pitch": "-3Hz", "pause_ms": 95},
    "curious": {"rate": "+10%", "pitch": "+2Hz", "pause_ms": 115},
    "matter_of_fact": {"rate": "+7%", "pitch": "+0Hz", "pause_ms": 110},
    "relieved": {"rate": "+5%", "pitch": "+1Hz", "pause_ms": 130},
    "direct": {"rate": "+11%", "pitch": "-1Hz", "pause_ms": 85},
}


def infer_delivery(beat, idx, total_beats):
    raw = str(beat.get("delivery") or beat.get("emotion") or "").lower().strip()
    if raw in DELIVERY_PRESETS:
        return raw
    if idx == 0:
        return "tense"
    if idx == total_beats - 1:
        return "direct"
    role = str(beat.get("role") or "").upper()
    if role in ("AFTER", "TWIST", "SOLUTION"):
        return "relieved"
    if role in ("COMPARE", "STEP", "WHY"):
        return "matter_of_fact"
    return "curious"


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


def card_theme_polarity(style, is_cta):
    # Strict polarity lock: dark cards always use WHITE/amber text; light cards always use INK/muted slate.
    if is_cta or style in ("hook_editorial", "compare_bars", "cta_card"):
        return True
    return False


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
    b["delivery"] = infer_delivery(b, idx, total_beats)
    return b


def validate_payload(data, beats):
    blob = json.dumps(data, ensure_ascii=False)
    if "{{" in blob or "}}" in blob:
        raise ValueError("Blocked raw n8n expression ('{{' or '}}') inside REEL_PAYLOAD.")
    if not any(b.get("narration") for b in beats) and not clean_tts(data.get("spoken_script") or data.get("voiceoverScript") or ""):
        raise ValueError("Zero speakable narration found in REEL_PAYLOAD.")


# ---------------- AUDIO: ONE VOICE + CROSSFADE + DUCKED BED ----------------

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


async def synth_segment_edge(text, voice, delivery, out_mp3):
    preset = DELIVERY_PRESETS.get(delivery, DELIVERY_PRESETS["matter_of_fact"])
    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": preset["rate"], "pitch": preset["pitch"], "volume": "+0%"}
            if attempt == 0 and "boundary" in sig.parameters:
                kwargs["boundary"] = "WordBoundary"
            comm = edge_tts.Communicate(text, voice, **kwargs)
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
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 400:
                return boundaries
        except Exception as e:
            last_err = e
            await asyncio.sleep(1.0)
    raise RuntimeError(f"Edge TTS failed for segment ({delivery}): {repr(last_err)}")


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


def synth_soft_pop():
    n = int(SR * 0.08)
    out = []
    for i in range(n):
        t = i / float(SR)
        env = math.sin(math.pi * (t / 0.08)) ** 1.6
        out.append(math.sin(2 * math.pi * (410 + 160 * (t / 0.08)) * t) * env * 0.045)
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


def apply_edge_fade(samples, fade_ms=22):
    n = len(samples)
    fn = min(n // 2, int(SR * (fade_ms / 1000.0)))
    if fn <= 0:
        return samples
    out = list(samples)
    for i in range(fn):
        g = i / float(fn)
        out[i] = int(out[i] * g)
        out[n - 1 - i] = int(out[n - 1 - i] * g)
    return out


async def synth_gemini_tts_full(full_text, out_mp3):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    model = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts").strip()
    voice_name = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip()
    prompt_text = (
        "Read this Indian tech career Reel script in a crisp, grounded, natural Indian English voice. "
        "Start with sharp tension on the 90-day notice hook, stay authoritative on the steps, "
        "and land the comment CTA clearly without sounding robotic:\n\n" + full_text
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
            },
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        inline = next(
            (p["inlineData"] for p in body.get("candidates", [{}])[0].get("content", {}).get("parts", []) if "inlineData" in p),
            None,
        )
        if not inline:
            return None
        raw_bin = "gemini_tts_full.bin"
        with open(raw_bin, "wb") as rf:
            rf.write(base64.b64decode(inline["data"]))
        cmd = ["ffmpeg", "-y", "-i", raw_bin, "-ar", str(SR), "-ac", "1", out_mp3]
        if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
            return f"gemini-tts:{model}:{voice_name}"
    except Exception as e:
        print(f"[TTS] Gemini full-script fallback to edge-tts: {repr(e)}")
    return None


async def build_modulated_audio(beats, fallback_script, voice):
    tts_engine = os.environ.get("TTS_ENGINE", "auto").strip().lower()
    tts_mode = os.environ.get("TTS_MODE", "continuous").strip().lower()

    full_parts = []
    for b in beats:
        p = clean_tts(b.get("ttsText") or b.get("narration") or "")
        if p and p[-1] not in ".?!\"\')":
            p += "."
        if p:
            full_parts.append(p)
    full_script = " ".join(full_parts).strip() or clean_tts(fallback_script)

    if tts_engine in ("auto", "gemini") and full_script:
        gem_wav = "voice_gemini_full.wav"
        gem_label = await synth_gemini_tts_full(full_script, gem_wav)
        if gem_label:
            master_wav = "full_audio.wav"
            af = "highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=12:release=140:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=9"
            subprocess.run(["ffmpeg", "-y", "-i", gem_wav, "-af", af, "-ar", str(SR), "-ac", "1", master_wav], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            samples = read_wav_samples(master_wav)
            total_sec = len(samples) / float(SR)
            n = len(beats)
            timeline = []
            cur = 0.0
            for idx, beat in enumerate(beats):
                seg_dur = total_sec / float(max(1, n))
                s0, s1 = cur, (total_sec if idx == n - 1 else cur + seg_dur)
                cap_t = build_caption_timings(beat.get("captionEn", ""), s0, max(0.4, s1 - s0))
                timeline.append({
                    "beat": beat,
                    "beat_index": idx,
                    "start_s": s0,
                    "end_s": s1,
                    "dur_s": max(0.4, s1 - s0),
                    "chunks": chunk_punchy(cap_t, 3),
                })
                cur = s1
            return master_wav, total_sec, timeline, gem_label

    segments_samples = []
    timeline = []
    cur_s = 0.0
    pop = synth_soft_pop()
    prev_delivery = None

    for idx, beat in enumerate(beats):
        txt = clean_tts(beat.get("ttsText") or beat.get("narration") or "")
        if not txt and idx == 0:
            txt = clean_tts(fallback_script)
        if not txt:
            txt = "Listen closely."
        if txt[-1] not in ".?!\"')":
            txt += "."

        delivery = "matter_of_fact" if tts_mode == "continuous" else beat.get("delivery", "matter_of_fact")
        if tts_mode == "modulated" and prev_delivery is not None and delivery == prev_delivery and idx > 0:
            delivery = "matter_of_fact"
        prev_delivery = delivery

        preset = DELIVERY_PRESETS.get(delivery, DELIVERY_PRESETS["matter_of_fact"])
        mp3_i = f"seg_{idx}.mp3"
        wav_i = f"seg_{idx}.wav"
        bounds = await synth_segment_edge(txt, voice, delivery, mp3_i)
        subprocess.run(["ffmpeg", "-y", "-i", mp3_i, "-ar", str(SR), "-ac", "1", wav_i], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        samp = apply_edge_fade(read_wav_samples(wav_i), fade_ms=24)
        dur_i = len(samp) / float(SR)

        wb = [(cur_s + b[1], cur_s + b[2], b[3]) for b in bounds if b[0] == "WordBoundary"]
        cap_timings = wb if len(wb) >= 2 else build_caption_timings(beat.get("captionEn", txt), cur_s, dur_i)
        timeline.append({
            "beat": beat,
            "beat_index": idx,
            "start_s": cur_s,
            "end_s": cur_s + dur_i,
            "dur_s": max(0.4, dur_i),
            "chunks": chunk_punchy(cap_timings, 3),
        })

        segments_samples.extend(samp)
        pause_n = int(SR * (preset["pause_ms"] / 1000.0)) if idx < len(beats) - 1 else int(SR * 0.30)
        segments_samples.extend([0] * pause_n)
        cur_s += dur_i + (pause_n / float(SR))

    total_n = len(segments_samples)
    total_sec = total_n / float(SR)
    bed = build_soft_bed()
    mixed = [0.0] * total_n
    duck_env = 0.0
    block = 240
    for i in range(0, total_n, block):
        end = min(total_n, i + block)
        vc = segments_samples[i:end]
        rms = math.sqrt(sum(s * s for s in vc) / max(1, len(vc))) / 32767.0
        duck_env = duck_env * 0.86 + rms * 0.14
        bed_gain = 0.11 if duck_env < 0.02 else 0.065
        for k in range(i, end):
            mixed[k] = segments_samples[k] + bed[k % len(bed)] * bed_gain * 32767.0

    for seg in timeline[1:]:
        pos0 = int(seg["start_s"] * SR)
        for j, sv in enumerate(pop):
            if pos0 + j < total_n:
                mixed[pos0 + j] += sv * 32767.0

    raw_wav, master_wav = "mix_raw.wav", "full_audio.wav"
    write_wav_samples(raw_wav, mixed)
    af = "highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=12:release=140:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=9"
    subprocess.run(["ffmpeg", "-y", "-i", raw_wav, "-af", af, "-ar", str(SR), "-ac", "1", master_wav], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    final_sec = len(read_wav_samples(master_wav)) / float(SR)
    return master_wav, final_sec, timeline, f"edge-tts:{voice}({tts_mode})"


# ---------------- 3D PERSPECTIVE WARP (SAFE FRAMING) ----------------

def solve_homography(src_pts, dst_pts):
    a, b = [], []
    for (sx, sy), (dx, dy) in zip(src_pts, dst_pts):
        a.append([dx, dy, 1, 0, 0, 0, -sx * dx, -sx * dy])
        b.append(sx)
        a.append([0, 0, 0, dx, dy, 1, -sy * dx, -sy * dy])
        b.append(sy)
    n = 8
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(a[r][i]))
        a[i], a[piv] = a[piv], a[i]
        b[i], b[piv] = b[piv], b[i]
        div = a[i][i] if abs(a[i][i]) > 1e-9 else 1e-9
        for c in range(i, n):
            a[i][c] /= div
        b[i] /= div
        for r in range(n):
            if r != i and a[r][i] != 0:
                fac = a[r][i]
                for c in range(i, n):
                    a[r][c] -= fac * a[i][c]
                b[r] -= fac * b[i]
    return b


def warp_card_3d(card_rgba, yaw_deg, pitch_deg, zoom_factor, y_center=H * 0.41):
    cw, ch = card_rgba.size
    yaw = math.radians(max(-8.0, min(8.0, yaw_deg)))
    pitch = math.radians(max(-5.0, min(5.0, pitch_deg)))
    dx_tilt = math.sin(yaw) * cw * 0.065
    dy_tilt = math.sin(pitch) * ch * 0.045

    nw = cw * zoom_factor
    nh = ch * zoom_factor
    cx = W * 0.5
    dst = [
        (cx - nw * 0.5 + dx_tilt, y_center - nh * 0.5 + dy_tilt),
        (cx + nw * 0.5 + dx_tilt, y_center - nh * 0.5 - dy_tilt),
        (cx + nw * 0.5 - dx_tilt, y_center + nh * 0.5 - dy_tilt),
        (cx - nw * 0.5 - dx_tilt, y_center + nh * 0.5 + dy_tilt),
    ]
    src = [(0, 0), (cw, 0), (cw, ch), (0, ch)]
    coeffs = solve_homography(src, dst)

    warped = card_rgba.transform((W, H), Image.Transform.PERSPECTIVE, coeffs, resample=Image.Resampling.BICUBIC)
    alpha = warped.split()[3]
    shadow = Image.new("RGBA", (W, H), (2, 6, 15, 0))
    sh_alpha = alpha.filter(ImageFilter.GaussianBlur(24))
    shadow.putalpha(sh_alpha.point(lambda p: int(p * 0.45)))
    shadow_shifted = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow_shifted.alpha_composite(shadow, (0, 16))
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(shadow_shifted)
    out.alpha_composite(warped)
    return out


# ---------------- DEPTH BACKGROUND & POLARITY-LOCKED CARDS ----------------

def draw_background(d, dark_mode=True, accent_hex=ACCENT_BLUE, t_sec=0.0):
    base_hex = BG_DARK if dark_mode else BG_CREAM
    br, bg, bb, _ = parse_hex(base_hex, 255)
    ar, ag, ab, _ = parse_hex(accent_hex, 255)
    for y in range(0, H, 16):
        u = y / float(H)
        mix = 0.08 * (1.0 - abs(u - 0.35) * 1.4) if dark_mode else 0.05 * (1.0 - u)
        mix = max(0.0, min(0.10, mix))
        r = int(br * (1 - mix) + ar * mix)
        g = int(bg * (1 - mix) + ag * mix)
        b = int(bb * (1 - mix) + ab * mix)
        d.rectangle([0, y, W, y + 16], fill=(r, g, b, 255))

    # Parallax ambient shapes (subtle depth, zero neon/rain)
    px = int(math.sin(t_sec * 0.45) * 28)
    py = int(math.cos(t_sec * 0.35) * 24)
    shape_c = (ar, ag, ab, 18 if dark_mode else 14)
    d.ellipse([720 + px, 220 + py, 1120 + px, 620 + py], fill=shape_c)
    d.ellipse([-210 - px, 1160 - py, 190 - px, 1560 - py], fill=shape_c)
    d.rectangle([0, 0, W, 10], fill=(ar, ag, ab, 255))


def draw_top_hud(d, day_num, series_label, progress_pct, dark_mode=True, accent_hex=ACCENT_BLUE):
    sub_fg = MUTED_DARK if dark_mode else MUTED_LIGHT
    pill_bg = (19, 31, 54, 232) if dark_mode else (255, 255, 255, 238)
    border_c = (255, 255, 255, 26) if dark_mode else (15, 23, 42, 24)
    d.rounded_rectangle([54, 72, W - 54, 134], radius=31, fill=pill_bg, outline=border_c, width=2)
    d.text((84, 103), f"DAY {day_num}/100", font=load_font(24, True), fill=parse_hex(accent_hex, 255), anchor="lm")
    bx0, bx1 = 278, 690
    d.rounded_rectangle([bx0, 97, bx1, 109], radius=6, fill=(255, 255, 255, 24) if dark_mode else (15, 23, 42, 22))
    fw = max(bx0 + 16, bx0 + int((bx1 - bx0) * max(0.04, min(1.0, progress_pct))))
    d.rounded_rectangle([bx0, 97, fw, 109], radius=6, fill=parse_hex(accent_hex, 255))
    d.text((W - 84, 103), clean_goal_label(series_label), font=load_font(21, True), fill=sub_fg, anchor="rm")


def build_card_surface(beat, bi, total_beats, keyword, diff_card, steps, text_hook, product_title, dark_mode, accent_hex, local_t):
    cw, ch = 920, 790
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    style = beat.get("cardStyle", "insight_card")
    is_cta = (style == "cta_card") or (bi == total_beats - 1)

    surf = parse_hex(SURFACE_DARK if dark_mode else SURFACE_LIGHT, 254)
    border = (255, 255, 255, 34) if dark_mode else (15, 23, 42, 28)
    fg = WHITE if dark_mode else INK
    muted = MUTED_DARK if dark_mode else MUTED_LIGHT

    d.rounded_rectangle([0, 0, cw, ch], radius=38, fill=surf, outline=parse_hex(ACCENT_AMBER if is_cta else accent_hex, 210), width=3)

    if is_cta:
        d.rounded_rectangle([48, 44, 356, 98], radius=27, fill=parse_hex(ACCENT_AMBER, 255))
        d.text((202, 71), "FREE DM PLAYBOOK", font=load_font(22, True), fill=INK, anchor="mm")
        f_pt, pt_l = fit_wrapped(d, product_title, cw - 110, (44, 38, 32), max_lines=2, bold=True)
        py = 172
        for ln in pt_l:
            d.text((cw // 2, py), ln, font=f_pt, fill=WHITE, anchor="mm")
            py += 56
        d.text((cw // 2, 336), "Comment this keyword below:", font=load_font(29, False), fill=muted, anchor="mm")
        d.rounded_rectangle([110, 392, cw - 110, 548], radius=30, fill=parse_hex(ACCENT_AMBER, 255))
        d.text((cw // 2, 470), keyword, font=load_font(68, True), fill=INK, anchor="mm")
        d.text((cw // 2, 645), "Playbook link drops straight into your DM", font=load_font(27, False), fill="#FDE68A", anchor="mm")

    elif style == "diff_card":
        badge = strip_noise(diff_card.get("top_badge", "")) or "BEFORE \u2192 AFTER"
        d.rounded_rectangle([44, 32, cw - 44, 88], radius=28, fill=INK)
        d.text((cw // 2, 60), badge, font=load_font(24, True), fill=WHITE, anchor="mm")

        b_txt = strip_noise(diff_card.get("before_text", "")) or beat.get("leftPill", "")
        a_txt = strip_noise(diff_card.get("after_text", "")) or beat.get("rightPill", "")
        strike_p = ease_out_cubic(max(0.0, min(1.0, (local_t - 0.25) / 0.45))) if bi == 0 else 1.0
        after_p = ease_out_cubic(max(0.0, min(1.0, (local_t - 0.55) / 0.45))) if bi == 0 else 1.0

        d.rounded_rectangle([44, 120, cw - 44, 378], radius=26, fill=(254, 242, 242, 255), outline=parse_hex(ACCENT_RED, 220), width=3)
        d.text((78, 158), "BEFORE", font=load_font(21, True), fill=ACCENT_RED, anchor="lm")
        fb, bl = fit_wrapped(d, b_txt, cw - 150, (40, 34, 30), max_lines=3, bold=True)
        by = 226
        for ln in bl:
            d.text((78, by), ln, font=fb, fill=INK, anchor="lm")
            if strike_p > 0:
                lw = d.textlength(ln, font=fb) * strike_p
                d.line([(78, by + 2), (78 + lw, by + 2)], fill=ACCENT_RED, width=5)
            by += 50

        ay_shift = int((1.0 - after_p) * 32)
        d.rounded_rectangle([44, 412 + ay_shift, cw - 44, 742 + ay_shift], radius=26, fill=(240, 253, 244, 255), outline=parse_hex(ACCENT_GREEN, 235), width=3)
        d.text((78, 452 + ay_shift), "AFTER", font=load_font(21, True), fill=ACCENT_GREEN, anchor="lm")
        fa, al = fit_wrapped(d, a_txt, cw - 150, (42, 36, 32), max_lines=3, bold=True)
        ay = 524 + ay_shift
        for ln in al:
            d.text((78, ay), ln, font=fa, fill=INK, anchor="lm")
            ay += 54

    elif style == "chat_card":
        d.text((54, 42), "RECRUITER / HR THREAD", font=load_font(22, True), fill=muted, anchor="lm")
        d.line([(48, 86), (cw - 48, 86)], fill=(15, 23, 42, 32), width=2)
        m1 = strip_noise(beat.get("leftPill", "")) or "Sharing my profile & notice details."
        d.rounded_rectangle([54, 122, cw - 130, 290], radius=26, fill=(226, 232, 240, 255))
        f1, l1 = fit_wrapped(d, m1, cw - 240, (32, 28), max_lines=3, bold=False)
        for i, ln in enumerate(l1):
            d.text((86, 174 + i * 42), ln, font=f1, fill=INK, anchor="lm")

        p2 = ease_out_cubic(max(0.0, min(1.0, (local_t - 0.35) / 0.35)))
        s2 = int((1.0 - p2) * 28)
        d.rounded_rectangle([130, 326 + s2, cw - 54, 542 + s2], radius=26, fill=(254, 226, 226, 255))
        d.text((164, 368 + s2), "STATUS", font=load_font(20, True), fill=ACCENT_RED, anchor="lm")
        m2 = strip_noise(beat.get("rightPill", "")) or "No reply for 14 days."
        f2, l2 = fit_wrapped(d, m2, cw - 240, (36, 30), max_lines=3, bold=True)
        for i, ln in enumerate(l2):
            d.text((164, 424 + s2 + i * 46), ln, font=f2, fill=INK, anchor="lm")

        note = strip_noise(beat.get("bigStat", ""))
        if note:
            p3 = ease_out_cubic(max(0.0, min(1.0, (local_t - 0.70) / 0.35)))
            s3 = int((1.0 - p3) * 22)
            d.rounded_rectangle([54, 594 + s3, cw - 54, 738 + s3], radius=24, fill=(15, 23, 42, 255))
            fn, nl = fit_wrapped(d, note, cw - 150, (32, 28), max_lines=2, bold=True)
            for i, ln in enumerate(nl):
                d.text((cw // 2, 644 + s3 + i * 44), ln, font=fn, fill="#FDE68A", anchor="mm")

    elif style == "compare_bars":
        d.text((54, 48), "SIGNAL VS NOISE", font=load_font(22, True), fill="#5EEAD4", anchor="lm")
        title = strip_noise(beat.get("bigStat", "")) or "What actually gets callbacks"
        ft, tl = fit_wrapped(d, title, cw - 108, (46, 40), max_lines=2, bold=True)
        for i, ln in enumerate(tl):
            d.text((54, 110 + i * 54), ln, font=ft, fill=fg, anchor="lm")

        pa = ease_out_cubic(local_t / 0.55)
        pb = ease_out_cubic(max(0.0, (local_t - 0.18) / 0.55))
        d.rounded_rectangle([54, 255, cw - 54, 442], radius=24, fill=(255, 255, 255, 14))
        d.text((88, 300), strip_noise(beat.get("leftPill", "")) or "Generic mass applies", font=load_font(27, True), fill=MUTED_DARK, anchor="lm")
        d.rounded_rectangle([88, 352, cw - 88, 394], radius=20, fill=(255, 255, 255, 24))
        wa = int((cw - 176) * 0.24 * pa)
        if wa > 10:
            d.rounded_rectangle([88, 352, 88 + wa, 394], radius=20, fill=ACCENT_RED)

        d.rounded_rectangle([54, 482, cw - 54, 735], radius=24, fill=(255, 255, 255, 18), outline=parse_hex(ACCENT_TEAL, 200), width=2)
        d.text((88, 532), strip_noise(beat.get("rightPill", "")) or "Targeted outreach + proof", font=load_font(27, True), fill=WHITE, anchor="lm")
        d.rounded_rectangle([88, 592, cw - 88, 636], radius=22, fill=(255, 255, 255, 24))
        wb = int((cw - 176) * 0.86 * pb)
        if wb > 10:
            d.rounded_rectangle([88, 592, 88 + wb, 636], radius=22, fill=ACCENT_TEAL)
        d.text((88, 686), "Higher shortlist conversion", font=load_font(23, True), fill="#5EEAD4", anchor="lm")

    elif style == "steps_card" and steps:
        active_i = max(0, min(len(steps) - 1, bi - 1 if bi > 0 else 0))
        d.text((54, 42), f"STEP {active_i + 1} OF {len(steps)}", font=load_font(22, True), fill=ACCENT_BLUE, anchor="lm")
        for i, st in enumerate(steps[:5]):
            y0 = 92 + i * 132
            is_cur = (i == active_i)
            d.rounded_rectangle([48, y0, cw - 48, y0 + 114], radius=22, fill=(37, 99, 235, 26) if is_cur else (241, 245, 249, 255), outline=parse_hex(ACCENT_BLUE, 230) if is_cur else (15, 23, 42, 24), width=3 if is_cur else 2)
            d.ellipse([76, y0 + 30, 130, y0 + 84], fill=parse_hex(ACCENT_BLUE if is_cur else "#94A3B8", 255))
            d.text((103, y0 + 57), str(i + 1), font=load_font(26, True), fill=WHITE, anchor="mm")
            d.text((154, y0 + 38), strip_noise(st.get("title", "")), font=load_font(29, True), fill=INK, anchor="lm")
            det = strip_noise(st.get("detail", ""))
            if det:
                d.text((154, y0 + 80), det, font=load_font(22, False), fill=MUTED_LIGHT, anchor="lm")

    else:
        tag = beat.get("cardBadge") or ("PROBLEM" if bi == 0 else "INSIGHT")
        d.rounded_rectangle([54, 48, 316, 102], radius=27, fill=parse_hex(accent_hex, 255))
        d.text((185, 75), tag, font=load_font(22, True), fill=WHITE, anchor="mm")
        main_txt = (strip_noise(text_hook) if bi == 0 else strip_noise(beat.get("bigStat", ""))) or strip_noise(beat.get("leftPill", ""))
        fm, ml = fit_wrapped(d, main_txt, cw - 112, (64, 54, 46), max_lines=4, bold=True)
        my = 225
        for i, ln in enumerate(ml):
            d.text((54, my + i * 90), ln, font=fm, fill="#FDE68A" if i == len(ml) - 1 and len(ml) >= 2 else fg, anchor="lm")
        sub = strip_noise(beat.get("rightPill", ""))
        if sub:
            fs, sl = fit_wrapped(d, sub, cw - 112, (31, 27), max_lines=2, bold=False)
            for i, ln in enumerate(sl):
                d.text((54, 650 + i * 44), ln, font=fs, fill=muted, anchor="lm")

    return card


def render_story_frame(seg, local_t, t_sec, day_num, series_label, keyword, progress_pct, template_id, diff_card, steps, text_hook, total_beats, product_title, handle="@skillvault.india"):
    beat = seg["beat"]
    bi = int(seg["beat_index"])
    style = beat.get("cardStyle", "insight_card")
    is_cta = (style == "cta_card") or (bi == total_beats - 1)
    dark_mode = card_theme_polarity(style, is_cta)
    accent_hex = ACCENT_AMBER if is_cta else (ACCENT_RED if style == "chat_card" else (ACCENT_TEAL if style == "compare_bars" else ACCENT_BLUE))

    dur = max(0.6, float(seg["dur_s"]))
    u = max(0.0, min(1.0, local_t / dur))
    entry = ease_out_cubic(min(1.0, local_t / 0.42))
    exit_pull = ease_out_cubic(max(0.0, (u - 0.82) / 0.18))

    if is_cta:
        zoom = 0.98 + 0.04 * entry - 0.01 * exit_pull
        yaw = (1.0 - entry) * -3.0
        pitch = (1.0 - entry) * 1.5
    elif style == "hook_editorial":
        zoom = 0.92 + 0.11 * entry - 0.04 * exit_pull
        yaw = (1.0 - entry) * 7.5
        pitch = (1.0 - entry) * 3.5
    else:
        zoom = 0.95 + 0.07 * entry - 0.03 * exit_pull
        yaw = (1.0 - entry) * (6.5 if bi % 2 == 0 else -6.5)
        pitch = (1.0 - entry) * 3.0

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    draw_background(d, dark_mode=dark_mode, accent_hex=accent_hex, t_sec=t_sec)
    draw_top_hud(d, day_num, series_label, progress_pct, dark_mode=dark_mode, accent_hex=accent_hex)

    card_surf = build_card_surface(beat, bi, total_beats, keyword, diff_card, steps, text_hook, product_title, dark_mode, accent_hex, local_t)
    warped = warp_card_3d(card_surf, yaw_deg=yaw, pitch_deg=pitch, zoom_factor=zoom, y_center=H * 0.41)
    canvas.alpha_composite(warped)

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
            d.rounded_rectangle([66, CAP_Y - 62, W - 66, CAP_Y + 62], radius=31, fill=(9, 13, 24, 236))
            f_cap = load_font(50 if len(words) <= 2 else 43, True)
            sp_w = d.textlength(" ", font=f_cap)
            widths = [d.textlength(w, font=f_cap) for w in words]
            tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            if tot_w > W - 190:
                f_cap = load_font(37, True)
                sp_w = d.textlength(" ", font=f_cap)
                widths = [d.textlength(w, font=f_cap) for w in words]
                tot_w = sum(widths) + sp_w * max(0, len(words) - 1)
            x = (W - tot_w) / 2
            for wi, (w, ww) in enumerate(zip(words, widths)):
                if wi == local_wi:
                    d.rounded_rectangle([x - 12, CAP_Y - 35, x + ww + 12, CAP_Y + 35], radius=15, fill=(250, 204, 21, 255))
                    d.text((x, CAP_Y), w, font=f_cap, fill=INK, anchor="lm")
                else:
                    d.text((x, CAP_Y), w, font=f_cap, fill=WHITE, anchor="lm")
                x += ww + sp_w

    d.text((W // 2, WM_Y_VIDEO), handle, font=load_font(23, True), fill=(255, 255, 255, 135) if dark_mode else (15, 23, 42, 125), anchor="mm")
    return canvas.convert("RGB")


def render_cover_3d_card(day_num, headline, badge, keyword, series_label, product_title, handle="@skillvault.india"):
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    draw_background(d, dark_mode=True, accent_hex=ACCENT_AMBER, t_sec=0.0)
    beat = {"cardStyle": "hook_editorial", "cardBadge": badge or keyword, "bigStat": headline or product_title, "rightPill": f"DAY {day_num}/100  \u2022  {clean_goal_label(series_label)}"}
    card_surf = build_card_surface(beat, 0, 6, keyword, {}, [], headline or product_title, product_title, True, ACCENT_AMBER, 1.0)
    im.alpha_composite(warp_card_3d(card_surf, yaw_deg=-3.0, pitch_deg=1.5, zoom_factor=0.98, y_center=H * 0.41))
    d.rounded_rectangle([118, 1415, W - 118, 1540], radius=38, fill=(250, 204, 21, 255))
    d.text((W // 2, 1477), f'COMMENT "{keyword}"', font=load_font(52, True), fill=INK, anchor="mm")
    d.text((W // 2, WM_Y_COVER), handle, font=load_font(24, True), fill=(255, 255, 255, 145), anchor="mm")
    os.makedirs("output", exist_ok=True)
    im.convert("RGB").save("output/cover.jpg", "JPEG", quality=93)


def render_video_3d_cards(timeline, total_sec, wav_path, day_num, series_label, keyword, template_id, diff_card, steps, text_hook, product_title, cover_headline, cover_badge, handle):
    render_cover_3d_card(day_num, cover_headline, cover_badge, keyword, series_label, product_title, handle)
    total_frames = max(FPS * 4, int(total_sec * FPS))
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
                print(f"[3D-CARDS] Frame {f_idx + 1}/{total_frames} ({time.time() - t0:.1f}s)")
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

    audio_url = str(data.get("audio_url") or data.get("audioUrl") or "").strip()
    if audio_url:
        raw_ref = "ref_audio_download"
        subprocess.run(["curl", "-fsSL", audio_url, "-o", raw_ref], check=True)
        master_wav = "full_audio.wav"
        af = "highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=12:release=140:makeup=1.5,loudnorm=I=-14:TP=-1.5:LRA=9"
        subprocess.run(["ffmpeg", "-y", "-i", raw_ref, "-af", af, "-ar", str(SR), "-ac", "1", master_wav], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        total_sec = len(read_wav_samples(master_wav)) / float(SR)
        n = len(beats)
        timeline = []
        cur = 0.0
        for idx, beat in enumerate(beats):
            seg_dur = total_sec / float(max(1, n))
            s0, s1 = cur, (total_sec if idx == n - 1 else cur + seg_dur)
            cap_t = build_caption_timings(beat.get("captionEn", ""), s0, max(0.4, s1 - s0))
            timeline.append({"beat": beat, "beat_index": idx, "start_s": s0, "end_s": s1, "dur_s": max(0.4, s1 - s0), "chunks": chunk_punchy(cap_t, 3)})
            cur = s1
        wav_path, voice_used = master_wav, f"override:{audio_url}"
    else:
        wav_path, total_sec, timeline, voice_used = await build_modulated_audio(beats, fallback_script, voice)
    total_frames = render_video_3d_cards(
        timeline, total_sec, wav_path, day_num, series_label, keyword,
        template_id, diff_card, steps, text_hook, product_title, cover_headline, cover_badge, handle,
    )

    seo_keywords = [
        "CTC vs in-hand salary", "90-day notice period India", "ATS resume",
        "system design interview", "machine coding", "offer negotiation",
    ]
    report = {
        "renderer": "SkillVault 3D-Warped Editorial UI Cards v2 (polarity-locked, staggered)",
        "template_id": template_id,
        "voice_used": voice_used,
        "deliveries_used": [b["delivery"] for b in beats],
        "styles_used": [b["cardStyle"] for b in beats],
        "duration_sec": round(total_sec, 2),
        "frames": total_frames,
        "output_res": f"{W}x{H}",
        "seo_metadata_only": seo_keywords,
        "render_elapsed_sec": round(time.time() - t0, 1),
    }
    os.makedirs("output", exist_ok=True)
    with open("output/render_report.json", "w", encoding="utf-8") as rf:
        json.dump(report, rf, indent=2)
    print(f"[RENDER] Complete: {json.dumps(report)}")


if __name__ == "__main__":
    asyncio.run(main())
