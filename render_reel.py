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
import urllib.error
import urllib.request
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
FPS = 24
SR = 24000
DESK_Y = 1272
AV_X, AV_Y = 140, 680
AV_W, AV_H = 800, 620
SS = 1.5  # 1.5x supersampling for crisp vector-smooth avatar edges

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


def clean_price_num(raw_price):
    s = re.sub(r"(?i)(rs\.?|inr|\u20b9|,|\s)", "", str(raw_price or "")).strip()
    return s


def format_price(price_num):
    return f"\u20b9{price_num}" if HAS_RUPEE else f"Rs.{price_num}"


def clean_keyword(raw_kw):
    return re.sub(r"[^A-Za-z0-9_]", "", str(raw_kw or "").strip()).upper()


def clean_tts(text):
    if not text:
        return ""
    s = re.sub(r"\[[^\]]*\]", "", str(text))
    s = re.sub(r"\s+", " ", s).strip()
    return s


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
    elif kind == "flame":
        outer = [
            (cx, cy - r * 0.94), (cx + r * 0.56, cy - r * 0.12),
            (cx + r * 0.64, cy + r * 0.44), (cx, cy + r * 0.92),
            (cx - r * 0.64, cy + r * 0.44), (cx - r * 0.54, cy - r * 0.12),
        ]
        mid = [
            (cx, cy - r * 0.48), (cx + r * 0.38, cy + r * 0.20),
            (cx, cy + r * 0.72), (cx - r * 0.38, cy + r * 0.20),
        ]
        inner = [
            (cx, cy - r * 0.10), (cx + r * 0.20, cy + r * 0.32),
            (cx, cy + r * 0.60), (cx - r * 0.20, cy + r * 0.32),
        ]
        d.polygon(outer, fill="#DC2626")
        d.polygon(mid, fill="#F97316")
        d.polygon(inner, fill="#FEF08A")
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


def draw_flame_badge(d, cx, cy, radius=40, pulse=1.0):
    rr = radius * pulse
    d.ellipse([cx - rr - 6, cy - rr - 6, cx + rr + 6, cy + rr + 6], fill=(249, 115, 22, 85))
    d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill="#FEF3C7", outline="#EA580C", width=5)
    draw_vector_icon(d, "flame", cx, cy + 2, rr * 1.38)


# ---------------- AUDIO: GEMINI TTS + EDGE-TTS FALLBACK + DEEP AMBIENT BED ----------------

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
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Puck").strip() or "Puck"
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts:generateContent"
        payload = {
            "contents": [{"parts": [{"text": full_text}]}],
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

    # Fallback: edge-tts with real error logging so nothing fails silently
    sig = inspect.signature(edge_tts.Communicate.__init__)
    last_err = None
    for attempt in range(3):
        try:
            kwargs = {"rate": "+5%", "pitch": "+0Hz", "volume": "+0%"}
            if attempt == 0 and "boundary" in sig.parameters:
                kwargs["boundary"] = "SentenceBoundary"
            comm = edge_tts.Communicate(full_text, voice, **kwargs)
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
    targets = []
    cum = 0.0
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

    splits = []
    prev = 0.0
    for idx, tgt in enumerate(targets):
        min_t = prev + 0.9
        max_t = speech_dur - (n - 1 - idx) * 0.85
        chosen = None

        if sent_starts:
            cands = [st for st in sent_starts if min_t <= st <= max_t and abs(st - tgt) <= 2.8]
            if cands:
                chosen = min(cands, key=lambda s: abs(s - tgt))

        if chosen is None and rms_curve:
            lo = max(min_t, tgt - 1.7)
            hi = min(max_t, tgt + 1.7)
            valley_cands = [x for x in rms_curve if lo <= x[0] <= hi]
            if valley_cands:
                chosen = min(valley_cands, key=lambda x: x[1])[0]

        if chosen is None:
            chosen = max(min_t, min(max_t, tgt))

        splits.append(chosen)
        prev = chosen

    windows = []
    cur = 0.0
    for sp in splits:
        windows.append((cur, sp))
        cur = sp
    windows.append((cur, speech_dur))
    return windows


def build_ambient_loop():
    """Synthesize a rich, warm 8-second lo-fi chord + sub-bass bed (zero static, zero clicks)."""
    loop_sec = 8.0
    loop_n = int(SR * loop_sec)
    chords = [
        (87.31, 174.61, 220.00, 261.63, 329.63),  # Fmaj7
        (98.00, 196.00, 246.94, 293.66, 329.63),  # G6
        (82.41, 164.81, 196.00, 246.94, 329.66),  # Em7
        (110.00, 220.00, 261.63, 329.63, 392.00), # Am7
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

            sub = math.sin(2.0 * math.pi * sub_f * t) * 0.30 * fade_edge
            pad = 0.0
            for pf in pad_fs:
                pad += math.sin(2.0 * math.pi * pf * t) * 0.085
            pad *= pad_env * (0.9 + 0.1 * math.sin(2.0 * math.pi * 0.75 * t))

            t_local = t % 0.5
            pluck_f = pad_fs[int(t / 0.5) % len(pad_fs)]
            pluck = math.sin(2.0 * math.pi * pluck_f * t) * math.exp(-t_local * 7.5) * 0.08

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
    words = [w for w in clean_en(en_text).split(" ") if w]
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


async def build_master_audio(beats, voice):
    tts_parts = []
    for b in beats:
        part = clean_tts(b.get("ttsText") or "")
        if not part:
            part = clean_tts(b.get("captionEn") or b.get("narration") or "")
        if part and part[-1] not in ".?!":
            part += "."
        tts_parts.append(part)
    full_tts = " ".join(p for p in tts_parts if p)

    mp3_raw = "voice_continuous.mp3"
    wav_raw = "voice_continuous.wav"
    boundaries = await synth_continuous_tts(full_tts, voice, mp3_raw)
    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_raw, "-ar", str(SR), "-ac", "1", wav_raw],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    voice_samples = read_wav_samples(wav_raw)
    beat_windows = align_beats_to_audio(tts_parts, boundaries, voice_samples)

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
            b_val = loop_bed[k % loop_n] * bed_gain * f_in * f_out * 32767.0
            mixed[k] = v + b_val

    timeline = []
    for idx, (beat, (s0, s1)) in enumerate(zip(beats, beat_windows)):
        is_last = idx == len(beats) - 1
        end_s = total_sec if is_last else s1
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

        en_text = clean_en(beat.get("captionEn") or beat.get("narration") or "")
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


# ---------------- SUPERSAMPLED AVATAR + SMOOTH ARTICULATED POSES ----------------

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
        "r_front": False, "hx": 3, "hy": -2, "look_x": 3, "look_y": -2,
    },
    "high_point": {
        "le": (222, 515), "lw": (236, 610), "lh": "relaxed",
        "re": (592, 366), "rw": (582, 186), "rh": "point_up",
        "r_front": False, "hx": 4, "hy": -6, "look_x": 3, "look_y": -6,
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
    u = ease_out_cubic(local_t / 0.30)

    out = {
        "le": (lerp(a["le"][0], b["le"][0], u), lerp(a["le"][1], b["le"][1], u)),
        "lw": (lerp(a["lw"][0], b["lw"][0], u), lerp(a["lw"][1], b["lw"][1], u)),
        "re": (lerp(a["re"][0], b["re"][0], u), lerp(a["re"][1], b["re"][1], u)),
        "rw": (lerp(a["rw"][0], b["rw"][0], u), lerp(a["rw"][1], b["rw"][1], u)),
        "lh": b["lh"] if u >= 0.45 else a["lh"],
        "rh": b["rh"] if u >= 0.45 else a["rh"],
        "r_front": b["r_front"] if u >= 0.45 else a["r_front"],
        "hx": lerp(a["hx"], b["hx"], u),
        "hy": lerp(a["hy"], b["hy"], u) - amp * 5.0,
        "look_x": lerp(a["look_x"], b["look_x"], u),
        "look_y": lerp(a["look_y"], b["look_y"], u),
        "sparkles": cur_name == "celebrate",
    }

    if cur_name == "wave":
        wx = math.sin(t_sec * 11.5) * 26.0
        out["rw"] = (out["rw"][0] + wx, out["rw"][1] + math.cos(t_sec * 11.5) * 5.0)
    elif cur_name in ("high_point", "thumb_point"):
        out["rw"] = (out["rw"][0], out["rw"][1] - amp * 12.0)
    elif cur_name in ("arms_up", "celebrate"):
        lift = math.sin(t_sec * 6.0) * 6.0 + amp * 8.0
        out["lw"] = (out["lw"][0], out["lw"][1] - lift)
        out["rw"] = (out["rw"][0], out["rw"][1] - lift)
    return out


def draw_ss_arm(d, pts, width, sleeve_col="#F5B841", shadow_col="#D99B26", ink="#1C1917"):
    sp = [(p[0] * SS, p[1] * SS) for p in pts]
    w = int(width * SS)
    ow = w + int(10 * SS)
    d.line(sp, fill=ink, width=ow, joint="curve")
    for px, py in sp:
        r = ow / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=ink)
    d.line(sp, fill=sleeve_col, width=w, joint="curve")
    for px, py in sp:
        r = w / 2.0
        d.ellipse([px - r, py - r, px + r, py + r], fill=sleeve_col)
    wx, wy = sp[-1]
    r2 = w * 0.44
    d.ellipse([wx - r2, wy - r2, wx + r2, wy + r2], fill=shadow_col)


def draw_ss_hand(d, pt, kind="open", skin="#C98755", shade="#B07245", ink="#1C1917", flip=1):
    cx, cy = pt[0] * SS, pt[1] * SS
    s = SS
    if kind == "open":
        for dx, dy, h in [(-15, -35, 32), (-5, -44, 40), (6, -42, 38), (16, -32, 28)]:
            d.rounded_rectangle(
                [cx + (dx - 6) * s, cy + dy * s, cx + (dx + 6) * s, cy + (dy + h) * s],
                radius=6 * s, fill=skin, outline=ink, width=int(3.2 * s),
            )
        d.ellipse([cx + (-26 * flip - 9) * s, cy - 10 * s, cx + (-26 * flip + 13) * s, cy + 12 * s],
                  fill=skin, outline=ink, width=int(3.2 * s))
    elif kind == "point_up":
        for dx in [-14, 0, 12]:
            d.ellipse([cx + (dx - 8) * s, cy - 14 * s, cx + (dx + 8) * s, cy + 6 * s],
                      fill=shade, outline=ink, width=int(3 * s))
        d.rounded_rectangle([cx - 9 * s, cy - 68 * s, cx + 9 * s, cy - 2 * s],
                            radius=9 * s, fill=skin, outline=ink, width=int(3.5 * s))
        d.ellipse([cx + (-24 * flip - 8) * s, cy - 12 * s, cx + (-24 * flip + 12) * s, cy + 10 * s],
                  fill=skin, outline=ink, width=int(3.2 * s))
    elif kind == "thumb_up":
        d.rounded_rectangle([cx - 22 * s, cy - 10 * s, cx + 22 * s, cy + 20 * s],
                            radius=10 * s, fill=skin, outline=ink, width=int(3.5 * s))
        d.rounded_rectangle([cx - 9 * s, cy - 52 * s, cx + 9 * s, cy - 2 * s],
                            radius=9 * s, fill=skin, outline=ink, width=int(3.5 * s))
    elif kind == "fist":
        d.ellipse([cx - 24 * s, cy - 20 * s, cx + 24 * s, cy + 20 * s],
                  fill=skin, outline=ink, width=int(3.8 * s))
        return

    d.ellipse([cx - 22 * s, cy - 18 * s, cx + 22 * s, cy + 20 * s],
              fill=skin, outline=ink, width=int(3.5 * s))
    d.ellipse([cx - 17 * s, cy - 14 * s, cx + 17 * s, cy + 15 * s], fill=skin)


def render_avatar_patch(params, expr, mouth_open, blink, t_sec):
    cw, ch = int(AV_W * SS), int(AV_H * SS)
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    bob = math.sin(t_sec * 2.5) * 3.8
    oy = bob + params["hy"]
    ox = params["hx"]

    skin = "#CD8B57"
    skin_shade = "#AD6D3F"
    skin_hi = "#DF9F6B"
    ink = "#1C1917"
    hoodie = "#F5B841"
    hoodie_shade = "#D89A24"
    s = SS

    ls = (280 + ox, 442 + oy)
    rs = (520 + ox, 442 + oy)

    draw_ss_arm(d, [ls, params["le"], params["lw"]], 44, hoodie, hoodie_shade, ink)
    if params["lh"] != "relaxed":
        draw_ss_hand(d, params["lw"], params["lh"], skin, skin_shade, ink, flip=1)

    if not params["r_front"]:
        draw_ss_arm(d, [rs, params["re"], params["rw"]], 44, hoodie, hoodie_shade, ink)
        if params["rh"] != "relaxed":
            draw_ss_hand(d, params["rw"], params["rh"], skin, skin_shade, ink, flip=-1)

     if params.get("sparkles"):
        draw_vector_icon(d, "sparkle", 112 * s, (192 + oy) * s, 40 * s, color="#FACC15")
        draw_vector_icon(d, "sparkle", 688 * s, (192 + oy) * s, 40 * s, color="#FACC15")

    tx0, ty0, tx1, ty1 = (248 + ox) * s, (388 + oy) * s, (552 + ox) * s, (648 + oy) * s
    d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=76 * s, fill=hoodie, outline=ink, width=int(5.2 * s))
    d.rounded_rectangle([tx0 + 8 * s, ty0 + 48 * s, tx0 + 54 * s, ty1], radius=34 * s, fill=hoodie_shade)
    d.rounded_rectangle([tx1 - 54 * s, ty0 + 48 * s, tx1 - 8 * s, ty1], radius=34 * s, fill=hoodie_shade)
    d.pieslice([(344 + ox) * s, (358 + oy) * s, (456 + ox) * s, (434 + oy) * s],
               0, 180, fill=hoodie_shade, outline=ink, width=int(4.2 * s))
    d.line([((376 + ox) * s, (426 + oy) * s), ((372 + ox) * s, (496 + oy) * s)], fill="#FAF6EE", width=int(6 * s))
    d.line([((424 + ox) * s, (426 + oy) * s), ((428 + ox) * s, (496 + oy) * s)], fill="#FAF6EE", width=int(6 * s))
    d.ellipse([((367 + ox) * s, (492 + oy) * s), ((377 + ox) * s, (504 + oy) * s)], fill="#FAF6EE", outline=ink, width=int(2 * s))
    d.ellipse([((423 + ox) * s, (492 + oy) * s), ((433 + ox) * s, (504 + oy) * s)], fill="#FAF6EE", outline=ink, width=int(2 * s))
    draw_vector_icon(d, "shield_logo", (476 + ox) * s, (478 + oy) * s, 56 * s)

    if params["r_front"]:
        draw_ss_arm(d, [rs, params["re"], params["rw"]], 42, hoodie, hoodie_shade, ink)
        draw_ss_hand(d, params["rw"], params["rh"], skin, skin_shade, ink, flip=-1)

    d.rectangle([(366 + ox) * s, (340 + oy) * s, (434 + ox) * s, (404 + oy) * s],
                fill=skin_shade, outline=ink, width=int(4.2 * s))
    d.ellipse([(250 + ox) * s, (226 + oy) * s, (288 + ox) * s, (278 + oy) * s],
              fill=skin_shade, outline=ink, width=int(4.2 * s))
    d.ellipse([(512 + ox) * s, (226 + oy) * s, (550 + ox) * s, (278 + oy) * s],
              fill=skin_shade, outline=ink, width=int(4.2 * s))

    hx0, hy0, hx1, hy1 = (274 + ox) * s, (112 + oy) * s, (526 + ox) * s, (370 + oy) * s
    d.ellipse([hx0, hy0, hx1, hy1], fill=skin, outline=ink, width=int(5.2 * s))
    d.ellipse([(338 + ox) * s, (132 + oy) * s, (462 + ox) * s, (186 + oy) * s], fill=skin_hi)
    d.ellipse([(296 + ox) * s, (270 + oy) * s, (340 + ox) * s, (296 + oy) * s], fill=(224, 112, 92, 95))
    d.ellipse([(460 + ox) * s, (270 + oy) * s, (504 + ox) * s, (296 + oy) * s], fill=(224, 112, 92, 95))

    d.arc([(388 + ox) * s, (246 + oy) * s, (414 + ox) * s, (272 + oy) * s],
          15, 165, fill=skin_shade, width=int(4.5 * s))

    d.pieslice([(268 + ox) * s, (90 + oy) * s, (532 + ox) * s, (274 + oy) * s], 178, 362, fill=ink)
    d.ellipse([(286 + ox) * s, (86 + oy) * s, (418 + ox) * s, (166 + oy) * s], fill=ink)
    d.ellipse([(376 + ox) * s, (82 + oy) * s, (512 + ox) * s, (162 + oy) * s], fill=ink)
    d.arc([(330 + ox) * s, (104 + oy) * s, (458 + ox) * s, (148 + oy) * s],
          195, 325, fill="#3D3631", width=int(7 * s))
    d.polygon([(274 + ox) * s, (192 + oy) * s, (292 + ox) * s, (192 + oy) * s, (286 + ox) * s, (244 + oy) * s], fill=ink)
    d.polygon([(526 + ox) * s, (192 + oy) * s, (508 + ox) * s, (192 + oy) * s, (514 + ox) * s, (244 + oy) * s], fill=ink)

    lx = params["look_x"] * s
    ly = params["look_y"] * s
    if expr == "grin_squint":
        d.arc([(322 + ox) * s, (226 + oy) * s, (362 + ox) * s, (256 + oy) * s], 190, 350, fill=ink, width=int(6 * s))
        d.arc([(438 + ox) * s, (226 + oy) * s, (478 + ox) * s, (256 + oy) * s], 190, 350, fill=ink, width=int(6 * s))
    elif blink:
        d.line([((322 + ox) * s, (240 + oy) * s), ((362 + ox) * s, (240 + oy) * s)], fill=ink, width=int(5.2 * s))
        d.line([((438 + ox) * s, (240 + oy) * s), ((478 + ox) * s, (240 + oy) * s)], fill=ink, width=int(5.2 * s))
    else:
        er = (12.5 if expr == "wow_o" else 10.5) * s
        for ex in (342 + ox, 458 + ox):
            cx_e = ex * s + lx
            cy_e = (239 + oy) * s + ly
            d.ellipse([cx_e - er, cy_e - er, cx_e + er, cy_e + er], fill=ink)
            d.ellipse([cx_e - er * 0.28, cy_e - er * 0.65, cx_e + er * 0.42, cy_e - er * 0.02], fill="#FFFFFF")

    d.rounded_rectangle([(294 + ox) * s, (206 + oy) * s, (388 + ox) * s, (270 + oy) * s],
                        radius=16 * s, fill=(255, 255, 255, 34), outline=ink, width=int(7.2 * s))
    d.rounded_rectangle([(412 + ox) * s, (206 + oy) * s, (506 + ox) * s, (270 + oy) * s],
                        radius=16 * s, fill=(255, 255, 255, 34), outline=ink, width=int(7.2 * s))
    d.line([((388 + ox) * s, (236 + oy) * s), ((412 + ox) * s, (236 + oy) * s)], fill=ink, width=int(7.2 * s))
    d.line([((308 + ox) * s, (218 + oy) * s), ((326 + ox) * s, (236 + oy) * s)], fill=(255, 255, 255, 130), width=int(4.2 * s))
    d.line([((426 + ox) * s, (218 + oy) * s), ((444 + ox) * s, (236 + oy) * s)], fill=(255, 255, 255, 130), width=int(4.2 * s))

    if expr == "sad_frown":
        d.line([((310 + ox) * s, (200 + oy) * s), ((370 + ox) * s, (184 + oy) * s)], fill=ink, width=int(6.5 * s))
        d.line([((430 + ox) * s, (184 + oy) * s), ((490 + ox) * s, (200 + oy) * s)], fill=ink, width=int(6.5 * s))
    elif expr == "wow_o":
        d.arc([(310 + ox) * s, (170 + oy) * s, (372 + ox) * s, (196 + oy) * s], 185, 355, fill=ink, width=int(6.5 * s))
        d.arc([(428 + ox) * s, (170 + oy) * s, (490 + ox) * s, (196 + oy) * s], 185, 355, fill=ink, width=int(6.5 * s))
    elif expr == "curious_o":
        d.arc([(312 + ox) * s, (188 + oy) * s, (370 + ox) * s, (208 + oy) * s], 190, 350, fill=ink, width=int(6.5 * s))
        d.arc([(428 + ox) * s, (166 + oy) * s, (490 + ox) * s, (192 + oy) * s], 185, 355, fill=ink, width=int(6.5 * s))
    elif expr == "focused_smile":
        d.line([((312 + ox) * s, (192 + oy) * s), ((372 + ox) * s, (200 + oy) * s)], fill=ink, width=int(6.5 * s))
        d.line([((428 + ox) * s, (200 + oy) * s), ((488 + ox) * s, (192 + oy) * s)], fill=ink, width=int(6.5 * s))
    else:
        d.arc([(312 + ox) * s, (182 + oy) * s, (372 + ox) * s, (204 + oy) * s], 190, 350, fill=ink, width=int(6.5 * s))
        d.arc([(428 + ox) * s, (182 + oy) * s, (488 + ox) * s, (204 + oy) * s], 190, 350, fill=ink, width=int(6.5 * s))

    mcx, mcy = (400 + ox) * s, (304 + oy) * s
    if expr == "sad_frown" and mouth_open < 0.30:
        d.arc([mcx - 26 * s, mcy - 8 * s, mcx + 26 * s, mcy + 22 * s], 195, 345, fill=ink, width=int(6 * s))
    elif expr == "focused_smile" and mouth_open < 0.25:
        d.arc([mcx - 24 * s, mcy - 18 * s, mcx + 28 * s, mcy + 12 * s], 10, 145, fill=ink, width=int(6 * s))
    elif mouth_open > 0.50:
        d.pieslice([mcx - 36 * s, mcy - 22 * s, mcx + 36 * s, mcy + 34 * s], 0, 180, fill="#7F1D1D", outline=ink, width=int(3.2 * s))
        d.pieslice([mcx - 22 * s, mcy + 4 * s, mcx + 22 * s, mcy + 32 * s], 0, 180, fill="#F43F5E")
        d.rectangle([mcx - 24 * s, mcy - 18 * s, mcx + 24 * s, mcy - 9 * s], fill="#FFFFFF")
    elif expr in ("wow_o", "curious_o") or mouth_open > 0.24:
        mr = (17 if expr == "wow_o" else 13) * s
        d.ellipse([mcx - mr, mcy - mr * 0.85, mcx + mr, mcy + mr * 0.85], fill="#7F1D1D", outline=ink, width=int(3.2 * s))
    else:
        d.arc([mcx - 30 * s, mcy - 22 * s, mcx + 30 * s, mcy + 18 * s], 12, 168, fill=ink, width=int(6 * s))

    return img.resize((AV_W, AV_H), Image.Resampling.BILINEAR)


# ---------------- CACHED ROOM + DEPTH BACKGROUND ----------------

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

    return img.filter(ImageFilter.GaussianBlur(radius=1.6))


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


STARS = [(762, 786), (812, 816), (866, 778), (784, 882), (880, 846), (988, 886), (842, 908)]
RNG = random.Random(7)
MOTES = [(RNG.randint(140, 940), RNG.randint(150, 1050), RNG.uniform(0.0, 6.28), RNG.uniform(14.0, 26.0)) for _ in range(12)]


def draw_live_ambient(frame_rgba, t_sec):
    d = ImageDraw.Draw(frame_rgba)
    for idx, (sx, sy) in enumerate(STARS):
        pulse = 0.55 + 0.45 * math.sin(t_sec * 2.8 + idx * 1.4)
        sr = max(2, int(5 * pulse))
        d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill="#FEF9C3" if pulse > 0.72 else "#CBD5E1")
    for mx, my, ph, spd in MOTES:
        y = my - ((t_sec * spd + ph * 20) % 240)
        x = mx + math.sin(t_sec * 0.9 + ph) * 14
        if 140 < y < 1100:
            d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(255, 248, 210, 90))


def draw_live_desk_overlays(frame_rgba, t_sec, laptop_top, laptop_bottom, status_ok):
    d = ImageDraw.Draw(frame_rgba)
    for idx in range(2):
        wy = int((t_sec * 26 + idx * 24) % 42)
        sx = 84 + idx * 24 + int(math.sin(t_sec * 3.0 + idx) * 6)
        d.line([(sx, 1190 - wy), (sx + 6, 1168 - wy)], fill=(255, 255, 255, 115), width=4)
    led_col = "#4ADE80" if status_ok else "#F87171"
    if (int(t_sec * 2) % 2) == 0:
        d.ellipse([763, 1175, 781, 1193], fill=led_col)
    else:
        d.ellipse([765, 1177, 779, 1191], fill=led_col)
    d.text((766, 1206), clean_en(laptop_top)[:14], fill="#FFFFFF", font=load_font(FONT_BOLD, 24))
    d.text((766, 1238), clean_en(laptop_bottom)[:14], fill=led_col, font=load_font(FONT_BOLD, 24))


def draw_hud(frame_rgba, day_num, challenge_goal):
    d = ImageDraw.Draw(frame_rgba)
    d.rounded_rectangle([38, 60, W - 38, 136], radius=38, fill="#1C1917", outline="#3E352F", width=3)
    f_top = load_font(FONT_BOLD, 28)
    d.text((70, 82), f"DAY {day_num}/100", fill="#FACC15", font=f_top)
    bar_x0, bar_x1 = 290, 672
    d.rounded_rectangle([bar_x0, 90, bar_x1, 108], radius=9, fill="#44403C")
    fill_w = max(bar_x0 + 22, bar_x0 + int((bar_x1 - bar_x0) * min(1.0, max(0.05, day_num / 100.0))))
    d.rounded_rectangle([bar_x0, 90, fill_w, 108], radius=9, fill="#F59E0B")
    goal_txt = clean_goal_label(challenge_goal)
    gw = d.textlength(goal_txt, font=f_top)
    d.text((W - 70 - gw, 82), goal_txt, fill="#FFFFFF", font=f_top)


def fit_font(draw, text, max_w, sizes):
    for sz in sizes:
        f = load_font(FONT_BOLD, sz)
        if draw.textlength(text, font=f) <= max_w:
            return f
    return load_font(FONT_BOLD, sizes[-1])


def draw_solid_card(frame_rgba, beat, local_t, beat_dur, t_sec, day_num, keyword, price_str):
    ctype = str(beat.get("cardType", "vs_split")).lower().strip()
    ease = ease_out_cubic(local_t / 0.24)
    slide_y = int((1.0 - ease) * 26)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = 54, 162 + slide_y, W - 54, 710 + slide_y
    d.rounded_rectangle([x0, y0 + 14, x1, y1 + 14], radius=34, fill=(18, 13, 9, 72))
    d.rounded_rectangle([x0, y0, x1, y1], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)

    badge_txt = clean_en(beat.get("cardBadge", "SKILLVAULT")).upper()
    f_badge = load_font(FONT_BOLD, 24)
    bw = d.textlength(badge_txt, font=f_badge)
    d.rounded_rectangle([x0 + 36, y0 + 32, x0 + 36 + bw + 40, y0 + 82], radius=24, fill="#1C1917")
    d.text((x0 + 56, y0 + 44), badge_txt, fill="#FACC15", font=f_badge)

    stat_raw = clean_en(beat.get("bigStat", ""))
    left_txt = clean_en(beat.get("leftPill", ""))
    right_txt = clean_en(beat.get("rightPill", ""))

    if ctype == "counter":
        m = re.search(r"(\d[\d,]*)", stat_raw)
        disp_stat = stat_raw or price_str
        if m:
            raw_num = int(m.group(1).replace(",", ""))
            ep = ease_out_cubic(local_t / 0.85)
            cur_val = max(1, int(raw_num * ep))
            disp_stat = stat_raw[:m.start()] + f"{cur_val:,}" + stat_raw[m.end():]
        f_stat = fit_font(d, disp_stat, x1 - x0 - 200, (108, 92, 78, 66))
        d.text((W // 2, y0 + 190), disp_stat, fill="#DC2626", font=f_stat, anchor="mm")
        sp_scale = 0.9 + 0.16 * math.sin(t_sec * 5.0)
        draw_vector_icon(d, "sparkle", x0 + 96, y0 + 190, 44, color="#F5B841", scale=sp_scale)
        draw_vector_icon(d, "sparkle", x1 - 96, y0 + 190, 44, color="#F5B841", scale=sp_scale)
        f_sub = load_font(FONT_BOLD, 37)
        for idx, line in enumerate(wrap_px(d, left_txt, f_sub, x1 - x0 - 110, max_lines=2)):
            d.text((W // 2, y0 + 306 + idx * 48), line, fill="#1E293B", font=f_sub, anchor="mm")
        if right_txt:
            f_pill = fit_font(d, right_txt, x1 - x0 - 160, (31, 27, 24))
            pw = d.textlength(right_txt, font=f_pill)
            px0 = (W - pw) / 2 - 34
            d.rounded_rectangle([px0, y0 + 412, px0 + pw + 68, y0 + 480], radius=34, fill="#15803D")
            d.text((W // 2, y0 + 446), right_txt, fill="#FFFFFF", font=f_pill, anchor="mm")

    elif ctype == "chat_fail":
        f_bub = load_font(FONT_BOLD, 33)
        u_lines = wrap_px(d, left_txt, f_bub, 610, max_lines=2)
        uh = 56 + max(1, len(u_lines)) * 42
        d.rounded_rectangle([x0 + 40, y0 + 124, x0 + 700, y0 + 124 + uh], radius=26, fill="#6D28D9")
        d.text((x0 + 68, y0 + 140), "YOU:", fill="#DDD6FE", font=load_font(FONT_BOLD, 20))
        for li, ltxt in enumerate(u_lines):
            d.text((x0 + 68, y0 + 168 + li * 42), ltxt, fill="#FFFFFF", font=f_bub)
        if local_t >= 0.30:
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
            d.text((W // 2, y0 + 156), stat_raw, fill="#1C1917", font=f_stat, anchor="mm")
        f_pill = fit_font(d, left_txt or " ", x1 - x0 - 250, (36, 32, 28))
        d.rounded_rectangle([x0 + 54, y0 + 236, x1 - 54, y0 + 344], radius=26, fill="#BE123C")
        draw_vector_icon(d, "cross", x0 + 114, y0 + 290, 48, color="#FFFFFF", bg="#9F1239")
        d.text((x0 + 162, y0 + 290), left_txt[:28], fill="#FFFFFF", font=f_pill, anchor="lm")
        if local_t >= 0.28:
            f_p2 = fit_font(d, right_txt or " ", x1 - x0 - 250, (36, 32, 28))
            d.rounded_rectangle([x0 + 54, y0 + 372, x1 - 54, y0 + 480], radius=26, fill="#991B1B")
            draw_vector_icon(d, "warning", x0 + 114, y0 + 426, 48, color="#FACC15")
            d.text((x0 + 162, y0 + 426), right_txt[:28], fill="#FEF08A", font=f_p2, anchor="lm")

    elif ctype == "secret_punch":
        if left_txt:
            d.text((W // 2, y0 + 186), left_txt, fill="#475569", font=fit_font(d, left_txt, x1 - x0 - 100, (42, 36, 30)), anchor="mm")
        if stat_raw:
            d.text((W // 2, y0 + 294), stat_raw, fill="#DC2626", font=fit_font(d, stat_raw, x1 - x0 - 100, (92, 76, 62, 50)), anchor="mm")
        d.rounded_rectangle([W // 2 - 170, y0 + 378, W // 2 + 170, y0 + 390], radius=6, fill="#F5B841")
        if right_txt:
            d.text((W // 2, y0 + 440), right_txt, fill="#1E293B", font=fit_font(d, right_txt, x1 - x0 - 100, (34, 29, 25)), anchor="mm")

    elif ctype == "checklist":
        raw_items = beat.get("listItems")
        items = [clean_en(x) for x in raw_items if clean_en(x)][:5] if isinstance(raw_items, list) else []
        n = len(items)
        if n > 0:
            row_h = 62 if n >= 5 else 72
            gap = 11 if n >= 5 else 15
            f_row = load_font(FONT_BOLD, 28 if n >= 5 else 31)
            step_gap = (beat_dur * 0.56) / max(1, n)
            for idx, itxt in enumerate(items):
                if local_t >= idx * step_gap * 0.72:
                    ry = y0 + 104 + idx * (row_h + gap)
                    d.rounded_rectangle([x0 + 40, ry, x1 - 40, ry + row_h], radius=18, fill="#FFFFFF", outline="#E2D8C3", width=3)
                    ncx, ncy = x0 + 80, ry + row_h // 2
                    nr = (row_h - 16) // 2
                    d.ellipse([ncx - nr, ncy - nr, ncx + nr, ncy + nr], fill="#F5B841")
                    d.text((ncx, ncy), str(idx + 1), fill="#1C1917", font=load_font(FONT_BOLD, 25), anchor="mm")
                    disp = wrap_px(d, itxt, f_row, x1 - x0 - 180, max_lines=1)
                    d.text((x0 + 122, ncy), disp[0] if disp else itxt, fill="#1C1917", font=f_row, anchor="lm")
            d.text((W // 2, y1 - 36), "Save & share this checklist", fill="#64748B", font=load_font(FONT_BOLD, 24), anchor="mm")

    elif ctype == "cta_gift":
        draw_vector_icon(d, "gift", x1 - 88, y0 + 68, 66, color="#DC2626")
        kw_label = f'COMMENT "{keyword}"'
        max_kw_w = (x1 - x0) - 240
        f_kw = fit_font(d, kw_label, max_kw_w, (54, 48, 42, 36, 32))
        kw_w = d.textlength(kw_label, font=f_kw)
        total_row_w = kw_w + 178
        row_x0 = (W - total_row_w) / 2
        d.rounded_rectangle([row_x0 - 26, y0 + 124, row_x0 + total_row_w + 26, y0 + 258],
                            radius=36, fill="#1C1917", outline="#F5B841", width=5)
        d.text((row_x0 + kw_w / 2, y0 + 191), kw_label, fill="#FACC15", font=f_kw, anchor="mm")
        d.text((row_x0 + kw_w + 42, y0 + 191), "OR", fill="#FFFFFF", font=load_font(FONT_BOLD, 30), anchor="mm")
        flame_pulse = 1.0 + 0.08 * math.sin(t_sec * 6.5)
        draw_flame_badge(d, row_x0 + kw_w + 128, y0 + 191, radius=41, pulse=flame_pulse)

        sub_line = left_txt or f'Drop "{keyword}" or a fire emoji below'
        d.text((W // 2, y0 + 302), sub_line, fill="#1E293B", font=fit_font(d, sub_line, x1 - x0 - 90, (32, 28, 25)), anchor="mm")

        if local_t >= 0.30:
            d.rounded_rectangle([x0 + 96, y0 + 344, x1 - 96, y0 + 420], radius=38, fill="#15803D")
            draw_vector_icon(d, "check", x0 + 146, y0 + 382, 42, color="#FFFFFF", bg="#166534")
            d.text((W // 2 + 22, y0 + 382), "Exact link sent straight to your DM", fill="#FFFFFF", font=load_font(FONT_BOLD, 30), anchor="mm")

        foot = right_txt or f"Day {day_num}/100  •  Follow for Day {day_num + 1}"
        d.text((W // 2, y0 + 478), foot, fill="#64748B", font=load_font(FONT_BOLD, 28), anchor="mm")

    else:  # vs_split
        if stat_raw:
            d.text((W // 2, y0 + 144), stat_raw, fill="#0F172A", font=fit_font(d, stat_raw, x1 - x0 - 110, (56, 48, 42)), anchor="mm")
        d.rounded_rectangle([x0 + 36, y0 + 196, W // 2 - 14, y1 - 54], radius=24, fill="#BE123C")
        d.rounded_rectangle([W // 2 + 14, y0 + 196, x1 - 36, y1 - 54], radius=24, fill="#15803D")
        draw_vector_icon(d, "cross", x0 + 88, y0 + 246, 42, color="#FFFFFF", bg="#9F1239")
        draw_vector_icon(d, "check", W // 2 + 66, y0 + 246, 42, color="#FFFFFF", bg="#166534")
        f_p = load_font(FONT_BOLD, 32)
        for li, ln in enumerate(wrap_px(d, left_txt, f_p, 385, max_lines=3)):
            d.text((x0 + 62, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)
        for li, ln in enumerate(wrap_px(d, right_txt, f_p, 385, max_lines=3)):
            d.text((W // 2 + 40, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)

    return Image.alpha_composite(frame_rgba, overlay)


def draw_karaoke_caption(frame_rgba, chunks, t_sec, keyword):
    if not chunks:
        return frame_rgba
    active_chunk = chunks[-1]
    for ch in chunks:
        if t_sec <= ch[-1][1] + 0.12:
            active_chunk = ch
            break
    local_idx = 0
    for i, (s0, _, _) in enumerate(active_chunk):
        if t_sec >= s0:
            local_idx = i

    words = [item[2] for item in active_chunk]
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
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
    y_top = 1368
    box_h = 44 + len(lines) * line_h
    d.rounded_rectangle(
        [72, y_top, W - 72, y_top + box_h],
        radius=26,
        fill=(24, 18, 14, 242),
        outline=(92, 76, 62, 230),
        width=3,
    )

    kw_low = keyword.lower()
    for r_i, line in enumerate(lines):
        total_w = sum(item[2] for item in line) + space_w * max(0, len(line) - 1)
        x = (W - total_w) / 2
        y = y_top + 22 + r_i * line_h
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

    return Image.alpha_composite(frame_rgba, overlay)


def generate_cover(room_static, desk_static, day_num, headline, keyword, price_str, challenge_goal):
    cov = room_static.copy()
    draw_live_ambient(cov, 1.2)
    av = render_avatar_patch(POSE_TARGETS["celebrate"], "grin_squint", 0.0, False, 0.4)
    cov.alpha_composite(av, dest=(AV_X, AV_Y))
    cov.alpha_composite(desk_static, dest=(0, 1120))
    draw_live_desk_overlays(cov, 0.4, "TOPMATE", f"LIVE - {price_str}", True)
    draw_hud(cov, day_num, challenge_goal)
    d = ImageDraw.Draw(cov)
    d.rounded_rectangle([54, 162, W - 54, 710], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)
    f_h = load_font(FONT_BOLD, 58)
    for i, line in enumerate(wrap_px(d, headline.upper(), f_h, W - 190, max_lines=3)):
        d.text((96, 212 + i * 74), line, fill="#0F172A", font=f_h)
    d.rounded_rectangle([88, 494, W // 2 - 14, 668], radius=24, fill="#BE123C")
    d.rounded_rectangle([W // 2 + 14, 494, W - 88, 668], radius=24, fill="#15803D")
    f_p = load_font(FONT_BOLD, 34)
    d.text((120, 534), "OLD WAY =", fill="#FFFFFF", font=f_p)
    d.text((120, 580), "NO SYSTEM", fill="#FEF08A", font=f_p)
    d.text((W // 2 + 46, 534), "THIS KIT =", fill="#FFFFFF", font=f_p)
    d.text((W // 2 + 46, 580), f"{price_str} ONLY", fill="#FEF08A", font=f_p)
    cta = f'COMMENT "{keyword}" OR'
    f_c = fit_font(d, cta, W - 300, (38, 34, 30))
    cw = d.textlength(cta, font=f_c)
    d.rounded_rectangle([84, 1380, W - 84, 1492], radius=36, fill="#1C1917", outline="#FACC15", width=5)
    d.text((W // 2 - 44, 1436), cta, fill="#FACC15", font=f_c, anchor="mm")
    draw_flame_badge(d, int(W // 2 + cw / 2 - 2), 1436, radius=34, pulse=1.0)
    os.makedirs("output", exist_ok=True)
    cov.convert("RGB").save("output/cover.jpg", "JPEG", quality=93)


async def main():
    raw_env = os.environ.get("REEL_PAYLOAD", "{}").strip()
    data = json.loads(raw_env) if raw_env else {}

    product_title = clean_en(data.get("productTitle", ""))
    keyword = clean_keyword(data.get("dmKeyword", ""))
    price_num = clean_price_num(data.get("price", ""))
    raw_beats = data.get("beats")
    if not product_title or not keyword or not price_num or not isinstance(raw_beats, list) or not raw_beats:
        raise ValueError(
            "Missing real PRODUCTS spreadsheet fields in REEL_PAYLOAD "
            "(required: productTitle, dmKeyword, price, beats). "
            "Run through Agent 2 or paste a valid product JSON payload."
        )

    day_num = int(data.get("challengeDay") or compute_default_day())
    lang_mode = str(data.get("langMode", "TENGLISH")).upper().strip()
    voice = data.get("voiceId") or ("te-IN-MohanNeural" if lang_mode in ("TENGLISH", "TELUGU") else "en-IN-PrabhatNeural")
    price_str = format_price(price_num)
    challenge_goal = clean_goal_label(data.get("challengeGoal", "Rs.1.5L challenge"))
    cover_headline = clean_en(data.get("coverHeadline") or product_title)

    beats = []
    for i, b in enumerate(raw_beats):
        nb = dict(b)
        lt = clean_en(nb.get("laptopText", ""))
        if not nb.get("laptopTop"):
            if ":" in lt:
                p1, p2 = lt.split(":", 1)
                nb["laptopTop"], nb["laptopBottom"] = p1.strip()[:14], p2.strip()[:14]
            else:
                nb["laptopTop"] = "TOPMATE" if i >= len(raw_beats) - 2 else "SKILLVAULT"
                nb["laptopBottom"] = lt[:14] if lt else f"{price_str} KIT"
        nb["pose"] = resolve_pose_name(nb.get("pose"))
        beats.append(nb)

    wav_path, total_sec, amps, timeline = await build_master_audio(beats, voice)
    total_frames = max(FPS * 4, int(total_sec * FPS))

    room_static = build_static_room()
    desk_static = build_static_desk()
    generate_cover(room_static, desk_static, day_num, cover_headline, keyword, price_str, challenge_goal)

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-",
            "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20",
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

        wants_dim = bool(beat.get("dimRoom")) or str(beat.get("emotion", "")).lower() in ("whisper", "warm_whisper")
        dim_cur += ((1.0 if wants_dim else 0.0) - dim_cur) * 0.14
        zoom_cur += ((1.055 if wants_dim else 1.0) - zoom_cur) * 0.12

        cur_pose = beat.get("pose", "thumb_point")
        if t_idx == 0 and local_t > 1.7:
            prev_pose, cur_pose = "thumb_point", "arms_up"
        if t_idx == len(timeline) - 1 and seg["dur_s"] - local_t < 1.8:
            prev_pose, cur_pose = beat.get("pose", "wave"), "arms_up"

        amp = amps[f_idx] if f_idx < len(amps) else 0.0
        blink = (f_idx % 76) in (0, 1, 2)
        p_params = interp_pose(prev_pose, cur_pose, local_t, t_sec, amp)

        scene = room_static.copy()
        draw_live_ambient(scene, t_sec)
        av_patch = render_avatar_patch(p_params, beat.get("expression", "happy_d"), amp, blink, t_sec)
        scene.alpha_composite(av_patch, dest=(AV_X, AV_Y))
        scene.alpha_composite(desk_static, dest=(0, 1120))
        status_ok = bool(beat.get("statusOk", "fail" not in str(beat.get("cardType", "")).lower() and "red" not in str(beat.get("cardType", "")).lower()))
        draw_live_desk_overlays(scene, t_sec, beat.get("laptopTop", "TOPMATE"), beat.get("laptopBottom", price_str), status_ok)

        if zoom_cur > 1.001:
            nw, nh = int(W / zoom_cur), int(H / zoom_cur)
            left, top = (W - nw) // 2, (H - nh) // 2
            scene = scene.crop((left, top, left + nw, top + nh)).resize((W, H), Image.Resampling.BILINEAR)
        if dim_cur > 0.01:
            shade = Image.new("RGBA", (W, H), (14, 10, 8, int(min(84, 58 * dim_cur))))
            scene = Image.alpha_composite(scene, shade)

        draw_hud(scene, day_num, challenge_goal)
        scene = draw_solid_card(scene, beat, local_t, seg["dur_s"], t_sec, day_num, keyword, price_str)
        scene = draw_karaoke_caption(scene, seg["chunks"], t_sec, keyword)

        proc.stdin.write(scene.convert("RGB").tobytes())

    proc.stdin.close()
    rc = proc.wait()
    log_file.close()
    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            tail = lf.read()[-1200:]
        raise RuntimeError(f"FFmpeg failed ({rc}):\n{tail}")


if __name__ == "__main__":
    asyncio.run(main())
