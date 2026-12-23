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

W, H = 1080, 1920
FPS = 24
SR = 24000
DESK_Y = 1272
AV_X, AV_Y = 140, 680
AV_W, AV_H = 800, 620

FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def compute_default_day():
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(ist)
    start = datetime(2026, 12, 15, tzinfo=ist)
    return max(1, (now.date() - start.date()).days + 1)


def load_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        try:
            return ImageFont.truetype(FONT_BOLD, size)
        except Exception:
            return ImageFont.load_default()


FONT_TEST = load_font(FONT_BOLD, 32)
try:
    HAS_RUPEE = bytes(FONT_TEST.getmask("\u20b9")) != bytes(FONT_TEST.getmask("\u0378"))
except Exception:
    HAS_RUPEE = False


def clean_keyword(raw_kw):
    return re.sub(r"[^A-Za-z0-9_]", "", str(raw_kw or "").strip()).upper()


def clean_tts(text):
    if not text:
        return ""
    s = re.sub(r"\[[^\]]*\]", "", str(text))
    return re.sub(r"\s+", " ", s).strip()


def clean_en(text):
    if not text:
        return ""
    s = re.sub(r"\[[^\]]*\]", "", str(text))
    if not HAS_RUPEE:
        s = s.replace("\u20b9", "Rs.")
    out = []
    for ch in s:
        cp = ord(ch)
        if (0x20 <= cp <= 0x7E) or cp in (0x20B9, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026):
            out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def strip_price_and_fire(text):
    s = clean_en(text)
    if not s:
        return ""
    # Remove explicit currency / ebook price mentions
    s = re.sub(
        r"(?i)(?:(?:\b(?:for|just|only|at)\s+)?(?:\brs\.?|\binr|\u20b9)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:only|rs\.?|rupees)\b)?)",
        "",
        s,
    )
    s = re.sub(r"(?i)\b\d[\d,]*\s*(?:rs\.?|rupees|inr)\b", "", s)
    # Remove fire emoji wording so CTA stays strictly keyword-only
    s = re.sub(r"(?i)\s*,?\s*\bor\s+(?:drop\s+)?(?:a\s+)?(?:fire|flame)(?:\s+emoji)?\b", "", s)
    s = re.sub(r"(?i)\b(?:drop\s+)?(?:a\s+)?(?:fire|flame)\s+emoji\b", "", s)
    s = re.sub(r"\s*[-–—:,/]+\s*$", "", s)
    s = re.sub(r"^\s*[-–—:,/]+\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


def clean_goal_label(goal_raw):
    g = clean_en(goal_raw)
    g = re.sub(r"(?i)^day\s*\d+\s*[-–:|/]*\s*", "", g).strip()
    return g or ("₹1.5L challenge" if HAS_RUPEE else "Rs.1.5L challenge")


def wrap_px(draw, text, font, max_w, max_lines=3):
    text = clean_en(text)
    if not text:
        return []
    words = text.split(" ")
    lines, cur = [], ""
    for w in words:
        cand = w if not cur else f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    return lines
            cur = w
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def fit_font(draw, text, max_w, sizes):
    for sz in sizes:
        f = load_font(FONT_BOLD, sz)
        if draw.textlength(text, font=f) <= max_w:
            return f
    return load_font(FONT_BOLD, sizes[-1])


def lerp(a, b, u):
    return a + (b - a) * u


def ease_out_cubic(u):
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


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
        d.rectangle([cx - r * 0.1, cy - r * 0.28, cx + r * 0.1, cy + r * 0.22], fill="#1C1917")
        d.ellipse([cx - r * 0.11, cy + r * 0.34, cx + r * 0.11, cy + r * 0.56], fill="#1C1917")
    elif kind == "gift":
        s = r * 0.78
        d.rounded_rectangle([cx - s, cy - s * 0.35, cx + s, cy + s * 0.92], radius=8, fill=color)
        d.rounded_rectangle([cx - s * 1.1, cy - s * 0.75, cx + s * 1.1, cy - s * 0.28], radius=6, fill=color)
        d.rectangle([cx - s * 0.18, cy - s * 0.75, cx + s * 0.18, cy + s * 0.92], fill="#FACC15")
        d.ellipse([cx - s * 0.62, cy - s * 1.12, cx, cy - s * 0.62], outline="#FACC15", width=5)
        d.ellipse([cx, cy - s * 1.12, cx + s * 0.62, cy - s * 0.62], outline="#FACC15", width=5)
    elif kind == "shield_logo":
        s = size * scale * 0.5
        shield = [
            (cx, cy - s), (cx + s * 0.82, cy - s * 0.62),
            (cx + s * 0.70, cy + s * 0.25), (cx, cy + s),
            (cx - s * 0.70, cy + s * 0.25), (cx - s * 0.82, cy - s * 0.62),
        ]
        d.polygon(shield, fill="#1C1917", outline="#F5B841")
        d.polygon([
            (cx - s * 0.42, cy - s * 0.08), (cx - s * 0.04, cy + s * 0.04),
            (cx - s * 0.04, cy + s * 0.42), (cx - s * 0.42, cy + s * 0.30),
        ], fill="#FAF6EE")
        d.polygon([
            (cx + s * 0.42, cy - s * 0.08), (cx + s * 0.04, cy + s * 0.04),
            (cx + s * 0.04, cy + s * 0.42), (cx + s * 0.42, cy + s * 0.30),
        ], fill="#FAF6EE")
        draw_vector_icon(d, "sparkle", cx, cy - s * 0.35, s * 0.44, color="#E63946")


# ---------------- AUDIO: GEMINI TTS + EDGE-TTS FALLBACK + WARM BED ----------------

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
        raise ValueError("TTS input string is empty after cleaning. Check beat ttsText / captionEn / voiceoverScript.")
    print(f"[TTS] Synthesizing {len(clean_input)} chars")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip() or "Puck"
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts:generateContent"
        payload = {
            "contents": [{"parts": [{"text": clean_input}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": tts_voice}
                    }
                },
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                parts = body["candidates"][0]["content"]["parts"]
                inline = next((p["inlineData"] for p in parts if "inlineData" in p), None)
                if not inline:
                    raise RuntimeError(f"No inlineData audio in Gemini response: {str(body)[:300]}")
                audio_bytes = base64.b64decode(inline["data"])
                mime = str(inline.get("mimeType", "")).lower()
                raw_path = "gemini_tts_raw.bin"
                with open(raw_path, "wb") as rf:
                    rf.write(audio_bytes)

                if "pcm" in mime or "l16" in mime:
                    m_rate = re.search(r"rate=(\d+)", mime)
                    in_rate = m_rate.group(1) if m_rate else "24000"
                    cmd = [
                        "ffmpeg", "-y", "-f", "s16le", "-ar", in_rate, "-ac", "1",
                        "-i", raw_path, "-c:a", "libmp3lame", "-q:a", "2", out_mp3,
                    ]
                else:
                    cmd = [
                        "ffmpeg", "-y", "-i", raw_path,
                        "-c:a", "libmp3lame", "-q:a", "2", out_mp3,
                    ]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(f"FFmpeg decode failed ({mime}): {proc.stderr[-500:]}")
                if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                    print(f"[TTS] Gemini TTS succeeded ({mime}, {os.path.getsize(out_mp3)} bytes)")
                    return []
                raise RuntimeError("Gemini TTS output MP3 was empty.")
            except urllib.error.HTTPError as e:
                err_txt = e.read().decode("utf-8", errors="ignore")[:500]
                print(f"[TTS] Gemini attempt {attempt + 1} HTTP {e.code}: {err_txt}")
            except Exception as e:
                print(f"[TTS] Gemini attempt {attempt + 1} error: {repr(e)}")
            await asyncio.sleep(2.5)
    else:
        print("[TTS] GEMINI_API_KEY not set in GitHub Secrets; falling back to edge-tts.")

    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": "+5%", "pitch": "+0Hz", "volume": "+0%"}
            if attempt == 0 and "boundary" in sig.parameters:
                kwargs["boundary"] = "SentenceBoundary"
            comm = edge_tts.Communicate(clean_input, voice, **kwargs)
            boundaries = []
            with open(out_mp3, "wb") as f:
                async for chunk in comm.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        f.write(chunk["data"])
                    elif ctype in ("SentenceBoundary", "WordBoundary"):
                        off = chunk.get("offset", 0) / 1e7
                        dur = max(0.05, chunk.get("duration", 0) / 1e7)
                        boundaries.append((ctype, off, off + dur, chunk.get("text", "")))
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                print(f"[TTS] edge-tts succeeded on attempt {attempt + 1}")
                return boundaries
            last_err = RuntimeError("edge-tts wrote an empty or tiny MP3 file.")
        except Exception as e:
            last_err = e
            print(f"[TTS] edge-tts attempt {attempt + 1} error: {repr(e)}")
        await asyncio.sleep(2.0)
    raise RuntimeError(f"TTS failed after Gemini/edge-tts attempts. Last error: {repr(last_err)}")


def align_beats_to_audio(tts_texts, boundaries, voice_samples):
    n = len(tts_texts)
    speech_dur = len(voice_samples) / float(SR)
    if n <= 1:
        return [(0.0, speech_dur)]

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

    splits, prev = [], 0.0
    for idx, tgt in enumerate(targets):
        min_t = prev + 0.9
        max_t = speech_dur - (n - 1 - idx) * 0.85
        chosen = None

        if sent_starts:
            cands = [st for st in sent_starts if min_t <= st <= max_t and abs(st - tgt) <= 2.8]
            if cands:
                chosen = min(cands, key=lambda s: abs(s - tgt))

        if chosen is None and rms_curve:
            lo, hi = max(min_t, tgt - 1.7), min(max_t, tgt + 1.7)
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
        (87.31, 174.61, 220.00, 261.63, 329.63),
        (98.00, 196.00, 246.94, 293.66, 329.63),
        (82.41, 164.81, 196.00, 246.94, 293.66),
        (110.00, 220.00, 261.63, 329.63, 392.00),
    ]
    buf = [0.0] * loop_n
    chord_n = loop_n // 4

    for c_idx, freqs in enumerate(chords):
        start = c_idx * chord_n
        sub_f = freqs[0]
        pad_fs = freqs[1:]
        for i in range(chord_n):
            u = i / float(chord_n)
            t = i / float(SR)
            fade_edge = min(1.0, u / 0.08) * min(1.0, (1.0 - u) / 0.08)
            pad_env = (math.sin(math.pi * u) ** 0.4) * fade_edge
            sub = math.sin(2.0 * math.pi * sub_f * t) * 0.28 * fade_edge
            pad = sum(math.sin(2.0 * math.pi * pf * t) * 0.08 for pf in pad_fs)
            pad *= pad_env * (0.9 + 0.1 * math.sin(2.0 * math.pi * 0.75 * t))
            t_local = t % 0.5
            pluck_f = pad_fs[int(t / 0.5) % len(pad_fs)]
            pluck = math.sin(2.0 * math.pi * pluck_f * t) * math.exp(-t_local * 7.5) * 0.075
            buf[start + i] = sub + pad + pluck
    return buf


def synth_sfx(kind):
    samples = []

    def add_tone(freq_fn, dur, vol=0.14):
        n = int(SR * dur)
        phase = 0.0
        for i in range(n):
            t = i / float(SR)
            env = math.sin(math.pi * min(1.0, t / dur)) ** 0.8
            phase += 2.0 * math.pi * freq_fn(t, dur) / SR
            samples.append(math.sin(phase) * env * vol)

    if kind == "coin_roll":
        for idx, base in enumerate([740, 880, 1046, 1318]):
            off = int(idx * 0.07 * SR)
            tn = int(0.14 * SR)
            while len(samples) < off + tn:
                samples.append(0.0)
            for i in range(tn):
                t = i / float(SR)
                samples[off + i] += math.sin(2 * math.pi * base * t) * math.exp(-t * 24.0) * 0.11
    elif kind == "bubble_pop":
        add_tone(lambda t, d: 340 + 420 * (t / d), 0.09, vol=0.13)
    elif kind == "fail_thud":
        add_tone(lambda t, d: 135 * (0.40 ** (t / d)), 0.22, vol=0.20)
    elif kind == "whisper_whoosh":
        add_tone(lambda t, d: 240 - 95 * (t / d), 0.30, vol=0.08)
    elif kind == "pill_pop":
        add_tone(lambda t, d: 520 + 380 * (t / d), 0.07, vol=0.11)
    elif kind == "chime":
        for idx, base in enumerate([523.25, 659.25, 783.99, 1046.5]):
            off = int(idx * 0.06 * SR)
            tn = int(0.28 * SR)
            while len(samples) < off + tn:
                samples.append(0.0)
            for i in range(tn):
                t = i / float(SR)
                samples[off + i] += math.sin(2 * math.pi * base * t) * math.exp(-t * 9.0) * 0.10
    return samples


def build_caption_timings(en_text, start_s, dur_s):
    words = [w for w in strip_price_and_fire(en_text).split(" ") if w]
    if not words or dur_s <= 0.1:
        return []
    weights = []
    for w in words:
        wt = max(2.2, len(w) * 0.9)
        if w.endswith((".", "?", "!")):
            wt += 2.6
        elif w.endswith((",", ";", ":")):
            wt += 1.4
        weights.append(wt)
    total_w = float(sum(weights))
    out, cur = [], start_s
    for w, wt in zip(words, weights):
        d_s = dur_s * (wt / total_w)
        out.append((cur, cur + d_s, w))
        cur += d_s
    return out


def chunk_timings_smart(w_timings):
    if not w_timings:
        return []
    chunks, cur = [], []
    for item in w_timings:
        cur.append(item)
        word = item[2]
        if word.endswith((".", "?", "!")) and len(cur) >= 2:
            chunks.append(cur)
            cur = []
        elif (word.endswith((",", ";", "—")) and len(cur) >= 3) or len(cur) >= 6:
            chunks.append(cur)
            cur = []
    if cur:
        if chunks and len(cur) <= 2 and len(chunks[-1]) + len(cur) <= 8:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)
    return chunks


def extract_beat_tts(b):
    for key in ("ttsText", "tts_text", "narration", "captionEn", "subtitle", "text"):
        val = clean_tts(b.get(key, ""))
        if val:
            return val
    return ""


async def build_master_audio(beats, fallback_script, voice):
    tts_parts = [extract_beat_tts(b) for b in beats]
    tts_parts = [p + "." if (p and p[-1] not in ".?!") else p for p in tts_parts]
    full_tts = " ".join(p for p in tts_parts if p).strip()

    if not full_tts:
        fb = clean_tts(fallback_script)
        if not fb:
            beat_keys = sorted(list(beats[0].keys())) if beats and isinstance(beats[0], dict) else []
            raise ValueError(f"No speakable text found in beats or voiceoverScript! beats[0] keys: {beat_keys}")
        print("[TTS] Beats had empty text; falling back to top-level voiceoverScript/hook.")
        full_tts = fb
        tts_parts = [fb] + [""] * max(0, len(beats) - 1)

    mp3_raw = "voice_continuous.mp3"
    wav_raw = "voice_continuous.wav"
    boundaries = await synth_continuous_tts(full_tts, voice, mp3_raw)
    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_raw, "-ar", str(SR), "-ac", "1", wav_raw],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    voice_samples = read_wav_samples(wav_raw)
    if not voice_samples:
        raise RuntimeError("Decoded TTS WAV has zero audio samples.")
    beat_windows = align_beats_to_audio([p or " " for p in tts_parts], boundaries, voice_samples)

    tail_n = int(SR * 0.85)
    total_n = len(voice_samples) + tail_n
    total_sec = total_n / float(SR)

    loop_bed = build_ambient_loop()
    loop_n = len(loop_bed)
    mixed = [0.0] * total_n
    fade_in_n = int(SR * 0.65)
    fade_out_n = int(SR * 1.15)
    duck_env = 0.0
    block = 240

    for i in range(0, total_n, block):
        end = min(total_n, i + block)
        v_chunk = voice_samples[i:end] if i < len(voice_samples) else []
        rms = math.sqrt(sum(s * s for s in v_chunk) / max(1, len(v_chunk))) / 32767.0 if v_chunk else 0.0
        duck_env = duck_env * 0.88 + rms * 0.12
        bed_gain = 0.20 if duck_env < 0.025 else max(0.085, 0.19 - duck_env * 0.72)

        for k in range(i, end):
            v = voice_samples[k] if k < len(voice_samples) else 0
            f_in = min(1.0, k / float(fade_in_n)) if k < fade_in_n else 1.0
            f_out = min(1.0, (total_n - k) / float(fade_out_n)) if k > total_n - fade_out_n else 1.0
            mixed[k] = v + loop_bed[k % loop_n] * bed_gain * f_in * f_out * 32767.0

    timeline = []
    for idx, (beat, (s0, s1)) in enumerate(zip(beats, beat_windows)):
        end_s = total_sec if idx == len(beats) - 1 else s1
        sfx_kind = str(beat.get("sfx", "")).lower().strip()
        if not sfx_kind:
            sfx_kind = {
                "counter": "coin_roll",
                "chat_fail": "bubble_pop",
                "red_pills": "fail_thud",
                "secret_punch": "whisper_whoosh",
                "vs_split": "pill_pop",
                "checklist": "pill_pop",
                "cta_gift": "chime",
            }.get(beat.get("cardType", ""), "pill_pop")
        sfx_arr = synth_sfx(sfx_kind)
        start_sample = int(s0 * SR)
        for j, sv in enumerate(sfx_arr):
            pos = start_sample + j
            if pos < total_n:
                mixed[pos] += sv * 32767.0 * 0.45

        en_text = (
            beat.get("captionEn")
            or beat.get("narration")
            or beat.get("subtitle")
            or (fallback_script if idx == 0 else "")
        )
        cap_timings = build_caption_timings(en_text, s0, max(0.4, s1 - s0))
        timeline.append({
            "beat": beat,
            "start_s": s0,
            "end_s": end_s,
            "dur_s": max(0.4, end_s - s0),
            "chunks": chunk_timings_smart(cap_timings),
        })

    raw_mix_wav = "mix_raw.wav"
    master_wav = "full_audio.wav"
    write_wav_samples(raw_mix_wav, mixed)

    af = (
        "highpass=f=85,"
        "equalizer=f=220:t=q:w=1.2:g=2.5,"
        "equalizer=f=3200:t=q:w=1.4:g=2.2,"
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

    return master_wav, final_sec, amps, timeline


# ---------------- EXPRESSIVE AVATAR (WITH REAL EYES, SCLERA & CACHED PATCHES) ----------------

POSE_TARGETS = {
    "thumb_point": {
        "le": (222, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (588, 455), "rw": (608, 338), "rh": "thumb_up",
        "r_front": False, "hx": 0, "hy": 0, "look_x": 0, "look_y": 0,
    },
    "arms_up": {
        "le": (196, 378), "lw": (166, 248), "lh": "open",
        "re": (604, 378), "rw": (634, 248), "rh": "open",
        "r_front": False, "hx": 0, "hy": -8, "look_x": 0, "look_y": -1,
    },
    "celebrate": {
        "le": (192, 366), "lw": (158, 232), "lh": "open",
        "re": (608, 366), "rw": (642, 232), "rh": "open",
        "r_front": False, "hx": 0, "hy": -10, "look_x": 0, "look_y": 0,
        "sparkles": True,
    },
    "hand_chest": {
        "le": (222, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (568, 495), "rw": (448, 492), "rh": "open",
        "r_front": True, "hx": -3, "hy": 2, "look_x": 0, "look_y": 0,
    },
    "hands_hips": {
        "le": (176, 510), "lw": (244, 578), "lh": "fist",
        "re": (624, 510), "rw": (556, 578), "rh": "fist",
        "r_front": False, "hx": 0, "hy": 8, "look_x": 0, "look_y": 2,
    },
    "open_palm": {
        "le": (220, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (604, 488), "rw": (648, 396), "rh": "open",
        "r_front": False, "hx": 3, "hy": -2, "look_x": 3, "look_y": -3,
    },
    "high_point": {
        "le": (222, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (592, 366), "rw": (582, 186), "rh": "point_up",
        "r_front": False, "hx": 4, "hy": -6, "look_x": 3, "look_y": -5,
    },
    "wave": {
        "le": (222, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (600, 412), "rw": (636, 266), "rh": "open",
        "r_front": False, "hx": 2, "hy": -4, "look_x": 0, "look_y": 0,
    },
}


def resolve_pose_name(raw_pose):
    p = str(raw_pose or "").lower().strip()
    if p == "point":
        return "thumb_point"
    if p == "chest":
        return "hand_chest"
    return p if p in POSE_TARGETS else "thumb_point"


def interp_pose(prev_name, cur_name, local_t, t_sec, amp):
    a = POSE_TARGETS[resolve_pose_name(prev_name)]
    b = POSE_TARGETS[resolve_pose_name(cur_name)]
    u = ease_out_cubic(local_t / 0.28)
    # Quantize subtle motion during holds so avatar bitmap cache hits heavily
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


def draw_arm(d, pts, width, sleeve_col="#F5B841", shadow_col="#D99B26", ink="#1C1917"):
    ow = width + 10
    d.line(pts, fill=ink, width=ow, joint="curve")
    for px, py in pts:
        r = ow / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=ink)
    d.line(pts, fill=sleeve_col, width=width, joint="curve")
    for px, py in pts:
        r = width / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=sleeve_col)
    wx, wy = pts[-1]
    r2 = width * 0.44
    d.ellipse([wx - r2, wy - r2, wx + r2, wy + r2], fill=shadow_col)


def draw_hand(d, pt, kind="open", skin="#CD8B57", shade="#AD6D3F", ink="#1C1917", flip=1):
    cx, cy = pt
    if kind == "open":
        for dx, dy, h in [(-15, -35, 32), (-5, -44, 40), (6, -42, 38), (16, -32, 28)]:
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
        d.arc([cx - 23, cy - 11, cx + 23, cy + 20], 190, 350, fill=ink, width=6)
        return
    if blink:
        d.arc([cx - 22, cy - 10, cx + 22, cy + 14], 12, 168, fill=ink, width=5)
        return

    if expr == "wow_o":
        rx, ry = 25, 24
    elif expr == "curious_o":
        rx, ry = (23, 22) if is_right else (21, 16)
    elif expr == "sad_frown":
        rx, ry = 21, 18
    elif expr == "focused_smile":
        rx, ry = 22, 15
    else:
        rx, ry = 23, 20

    # Clear white sclera makes eyes & expressions pop on phones
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill="#FFFFFF", outline=ink, width=3)
    pr = 11 if expr == "wow_o" else 10
    gx = max(-(rx - pr - 2), min(rx - pr - 2, look_x))
    gy = max(-(ry - pr - 2), min(ry - pr - 2, look_y))
    px, py = cx + gx, cy + gy
    d.ellipse([px - pr - 2, py - pr - 2, px + pr + 2, py + pr + 2], fill="#3B2314")
    d.ellipse([px - pr + 1, py - pr + 1, px + pr - 1, py + pr - 1], fill=ink)
    # Bright dual catchlight sparkles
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
            d.line([(cx - rx + 1, cy - 4), (cx + rx - 2, cy - ry)], fill=ink, width=4)


def render_avatar_patch(params, expr, mouth_bucket, blink):
    img = Image.new("RGBA", (AV_W, AV_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    oy = params["hy"]
    ox = params["hx"]
    skin = "#CD8B57"
    skin_shade = "#AD6D3F"
    skin_hi = "#DF9F6B"
    ink = "#1C1917"
    hoodie = "#F5B841"
    hoodie_shade = "#D89A24"

    ls = (280 + ox, 442 + oy)
    rs = (520 + ox, 442 + oy)

    draw_arm(d, [ls, params["le"], params["lw"]], 44, hoodie, hoodie_shade, ink)
    if params["lh"] != "relaxed":
        draw_hand(d, params["lw"], params["lh"], skin, skin_shade, ink, flip=1)

    if not params["r_front"]:
        draw_arm(d, [rs, params["re"], params["rw"]], 44, hoodie, hoodie_shade, ink)
        if params["rh"] != "relaxed":
            draw_hand(d, params["rw"], params["rh"], skin, skin_shade, ink, flip=-1)

    if params.get("sparkles"):
        draw_vector_icon(d, "sparkle", 112, 192 + oy, 40, color="#FACC15")
        draw_vector_icon(d, "sparkle", 688, 192 + oy, 40, color="#FACC15")

    # Torso
    tx0, ty0, tx1, ty1 = 248 + ox, 388 + oy, 552 + ox, 650 + oy
    d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=76, fill=hoodie, outline=ink, width=5)
    d.rounded_rectangle([tx0 + 8, ty0 + 48, tx0 + 54, ty1], radius=34, fill=hoodie_shade)
    d.rounded_rectangle([tx1 - 54, ty0 + 48, tx1 - 8, ty1], radius=34, fill=hoodie_shade)
    d.pieslice([344 + ox, 358 + oy, 456 + ox, 434 + oy], 0, 180, fill=hoodie_shade, outline=ink, width=4)
    d.line([(376 + ox, 426 + oy), (372 + ox, 496 + oy)], fill="#FAF6EE", width=6)
    d.line([(424 + ox, 426 + oy), (428 + ox, 496 + oy)], fill="#FAF6EE", width=6)
    d.ellipse([367 + ox, 492 + oy, 377 + ox, 504 + oy], fill="#FAF6EE", outline=ink, width=2)
    d.ellipse([423 + ox, 492 + oy, 433 + ox, 504 + oy], fill="#FAF6EE", outline=ink, width=2)
    draw_vector_icon(d, "shield_logo", 476 + ox, 478 + oy, 56)

    if params["r_front"]:
        draw_arm(d, [rs, params["re"], params["rw"]], 42, hoodie, hoodie_shade, ink)
        draw_hand(d, params["rw"], params["rh"], skin, skin_shade, ink, flip=-1)

    # Neck, ears & head
    d.rectangle([366 + ox, 340 + oy, 434 + ox, 404 + oy], fill=skin_shade, outline=ink, width=4)
    d.ellipse([250 + ox, 226 + oy, 288 + ox, 278 + oy], fill=skin_shade, outline=ink, width=4)
    d.ellipse([512 + ox, 226 + oy, 550 + ox, 278 + oy], fill=skin_shade, outline=ink, width=4)
    d.ellipse([274 + ox, 112 + oy, 526 + ox, 370 + oy], fill=skin, outline=ink, width=5)
    d.ellipse([338 + ox, 132 + oy, 462 + ox, 184 + oy], fill=skin_hi)
    # Soft cheek blush
    d.ellipse([294 + ox, 272 + oy, 340 + ox, 298 + oy], fill=(224, 112, 92, 105))
    d.ellipse([460 + ox, 272 + oy, 506 + ox, 298 + oy], fill=(224, 112, 92, 105))
    d.arc([388 + ox, 250 + oy, 414 + ox, 274 + oy], 15, 165, fill=skin_shade, width=4)

    # Layered hair
    d.pieslice([268 + ox, 90 + oy, 532 + ox, 274 + oy], 178, 362, fill=ink)
    d.ellipse([286 + ox, 86 + oy, 418 + ox, 166 + oy], fill=ink)
    d.ellipse([376 + ox, 82 + oy, 512 + ox, 162 + oy], fill=ink)
    d.arc([330 + ox, 104 + oy, 458 + ox, 148 + oy], 195, 325, fill="#3D3631", width=7)
    d.polygon([(274 + ox, 192 + oy), (292 + ox, 192 + oy), (286 + ox, 244 + oy)], fill=ink)
    d.polygon([(526 + ox, 192 + oy), (508 + ox, 192 + oy), (514 + ox, 244 + oy)], fill=ink)

    # Expressive eyes with sclera + pupils + eyelids
    draw_eye(d, 341 + ox, 238 + oy, expr, blink, params["look_x"], params["look_y"], False, skin, ink)
    draw_eye(d, 459 + ox, 238 + oy, expr, blink, params["look_x"], params["look_y"], True, skin, ink)

    # Clear transparent glasses frames with corner-only highlights (never blocks eyes!)
    d.rounded_rectangle([292 + ox, 204 + oy, 390 + ox, 272 + oy], radius=18, outline=ink, width=7)
    d.rounded_rectangle([410 + ox, 204 + oy, 508 + ox, 272 + oy], radius=18, outline=ink, width=7)
    d.line([(390 + ox, 236 + oy), (410 + ox, 236 + oy)], fill=ink, width=7)
    d.line([(300 + ox, 250 + oy), (310 + ox, 260 + oy)], fill=(255, 255, 255, 130), width=4)
    d.line([(490 + ox, 250 + oy), (500 + ox, 260 + oy)], fill=(255, 255, 255, 130), width=4)

    # Bold expressive eyebrows
    if expr == "sad_frown":
        d.line([(308 + ox, 196 + oy), (372 + ox, 178 + oy)], fill=ink, width=8)
        d.line([(428 + ox, 178 + oy), (492 + ox, 196 + oy)], fill=ink, width=8)
    elif expr == "wow_o":
        d.arc([308 + ox, 162 + oy, 374 + ox, 194 + oy], 185, 355, fill=ink, width=8)
        d.arc([426 + ox, 162 + oy, 492 + ox, 194 + oy], 185, 355, fill=ink, width=8)
    elif expr == "curious_o":
        d.line([(310 + ox, 190 + oy), (372 + ox, 194 + oy)], fill=ink, width=8)
        d.arc([426 + ox, 156 + oy, 492 + ox, 190 + oy], 185, 355, fill=ink, width=8)
    elif expr == "focused_smile":
        d.line([(310 + ox, 188 + oy), (374 + ox, 198 + oy)], fill=ink, width=8)
        d.line([(426 + ox, 198 + oy), (490 + ox, 188 + oy)], fill=ink, width=8)
    else:
        d.arc([310 + ox, 174 + oy, 374 + ox, 200 + oy], 190, 350, fill=ink, width=8)
        d.arc([426 + ox, 174 + oy, 490 + ox, 200 + oy], 190, 350, fill=ink, width=8)

    # Dynamic lip-synced mouth (4 buckets: 0 closed, 1 slight, 2 open O, 3 wide excited)
    mcx, mcy = 400 + ox, 306 + oy
    if expr == "sad_frown" and mouth_bucket <= 1:
        d.arc([mcx - 28, mcy - 4, mcx + 28, mcy + 26], 195, 345, fill=ink, width=7)
    elif expr == "focused_smile" and mouth_bucket == 0:
        d.arc([mcx - 26, mcy - 18, mcx + 30, mcy + 14], 8, 148, fill=ink, width=7)
    elif mouth_bucket == 3:
        d.pieslice([mcx - 40, mcy - 22, mcx + 40, mcy + 36], 0, 180, fill="#7F1D1D", outline=ink, width=4)
        d.pieslice([mcx - 24, mcy + 6, mcx + 24, mcy + 34], 0, 180, fill="#F43F5E")
        d.rectangle([mcx - 26, mcy - 18, mcx + 26, mcy - 8], fill="#FFFFFF")
    elif expr in ("wow_o", "curious_o") or mouth_bucket == 2:
        mr = 18 if expr == "wow_o" else 14
        d.ellipse([mcx - mr, mcy - mr * 0.85, mcx + mr, mcy + mr * 0.85], fill="#7F1D1D", outline=ink, width=4)
    elif mouth_bucket == 1:
        d.ellipse([mcx - 20, mcy - 10, mcx + 20, mcy + 12], fill="#7F1D1D", outline=ink, width=3)
    else:
        d.arc([mcx - 32, mcy - 24, mcx + 32, mcy + 20], 10, 170, fill=ink, width=7)

    # Small clear floating reaction badges matching expression
    if expr == "wow_o":
        d.line([(238 + ox, 152 + oy), (256 + ox, 174 + oy)], fill="#F59E0B", width=7)
        d.line([(228 + ox, 182 + oy), (250 + ox, 188 + oy)], fill="#DC2626", width=7)
    elif expr == "curious_o":
        d.text((222 + ox, 146 + oy), "?", fill="#DC2626", font=load_font(FONT_BOLD, 56), anchor="mm")
    elif expr == "sad_frown":
        # Cartoon sweat drop
        d.polygon([(556 + ox, 166 + oy), (570 + ox, 200 + oy), (542 + ox, 200 + oy)], fill="#38BDF8")
        d.ellipse([542 + ox, 186 + oy, 570 + ox, 214 + oy], fill="#38BDF8", outline="#0284C7", width=3)

    return img


# ---------------- CACHED ROOM, DESK, CARDS & CAPTIONS ----------------

def build_static_room():
    img = Image.new("RGBA", (W, H), "#EBE0C9")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 24], fill="#2C241E")
    d.polygon([(270, 0), (810, 0), (1060, 860), (20, 860)], fill="#F7EEDD")
    d.polygon([(380, 0), (700, 0), (910, 610), (170, 610)], fill="#FCF8EC")
    d.line([(540, 0), (540, 48)], fill="#1F1A17", width=8)
    d.pieslice([488, 34, 592, 86], 180, 360, fill="#241F1B")
    d.ellipse([524, 54, 556, 78], fill="#FEF08A")

    d.rounded_rectangle([38, 968, 404, 998], radius=8, fill="#8F5E38", outline="#5A3920", width=3)
    for col, x1, y1, x2 in [
        ("#C2410C", 60, 858, 90), ("#1D4ED8", 96, 870, 126),
        ("#15803D", 132, 846, 162), ("#D97706", 168, 864, 198),
        ("#7E22CE", 204, 854, 232),
    ]:
        d.rounded_rectangle([x1, y1, x2, 968], radius=4, fill=col, outline="#1C1917", width=2)
        d.rectangle([x1 + 3, y1 + 18, x2 - 3, y1 + 25], fill="#FEF3C7")

    d.polygon([(268, 912), (348, 912), (336, 968), (280, 968)], fill="#C25934", outline="#1C1917", width=2)
    d.rectangle([262, 904, 354, 918], fill="#B04B28", outline="#1C1917", width=2)
    for lx, ly, rx, ry in [(308, 866, 28, 40), (280, 882, 22, 28), (336, 882, 22, 28)]:
        d.ellipse([lx - rx, ly - ry, lx + rx, ly + ry], fill="#15803D", outline="#14532D", width=2)

    d.rounded_rectangle([54, 742, 250, 830], radius=6, fill="#FEF08A", outline="#CA8A04", width=2)
    d.ellipse([142, 734, 162, 754], fill="#DC2626")
    d.text((72, 758), "SkillVault", fill="#1C1917", font=load_font(FONT_BOLD, 21))
    d.text((72, 784), "1 AI system", fill="#57534E", font=load_font(FONT_REG, 19))
    d.text((72, 806), "every day", fill="#57534E", font=load_font(FONT_REG, 19))

    d.rounded_rectangle([722, 740, 1038, 984], radius=12, fill="#1E293B", outline="#7C5234", width=12)
    d.rectangle([734, 752, 1026, 862], fill="#0F1D32")
    d.rectangle([734, 862, 1026, 972], fill="#1B3050")
    d.ellipse([910, 774, 970, 834], fill="#FEF08A")
    d.ellipse([928, 766, 986, 824], fill="#0F1D32")
    d.rectangle([874, 752, 884, 972], fill="#7C5234")
    d.rectangle([734, 858, 1026, 868], fill="#7C5234")

    return img.filter(ImageFilter.GaussianBlur(radius=1.4)).convert("RGB")


def build_static_desk():
    img = Image.new("RGBA", (W, H - 1120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    oy = 1120
    d.rectangle([0, 1264 - oy, W, DESK_Y - oy + 6], fill="#244436")
    d.rectangle([0, DESK_Y - oy, W, H - oy], fill="#8E5B3C")
    d.rectangle([0, DESK_Y - oy, W, DESK_Y - oy + 20], fill="#B68259")
    d.rectangle([0, DESK_Y - oy + 20, W, DESK_Y - oy + 34], fill="#6C4329")
    d.rounded_rectangle([54, 1196 - oy, 140, 1296 - oy], radius=16, fill="#E11D48", outline="#1C1917", width=3)
    d.arc([124, 1214 - oy, 162, 1276 - oy], -90, 90, fill="#E11D48", width=10)
    d.rectangle([58, 1198 - oy, 136, 1210 - oy], fill="#3B1D14")
    d.polygon([(176, 1272 - oy), (336, 1252 - oy), (356, 1292 - oy), (194, 1312 - oy)], fill="#FACC15", outline="#1C1917")
    d.polygon([(176, 1292 - oy), (336, 1272 - oy), (356, 1304 - oy), (194, 1324 - oy)], fill="#DC2626", outline="#1C1917")
    d.rounded_rectangle([730, 1142 - oy, 1044, 1302 - oy], radius=14, fill="#CBD5E1", outline="#475569", width=5)
    d.rounded_rectangle([746, 1158 - oy, 1028, 1286 - oy], radius=8, fill="#0F172A")
    d.text((790, 1172 - oy), "SKILLVAULT", fill="#94A3B8", font=load_font(FONT_BOLD, 18))
    return img


def build_hud_patch(day_num, challenge_goal):
    patch = Image.new("RGBA", (W - 76, 82), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    pw = patch.width
    d.rounded_rectangle([0, 0, pw, 76], radius=38, fill="#1C1917", outline="#3E352F", width=3)
    f_top = load_font(FONT_BOLD, 28)
    d.text((32, 22), f"DAY {day_num}/100", fill="#FACC15", font=f_top)
    bar_x0, bar_x1 = 252, 634
    d.rounded_rectangle([bar_x0, 30, bar_x1, 48], radius=9, fill="#44403C")
    fill_w = max(bar_x0 + 22, bar_x0 + int((bar_x1 - bar_x0) * min(1.0, max(0.05, day_num / 100.0))))
    d.rounded_rectangle([bar_x0, 30, fill_w, 48], radius=9, fill="#F59E0B")
    goal_txt = clean_goal_label(challenge_goal)
    gw = d.textlength(goal_txt, font=f_top)
    d.text((pw - 32 - gw, 22), goal_txt, fill="#FFFFFF", font=f_top)
    return patch


STARS = [(762, 786), (812, 816), (866, 778), (784, 882), (880, 846), (988, 886), (842, 908)]
RNG = random.Random(7)
MOTES = [(RNG.randint(140, 940), RNG.randint(150, 1050), RNG.uniform(0.0, 6.28), RNG.uniform(14.0, 26.0)) for _ in range(10)]


def draw_live_ambient(scene_rgb, t_sec):
    d = ImageDraw.Draw(scene_rgb, "RGBA")
    for idx, (sx, sy) in enumerate(STARS):
        pulse = 0.55 + 0.45 * math.sin(t_sec * 2.8 + idx * 1.4)
        sr = max(2, int(5 * pulse))
        d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill="#FEF9C3" if pulse > 0.72 else "#CBD5E1")
    for mx, my, ph, spd in MOTES:
        y = my - ((t_sec * spd + ph * 20) % 240)
        x = mx + math.sin(t_sec * 0.9 + ph) * 14
        if 140 < y < 1100:
            d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(255, 248, 210, 90))


def draw_live_desk_overlays(scene_rgb, t_sec, laptop_top, laptop_bottom, status_ok):
    d = ImageDraw.Draw(scene_rgb, "RGBA")
    for idx in range(2):
        wy = int((t_sec * 26 + idx * 24) % 42)
        sx = 84 + idx * 24 + int(math.sin(t_sec * 3.0 + idx) * 6)
        d.line([(sx, 1190 - wy), (sx + 6, 1168 - wy)], fill=(255, 255, 255, 115), width=4)
    led_col = "#4ADE80" if status_ok else "#F87171"
    if (int(t_sec * 2) % 2) == 0:
        d.ellipse([763, 1175, 781, 1193], fill=led_col)
    else:
        d.ellipse([765, 1177, 779, 1191], fill=led_col)
    d.text((766, 1206), strip_price_and_fire(laptop_top)[:14] or "SKILLVAULT", fill="#FFFFFF", font=load_font(FONT_BOLD, 24))
    d.text((766, 1238), strip_price_and_fire(laptop_bottom)[:14] or "READY!", fill=led_col, font=load_font(FONT_BOLD, 24))


def build_card_patch(beat, phase, day_num, keyword):
    ctype = str(beat.get("cardType", "vs_split")).lower().strip()
    cw, ch = 1000, 590
    patch = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    x0, y0, x1, y1 = 14, 10, 986, 558
    mid_x = cw // 2
    d.rounded_rectangle([x0, y0 + 14, x1, y1 + 14], radius=34, fill=(18, 13, 9, 72))
    d.rounded_rectangle([x0, y0, x1, y1], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)

    badge_txt = (strip_price_and_fire(beat.get("cardBadge", "SKILLVAULT")) or "SKILLVAULT").upper()
    f_badge = load_font(FONT_BOLD, 24)
    bw = d.textlength(badge_txt, font=f_badge)
    d.rounded_rectangle([x0 + 36, y0 + 32, x0 + 36 + bw + 40, y0 + 82], radius=24, fill="#1C1917")
    d.text((x0 + 56, y0 + 44), badge_txt, fill="#FACC15", font=f_badge)

    stat_raw = strip_price_and_fire(beat.get("bigStat", ""))
    left_txt = strip_price_and_fire(beat.get("leftPill", ""))
    right_txt = strip_price_and_fire(beat.get("rightPill", ""))

    if ctype == "counter":
        disp_stat = stat_raw or "STEP-BY-STEP"
        m = re.search(r"(\d[\d,]*)", disp_stat)
        if m and phase["counter_p"] < 1.0:
            raw_num = int(m.group(1).replace(",", ""))
            ep = ease_out_cubic(phase["counter_p"])
            cur_val = max(1, int(raw_num * ep))
            disp_stat = disp_stat[:m.start()] + f"{cur_val:,}" + disp_stat[m.end():]
        f_stat = fit_font(d, disp_stat, x1 - x0 - 200, (104, 88, 72, 58))
        d.text((mid_x, y0 + 190), disp_stat, fill="#DC2626", font=f_stat, anchor="mm")
        sp_scale = phase["pulse"]
        draw_vector_icon(d, "sparkle", x0 + 92, y0 + 190, 44, color="#F5B841", scale=sp_scale)
        draw_vector_icon(d, "sparkle", x1 - 92, y0 + 190, 44, color="#F5B841", scale=sp_scale)
        f_sub = load_font(FONT_BOLD, 37)
        for idx, line in enumerate(wrap_px(d, left_txt or "Copy-paste system inside", f_sub, x1 - x0 - 110, max_lines=2)):
            d.text((mid_x, y0 + 306 + idx * 48), line, fill="#1E293B", font=f_sub, anchor="mm")
        if right_txt:
            f_pill = fit_font(d, right_txt, x1 - x0 - 160, (31, 27, 24))
            pw = d.textlength(right_txt, font=f_pill)
            px0 = mid_x - pw / 2 - 34
            d.rounded_rectangle([px0, y0 + 412, px0 + pw + 68, y0 + 480], radius=34, fill="#15803D")
            d.text((mid_x, y0 + 446), right_txt, fill="#FFFFFF", font=f_pill, anchor="mm")

    elif ctype == "chat_fail":
        f_bub = load_font(FONT_BOLD, 33)
        u_lines = wrap_px(d, left_txt, f_bub, 610, max_lines=2)
        uh = 56 + max(1, len(u_lines)) * 42
        d.rounded_rectangle([x0 + 40, y0 + 124, x0 + 700, y0 + 124 + uh], radius=26, fill="#6D28D9")
        d.text((x0 + 68, y0 + 140), "YOU:", fill="#DDD6FE", font=load_font(FONT_BOLD, 20))
        for li, ltxt in enumerate(u_lines):
            d.text((x0 + 68, y0 + 168 + li * 42), ltxt, fill="#FFFFFF", font=f_bub)
        if phase["show_second"]:
            r_lines = wrap_px(d, right_txt, f_bub, 630, max_lines=3)
            rh = 58 + max(1, len(r_lines)) * 42
            ry = y0 + 154 + uh
            d.rounded_rectangle([x1 - 710, ry, x1 - 40, ry + rh], radius=26, fill="#E5E7EB", outline="#CBD5E1", width=3)
            d.text((x1 - 680, ry + 14), "RESULT:", fill="#64748B", font=load_font(FONT_BOLD, 20))
            for li, ltxt in enumerate(r_lines):
                d.text((x1 - 680, ry + 42 + li * 42), ltxt, fill="#1E293B", font=f_bub)

    elif ctype == "red_pills":
        if stat_raw:
            f_stat = fit_font(d, stat_raw, x1 - x0 - 120, (68, 56, 48))
            d.text((mid_x, y0 + 156), stat_raw, fill="#1C1917", font=f_stat, anchor="mm")
        f_pill = fit_font(d, left_txt or " ", x1 - x0 - 250, (36, 32, 28))
        d.rounded_rectangle([x0 + 54, y0 + 236, x1 - 54, y0 + 344], radius=26, fill="#BE123C")
        draw_vector_icon(d, "cross", x0 + 114, y0 + 290, 48, color="#FFFFFF", bg="#9F1239")
        d.text((x0 + 162, y0 + 290), left_txt[:28], fill="#FFFFFF", font=f_pill, anchor="lm")
        if phase["show_second"]:
            f_p2 = fit_font(d, right_txt or " ", x1 - x0 - 250, (36, 32, 28))
            d.rounded_rectangle([x0 + 54, y0 + 372, x1 - 54, y0 + 480], radius=26, fill="#991B1B")
            draw_vector_icon(d, "warning", x0 + 114, y0 + 426, 48, color="#FACC15")
            d.text((x0 + 162, y0 + 426), right_txt[:28], fill="#FEF08A", font=f_p2, anchor="lm")

    elif ctype == "secret_punch":
        if left_txt:
            d.text((mid_x, y0 + 186), left_txt, fill="#475569", font=fit_font(d, left_txt, x1 - x0 - 100, (42, 36, 30)), anchor="mm")
        if stat_raw:
            d.text((mid_x, y0 + 294), stat_raw, fill="#DC2626", font=fit_font(d, stat_raw, x1 - x0 - 100, (92, 76, 62, 50)), anchor="mm")
        d.rounded_rectangle([mid_x - 170, y0 + 378, mid_x + 170, y0 + 390], radius=6, fill="#F5B841")
        if right_txt:
            d.text((mid_x, y0 + 440), right_txt, fill="#1E293B", font=fit_font(d, right_txt, x1 - x0 - 100, (34, 29, 25)), anchor="mm")

    elif ctype == "checklist":
        raw_items = beat.get("listItems")
        items = [strip_price_and_fire(x) for x in raw_items if strip_price_and_fire(x)][:5] if isinstance(raw_items, list) else []
        n = len(items)
        if n > 0:
            row_h = 62 if n >= 5 else 72
            gap = 11 if n >= 5 else 15
            f_row = load_font(FONT_BOLD, 28 if n >= 5 else 31)
            show_n = phase["list_n"]
            for idx in range(min(n, show_n)):
                itxt = items[idx]
                ry = y0 + 104 + idx * (row_h + gap)
                d.rounded_rectangle([x0 + 40, ry, x1 - 40, ry + row_h], radius=18, fill="#FFFFFF", outline="#E2D8C3", width=3)
                ncx, ncy = x0 + 80, ry + row_h // 2
                nr = (row_h - 16) // 2
                d.ellipse([ncx - nr, ncy - nr, ncx + nr, ncy + nr], fill="#F5B841")
                d.text((ncx, ncy), str(idx + 1), fill="#1C1917", font=load_font(FONT_BOLD, 25), anchor="mm")
                disp = wrap_px(d, itxt, f_row, x1 - x0 - 180, max_lines=1)
                d.text((x0 + 122, ncy), disp[0] if disp else itxt, fill="#1C1917", font=f_row, anchor="lm")
            d.text((mid_x, y1 - 36), "Save & share this checklist", fill="#64748B", font=load_font(FONT_BOLD, 24), anchor="mm")

    elif ctype == "cta_gift":
        draw_vector_icon(d, "gift", x1 - 88, y0 + 68, 66, color="#DC2626")
        # Strictly keyword ONLY (no fire emoji, no "OR", no price)
        kw_label = f'COMMENT "{keyword}"'
        f_kw = fit_font(d, kw_label, x1 - x0 - 150, (64, 56, 50, 44, 38, 34))
        kw_w = d.textlength(kw_label, font=f_kw)
        pad_x = 58
        box_w = min(x1 - x0 - 80, kw_w + pad_x * 2)
        glow_w = int(5 + (phase["pulse"] - 0.9) * 18)
        d.rounded_rectangle(
            [mid_x - box_w / 2, y0 + 126, mid_x + box_w / 2, y0 + 258],
            radius=38, fill="#1C1917", outline="#FACC15", width=max(5, glow_w),
        )
        d.text((mid_x, y0 + 192), kw_label, fill="#FACC15", font=f_kw, anchor="mm")

        sub_line = f'Drop "{keyword}" in the comments below'
        d.text((mid_x, y0 + 302), sub_line, fill="#1E293B", font=fit_font(d, sub_line, x1 - x0 - 90, (33, 29, 25)), anchor="mm")

        if phase["show_second"]:
            d.rounded_rectangle([x0 + 96, y0 + 346, x1 - 96, y0 + 422], radius=38, fill="#15803D")
            draw_vector_icon(d, "check", x0 + 146, y0 + 384, 42, color="#FFFFFF", bg="#166534")
            d.text((mid_x + 22, y0 + 384), "Exact link sent straight to your DM", fill="#FFFFFF", font=load_font(FONT_BOLD, 30), anchor="mm")

        foot = f"Day {day_num}/100  •  Follow for Day {day_num + 1}"
        d.text((mid_x, y0 + 480), foot, fill="#64748B", font=load_font(FONT_BOLD, 28), anchor="mm")

    else:  # vs_split
        if stat_raw:
            d.text((mid_x, y0 + 144), stat_raw, fill="#0F172A", font=fit_font(d, stat_raw, x1 - x0 - 110, (56, 48, 42)), anchor="mm")
        d.rounded_rectangle([x0 + 36, y0 + 196, mid_x - 14, y1 - 54], radius=24, fill="#BE123C")
        d.rounded_rectangle([mid_x + 14, y0 + 196, x1 - 36, y1 - 54], radius=24, fill="#15803D")
        draw_vector_icon(d, "cross", x0 + 88, y0 + 246, 42, color="#FFFFFF", bg="#9F1239")
        draw_vector_icon(d, "check", mid_x + 66, y0 + 246, 42, color="#FFFFFF", bg="#166534")
        f_p = load_font(FONT_BOLD, 32)
        for li, ln in enumerate(wrap_px(d, left_txt, f_p, 385, max_lines=3)):
            d.text((x0 + 62, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)
        for li, ln in enumerate(wrap_px(d, right_txt, f_p, 385, max_lines=3)):
            d.text((mid_x + 40, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)

    return patch


def build_caption_patch(active_chunk, local_idx, keyword):
    words = [item[2] for item in active_chunk]
    pw, ph = 960, 210
    patch = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(patch)
    f_sub = load_font(FONT_BOLD, 43)
    space_w = d.textlength(" ", font=f_sub)

    max_line_w = 840
    lines, cur, cur_w = [], [], 0
    for idx, w in enumerate(words):
        ww = d.textlength(w, font=f_sub)
        add_w = ww if not cur else space_w + ww
        if cur and cur_w + add_w > max_line_w and len(lines) == 0:
            lines.append(cur)
            cur = [(idx, w, ww)]
            cur_w = ww
        else:
            cur.append((idx, w, ww))
            cur_w += add_w
    if cur:
        lines.append(cur)

    line_h = 66
    box_h = 44 + len(lines) * line_h
    d.rounded_rectangle(
        [12, 8, pw - 12, 8 + box_h],
        radius=26,
        fill=(24, 18, 14, 242),
        outline=(92, 76, 62, 230),
        width=3,
    )

    kw_low = keyword.lower()
    for r_i, line in enumerate(lines):
        total_w = sum(item[2] for item in line) + space_w * max(0, len(line) - 1)
        x = (pw - total_w) / 2
        y = 30 + r_i * line_h
        for idx, w, ww in line:
            is_kw = kw_low and kw_low in re.sub(r"[^a-z0-9_]", "", w.lower())
            if idx == local_idx:
                d.rounded_rectangle([x - 10, y - 6, x + ww + 10, y + 52], radius=14, fill="#FACC15")
                d.text((x, y - 2), w, fill="#1C1917", font=f_sub)
            elif is_kw:
                d.rounded_rectangle([x - 8, y - 4, x + ww + 8, y + 50], radius=12, outline="#F5B841", width=3)
                d.text((x, y), w, fill="#FACC15", font=f_sub)
            else:
                d.text((x, y), w, fill="#FFFFFF", font=f_sub)
            x += ww + space_w
    return patch


def generate_cover(room_static, desk_static, hud_patch, day_num, headline, keyword, fallback_title):
    cov = room_static.copy()
    draw_live_ambient(cov, 1.2)
    av = render_avatar_patch(POSE_TARGETS["celebrate"], "grin_squint", 0, False)
    cov.paste(av, (AV_X, AV_Y), av)
    cov.paste(desk_static, (0, 1120), desk_static)
    draw_live_desk_overlays(cov, 0.4, "SKILLVAULT", "READY NOW", True)
    cov.paste(hud_patch, (38, 60), hud_patch)
    d = ImageDraw.Draw(cov)
    d.rounded_rectangle([54, 162, W - 54, 710], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)
    clean_hl = strip_price_and_fire(headline) or strip_price_and_fire(fallback_title) or "STEP-BY-STEP GUIDE"
    f_h = load_font(FONT_BOLD, 58)
    for i, line in enumerate(wrap_px(d, clean_hl.upper(), f_h, W - 190, max_lines=3)):
        d.text((96, 212 + i * 74), line, fill="#0F172A", font=f_h)
    d.rounded_rectangle([88, 494, W // 2 - 14, 668], radius=24, fill="#BE123C")
    d.rounded_rectangle([W // 2 + 14, 494, W - 88, 668], radius=24, fill="#15803D")
    f_p = load_font(FONT_BOLD, 34)
    d.text((120, 534), "OLD WAY =", fill="#FFFFFF", font=f_p)
    d.text((120, 580), "NO SYSTEM", fill="#FEF08A", font=f_p)
    d.text((W // 2 + 46, 534), "THIS KIT =", fill="#FFFFFF", font=f_p)
    d.text((W // 2 + 46, 580), "FULL SYSTEM", fill="#FEF08A", font=f_p)
    # Keyword-only CTA bar (no fire emoji, no price)
    cta = f'COMMENT "{keyword}" FOR LINK'
    f_c = fit_font(d, cta, W - 230, (42, 38, 34, 30))
    d.rounded_rectangle([84, 1380, W - 84, 1492], radius=36, fill="#1C1917", outline="#FACC15", width=5)
    d.text((W // 2, 1436), cta, fill="#FACC15", font=f_c, anchor="mm")
    os.makedirs("output", exist_ok=True)
    cov.save("output/cover.jpg", "JPEG", quality=93)


async def main():
    t0 = time.time()
    raw_env = os.environ.get("REEL_PAYLOAD", "{}").strip()
    data = json.loads(raw_env) if raw_env else {}

    product_title = clean_en(data.get("productTitle", ""))
    keyword = clean_keyword(data.get("dmKeyword", ""))
    raw_beats = data.get("beats")
    fallback_script = clean_tts(
        data.get("voiceoverScript")
        or data.get("voiceover")
        or data.get("script")
        or data.get("hook")
        or ""
    )
    print(f"[DIAG] Payload keys: {sorted(list(data.keys()))}")

    if not product_title or not keyword or not isinstance(raw_beats, list) or not raw_beats:
        raise ValueError(
            "Missing real PRODUCTS spreadsheet fields in REEL_PAYLOAD "
            "(required: productTitle, dmKeyword, beats). "
            "Run through Agent 2 or paste a valid product JSON payload."
        )

    day_num = int(data.get("challengeDay") or compute_default_day())
    lang_mode = str(data.get("langMode", "TENGLISH")).upper().strip()
    voice = data.get("voiceId") or ("te-IN-MohanNeural" if lang_mode in ("TENGLISH", "TELUGU") else "en-IN-PrabhatNeural")
    challenge_goal = clean_goal_label(data.get("challengeGoal", "Rs.1.5L challenge"))
    cover_headline = data.get("coverHeadline") or product_title

    beats = []
    for i, b in enumerate(raw_beats):
        nb = dict(b) if isinstance(b, dict) else {"narration": str(b)}
        lt = strip_price_and_fire(nb.get("laptopText", ""))
        if not nb.get("laptopTop"):
            if ":" in lt:
                p1, p2 = lt.split(":", 1)
                nb["laptopTop"], nb["laptopBottom"] = p1.strip()[:14], p2.strip()[:14]
            else:
                nb["laptopTop"] = "SKILLVAULT"
                nb["laptopBottom"] = lt[:14] if lt else "READY NOW"
        nb["pose"] = resolve_pose_name(nb.get("pose"))
        beats.append(nb)

    wav_path, total_sec, amps, timeline = await build_master_audio(beats, fallback_script, voice)
    total_frames = max(FPS * 4, int(total_sec * FPS))
    print(f"[RENDER] Audio={total_sec:.2f}s  Frames={total_frames}  (TTS ready in {time.time() - t0:.1f}s)")

    room_static = build_static_room()
    desk_static = build_static_desk()
    hud_patch = build_hud_patch(day_num, challenge_goal)
    generate_cover(room_static, desk_static, hud_patch, day_num, cover_headline, keyword, product_title)

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-",
            "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", "-shortest",
            "output/reel.mp4",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log_file,
    )

    dim_cur, zoom_cur, t_idx = 0.0, 1.0, 0
    prev_pose = "thumb_point"
    av_cache_key, av_patch = None, None
    card_cache_key, card_patch = None, None
    cap_cache_key, cap_patch = None, None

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

        wants_dim = bool(beat.get("dimRoom")) or str(beat.get("emotion", "")).lower() in ("whisper", "warm_whisper")
        dim_cur += ((1.0 if wants_dim else 0.0) - dim_cur) * 0.14
        zoom_cur += ((1.045 if wants_dim else 1.0) - zoom_cur) * 0.12

        cur_pose = beat.get("pose", "thumb_point")
        if t_idx == 0 and local_t > 1.7:
            prev_pose, cur_pose = "thumb_point", "arms_up"
        if t_idx == len(timeline) - 1 and seg["dur_s"] - local_t < 1.8:
            prev_pose, cur_pose = beat.get("pose", "wave"), "arms_up"

        amp = amps[f_idx] if f_idx < len(amps) else 0.0
        mouth_bucket = 3 if amp > 0.52 else (2 if amp > 0.28 else (1 if amp > 0.12 else 0))
        blink = (f_idx % 74) in (0, 1, 2)
        p_params = interp_pose(prev_pose, cur_pose, local_t, t_sec, amp)
        bob_y = int(math.sin(t_sec * 2.5) * 4.0)

        a_key = (
            p_params["le"], p_params["lw"], p_params["re"], p_params["rw"],
            p_params["lh"], p_params["rh"], p_params["hx"], p_params["hy"],
            p_params["look_x"], p_params["look_y"], p_params["sparkles"],
            beat.get("expression", "happy_d"), mouth_bucket, blink,
        )
        if a_key != av_cache_key:
            av_cache_key = a_key
            av_patch = render_avatar_patch(p_params, beat.get("expression", "happy_d"), mouth_bucket, blink)

        scene = room_static.copy()
        draw_live_ambient(scene, t_sec)
        scene.paste(av_patch, (AV_X, AV_Y + bob_y), av_patch)
        scene.paste(desk_static, (0, 1120), desk_static)
        status_ok = bool(beat.get("statusOk", "fail" not in ctype and "red" not in ctype))
        draw_live_desk_overlays(scene, t_sec, beat.get("laptopTop", "SKILLVAULT"), beat.get("laptopBottom", "READY NOW"), status_ok)

        if zoom_cur > 1.003:
            nw, nh = int(W / zoom_cur), int(H / zoom_cur)
            left, top = (W - nw) // 2, (H - nh) // 2
            scene = scene.crop((left, top, left + nw, top + nh)).resize((W, H), Image.Resampling.BILINEAR)
        if dim_cur > 0.02:
            scene = ImageEnhance.Brightness(scene).enhance(1.0 - 0.22 * dim_cur)

        scene.paste(hud_patch, (38, 60), hud_patch)

        # Cached card patch (rebuilds only when animation phase changes)
        n_items = len(beat.get("listItems") or []) if ctype == "checklist" else 0
        step_gap = (seg["dur_s"] * 0.56) / max(1, n_items) if n_items else 1.0
        list_n = min(n_items, int(local_t / max(0.05, step_gap * 0.72)) + 1) if n_items else 0
        counter_p = round(min(1.0, local_t / 0.85), 2) if ctype == "counter" else 1.0
        pulse_val = round(0.92 + 0.14 * math.sin(t_sec * 5.0), 2) if ctype in ("counter", "cta_gift") else 1.0
        show_second = local_t >= 0.28
        c_key = (t_idx, counter_p, show_second, list_n, pulse_val)
        if c_key != card_cache_key:
            card_cache_key = c_key
            card_patch = build_card_patch(
                beat,
                {"counter_p": counter_p, "show_second": show_second, "list_n": list_n, "pulse": pulse_val},
                day_num,
                keyword,
            )
        slide_y = int((1.0 - ease_out_cubic(local_t / 0.22)) * 24)
        scene.paste(card_patch, (40, 152 + slide_y), card_patch)

        # Cached karaoke caption patch (rebuilds only when active word changes)
        chunks = seg["chunks"]
        if chunks:
            active_ci = len(chunks) - 1
            for ci, ch in enumerate(chunks):
                if t_sec <= ch[-1][1] + 0.12:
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
                cap_patch = build_caption_patch(active_chunk, local_wi, keyword)
            scene.paste(cap_patch, (60, 1360), cap_patch)

        proc.stdin.write(scene.tobytes())

    proc.stdin.close()
    rc = proc.wait()
    log_file.close()
    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            tail = lf.read()[-1200:]
        raise RuntimeError(f"FFmpeg failed ({rc}):\n{tail}")
    print(f"[RENDER] Complete in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
