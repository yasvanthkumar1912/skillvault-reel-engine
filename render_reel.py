import asyncio
import inspect
import json
import math
import os
import random
import re
import struct
import subprocess
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FPS = 24
SR = 24000
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

# (rate, pitch, volume) per emotion
EMOTION_PROSODY = {
    "excited": ("+13%", "+5Hz", "+10%"),
    "conversational": ("+4%", "+1Hz", "+0%"),
    "sigh": ("-10%", "-6Hz", "-5%"),
    "whisper": ("-8%", "-4Hz", "-12%"),
    "urgent": ("+11%", "+2Hz", "+8%"),
    "curious": ("+0%", "+5Hz", "+2%"),
    "punchy": ("+15%", "+3Hz", "+8%"),
    "upbeat": ("+12%", "+6Hz", "+10%"),
    "warm_whisper": ("-9%", "-5Hz", "-8%"),
}

FALLBACK_CARD_CYCLE = [
    "counter", "chat_fail", "red_pills", "secret_punch",
    "vs_split", "checklist", "cta_gift", "cta_gift",
]
FALLBACK_POSE_CYCLE = [
    "thumb_point", "hand_chest", "hands_hips", "focused_smile",
    "open_palm", "high_point", "wave", "arms_up",
]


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


def strip_cues(text):
    if not text:
        return ""
    return re.sub(r"\[[^\]]*\]", "", str(text)).strip()


def clean_display_text(text):
    s = strip_cues(text)
    if not HAS_RUPEE:
        s = s.replace("\u20b9", "Rs.")
    # Remove unsupported emojis/non-BMP glyphs so DejaVu never prints empty boxes
    out = []
    for ch in s:
        cp = ord(ch)
        if cp <= 0x20FF or cp in (0x20B9,):
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def wrap_px(draw, text, font, max_w, max_lines=3):
    text = clean_display_text(text)
    if not text:
        return []
    words = text.split(" ")
    lines = []
    cur = ""
    for w in words:
        cand = w if not cur else f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    break
            cur = w
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def draw_vector_icon(d, kind, cx, cy, size, color="#FFFFFF", bg=None):
    r = size / 2.0
    if bg:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=bg)
    if kind == "check":
        pts = [
            (cx - r * 0.42, cy + r * 0.04),
            (cx - r * 0.10, cy + r * 0.36),
            (cx + r * 0.46, cy - r * 0.30),
        ]
        d.line(pts, fill=color, width=max(4, int(size * 0.14)), joint="curve")
    elif kind == "cross":
        o = r * 0.36
        lw = max(4, int(size * 0.14))
        d.line([(cx - o, cy - o), (cx + o, cy + o)], fill=color, width=lw)
        d.line([(cx + o, cy - o), (cx - o, cy + o)], fill=color, width=lw)
    elif kind == "sparkle":
        pts = [
            (cx, cy - r * 0.9), (cx + r * 0.24, cy - r * 0.24),
            (cx + r * 0.9, cy), (cx + r * 0.24, cy + r * 0.24),
            (cx, cy + r * 0.9), (cx - r * 0.24, cy + r * 0.24),
            (cx - r * 0.9, cy), (cx - r * 0.24, cy - r * 0.24),
        ]
        d.polygon(pts, fill=color)
    elif kind == "flame":
        outer = [
            (cx, cy - r * 0.92),
            (cx + r * 0.58, cy - r * 0.12),
            (cx + r * 0.62, cy + r * 0.45),
            (cx, cy + r * 0.92),
            (cx - r * 0.62, cy + r * 0.45),
            (cx - r * 0.55, cy - r * 0.10),
        ]
        inner = [
            (cx, cy - r * 0.25),
            (cx + r * 0.28, cy + r * 0.28),
            (cx, cy + r * 0.66),
            (cx - r * 0.28, cy + r * 0.28),
        ]
        d.polygon(outer, fill=color)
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
        s = size * 0.5
        shield = [
            (cx, cy - s), (cx + s * 0.82, cy - s * 0.62),
            (cx + s * 0.70, cy + s * 0.25), (cx, cy + s),
            (cx - s * 0.70, cy + s * 0.25), (cx - s * 0.82, cy - s * 0.62),
        ]
        d.polygon(shield, fill="#1C1917", outline="#F5B841")
        # Open book inside shield
        d.polygon([
            (cx - s * 0.42, cy - s * 0.08), (cx - s * 0.04, cy + s * 0.04),
            (cx - s * 0.04, cy + s * 0.42), (cx - s * 0.42, cy + s * 0.30),
        ], fill="#FAF6EE")
        d.polygon([
            (cx + s * 0.42, cy - s * 0.08), (cx + s * 0.04, cy + s * 0.04),
            (cx + s * 0.04, cy + s * 0.42), (cx + s * 0.42, cy + s * 0.30),
        ], fill="#FAF6EE")
        draw_vector_icon(d, "sparkle", cx, cy - s * 0.35, s * 0.42, color="#E63946")


def synth_sfx(kind):
    rng = random.Random(42)
    samples = []

    def add_tone(freq_fn, dur, vol=0.22):
        n = int(SR * dur)
        phase = 0.0
        for i in range(n):
            t = i / SR
            env = math.sin(math.pi * min(1.0, t / dur)) ** 0.7
            phase += 2 * math.pi * freq_fn(t, dur) / SR
            samples.append(math.sin(phase) * env * vol)

    if kind == "coin_roll":
        for idx, base in enumerate([740, 880, 1046, 1318]):
            offset = int(idx * 0.085 * SR)
            tone_n = int(0.14 * SR)
            while len(samples) < offset + tone_n:
                samples.append(0.0)
            for i in range(tone_n):
                t = i / SR
                env = math.exp(-t * 22.0)
                samples[offset + i] += math.sin(2 * math.pi * base * t) * env * 0.16
    elif kind == "bubble_pop":
        add_tone(lambda t, d: 300 + 540 * (t / d), 0.11, vol=0.22)
    elif kind == "fail_thud":
        add_tone(lambda t, d: 155 * (0.35 ** (t / d)), 0.28, vol=0.34)
    elif kind == "whisper_whoosh":
        n = int(SR * 0.36)
        lp = 0.0
        for i in range(n):
            t = i / SR
            env = math.sin(math.pi * t / 0.36) ** 1.3
            raw = rng.uniform(-1.0, 1.0)
            lp = lp * 0.86 + raw * 0.14
            samples.append(lp * env * 0.20)
    elif kind == "sigh_breath":
        n = int(SR * 0.38)
        lp = 0.0
        for i in range(n):
            t = i / SR
            env = math.sin(math.pi * (t / 0.38)) * math.exp(-t * 2.2)
            raw = rng.uniform(-1.0, 1.0)
            lp = lp * 0.78 + raw * 0.22
            samples.append(lp * env * 0.18)
    elif kind == "pill_pop":
        add_tone(lambda t, d: 480 + 460 * (t / d), 0.08, vol=0.18)
    elif kind == "chime":
        for idx, base in enumerate([523.25, 659.25, 783.99, 1046.5]):
            offset = int(idx * 0.07 * SR)
            tone_n = int(0.32 * SR)
            while len(samples) < offset + tone_n:
                samples.append(0.0)
            for i in range(tone_n):
                t = i / SR
                env = math.exp(-t * 8.5)
                samples[offset + i] += math.sin(2 * math.pi * base * t) * env * 0.14
    return samples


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


async def synth_beat_tts(text, voice, emotion, idx):
    clean = strip_cues(text)
    if not clean:
        return [0] * int(SR * 0.5), []

    rate, pitch, volume = EMOTION_PROSODY.get(emotion, EMOTION_PROSODY["conversational"])
    mp3_path = f"temp_b_{idx}.mp3"
    wav_path = f"temp_b_{idx}.wav"
    sig = inspect.signature(edge_tts.Communicate.__init__)

    word_timings = []
    ok = False
    for attempt in range(3):
        try:
            r, p, v = (rate, pitch, volume) if attempt < 2 else ("+4%", "+0Hz", "+0%")
            kwargs = {"rate": r, "pitch": p, "volume": v}
            if "boundary" in sig.parameters:
                kwargs["boundary"] = "WordBoundary"
            comm = edge_tts.Communicate(clean, voice, **kwargs)
            word_timings = []
            with open(mp3_path, "wb") as f:
                async for chunk in comm.stream():
                    ctype = chunk.get("type")
                    if ctype == "audio":
                        f.write(chunk["data"])
                    elif ctype == "WordBoundary":
                        wtxt = chunk.get("text", "").strip()
                        if wtxt:
                            start_s = chunk.get("offset", 0) / 1e7
                            dur_s = max(0.05, chunk.get("duration", 0) / 1e7)
                            word_timings.append((start_s, start_s + dur_s, wtxt))
            if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 100:
                ok = True
                break
        except Exception:
            await asyncio.sleep(1.2)

    if not ok:
        return [0] * int(SR * 1.2), []

    af = "volume=1.0"
    if emotion in ("whisper", "warm_whisper"):
        af = "highpass=f=220,lowpass=f=5000,acompressor=threshold=-20dB:ratio=3,volume=0.88"
    elif emotion == "excited":
        af = "acompressor=threshold=-18dB:ratio=2,volume=1.06"

    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_path, "-af", af, "-ar", str(SR), "-ac", "1", wav_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    samples = read_wav_samples(wav_path)
    return samples, word_timings


def build_fallback_timings(text, speech_dur):
    words = clean_display_text(text).split(" ")
    words = [w for w in words if w]
    if not words or speech_dur <= 0.05:
        return []
    weights = [max(2, len(w)) for w in words]
    total_w = float(sum(weights))
    timings = []
    cur = 0.0
    for w, wt in zip(words, weights):
        dur = speech_dur * (wt / total_w)
        timings.append((cur, cur + dur, w))
        cur += dur
    return timings


async def build_audio_timeline(beats, fallback_script, voice):
    master = []
    timeline = []
    cursor_s = 0.0

    for i, beat in enumerate(beats):
        emotion = str(beat.get("emotion", "conversational")).lower().strip()
        narration = beat.get("narration") or beat.get("subtitle") or ""
        if not narration.strip() and i == 0:
            narration = fallback_script

        pre_samples = []
        if emotion == "sigh":
            pre_samples = [int(x * 32767) for x in synth_sfx("sigh_breath")]

        speech_samples, w_timings = await synth_beat_tts(narration, voice, emotion, i)
        speech_dur = len(speech_samples) / SR
        if not w_timings:
            w_timings = build_fallback_timings(narration, speech_dur)

        sfx_kind = str(beat.get("sfx", "")).lower().strip()
        if not sfx_kind:
            ctype = beat.get("cardType", "")
            sfx_kind = {
                "counter": "coin_roll",
                "chat_fail": "bubble_pop",
                "red_pills": "fail_thud",
                "secret_punch": "whisper_whoosh",
                "vs_split": "pill_pop",
                "checklist": "pill_pop",
                "cta_gift": "chime",
            }.get(ctype, "pill_pop")

        pause_after_s = 0.20 if emotion in ("whisper", "sigh", "warm_whisper") else 0.11
        pause_samples = [0] * int(SR * pause_after_s)

        start_idx = len(master)
        beat_audio = pre_samples + speech_samples + pause_samples
        master.extend(beat_audio)

        # Mix subtle SFX at beat start
        sfx_arr = synth_sfx(sfx_kind)
        for k, sv in enumerate(sfx_arr):
            pos = start_idx + k
            if pos < len(master):
                master[pos] += int(sv * 32767 * 0.72)

        pre_offset_s = len(pre_samples) / SR
        abs_timings = [
            (cursor_s + pre_offset_s + s0, cursor_s + pre_offset_s + s1, wt)
            for s0, s1, wt in w_timings
        ]
        beat_dur_s = len(beat_audio) / SR
        timeline.append({
            "beat": beat,
            "start_s": cursor_s,
            "end_s": cursor_s + beat_dur_s,
            "dur_s": beat_dur_s,
            "narration": clean_display_text(narration),
            "word_timings": abs_timings,
        })
        cursor_s += beat_dur_s

    wav_out = "full_audio.wav"
    write_wav_samples(wav_out, master)

    # Frame-level amplitude envelope for lip-sync
    samples_per_frame = max(1, int(SR / FPS))
    amps = []
    for i in range(0, len(master), samples_per_frame):
        chunk = master[i:i + samples_per_frame]
        rms = math.sqrt(sum(s * s for s in chunk) / max(1, len(chunk)))
        amps.append(min(1.0, rms / 4200.0))

    return wav_out, cursor_s, amps, timeline


def draw_room_rgba(t_sec, dim_level, zoom):
    img = Image.new("RGBA", (W, H), "#EDE2CC")
    d = ImageDraw.Draw(img)

    # Subtle warm ceiling strip
    d.rectangle([0, 0, W, 38], fill="#241F1B")
    # Overhead lamp warm light cone
    d.polygon([(310, 0), (770, 0), (1040, 790), (40, 790)], fill="#F8F1E1")
    d.polygon([(400, 0), (680, 0), (880, 560), (200, 560)], fill="#FCF7EB")

    # Pendant cord & shade
    d.line([(540, 0), (540, 58)], fill="#1F1A17", width=8)
    d.pieslice([488, 44, 592, 92], 180, 360, fill="#241F1B")
    d.ellipse([524, 62, 556, 86], fill="#FEF08A")

    # Left floating shelf (below card)
    d.rounded_rectangle([38, 965, 412, 994], radius=8, fill="#8F5E38")
    d.rectangle([38, 986, 412, 996], fill="#6C4527")
    books = [
        ("#C2410C", 62, 855, 92), ("#1D4ED8", 98, 868, 128),
        ("#15803D", 134, 845, 164), ("#D97706", 170, 862, 200),
        ("#7E22CE", 206, 852, 234),
    ]
    for col, x1, y1, x2 in books:
        d.rounded_rectangle([x1, y1, x2, 965], radius=4, fill=col)
        d.rectangle([x1 + 3, y1 + 18, x2 - 3, y1 + 26], fill="#FEF3C7")

    # Potted plant
    d.polygon([(275, 910), (355, 910), (342, 965), (288, 965)], fill="#C25934")
    d.rectangle([268, 902, 362, 916], fill="#B04B28")
    for lx, ly, rx, ry in [(315, 866, 30, 42), (286, 882, 22, 30), (344, 882, 22, 30)]:
        d.ellipse([lx - rx, ly - ry, lx + rx, ly + ry], fill="#15803D")

    # Sticky note cleanly below card (never ghosts behind card!)
    d.rounded_rectangle([54, 738, 250, 830], radius=6, fill="#FEF08A", outline="#EAB308", width=2)
    d.ellipse([142, 730, 162, 750], fill="#DC2626")
    f_note = load_font(FONT_BOLD, 21)
    d.text((70, 756), "SkillVault", fill="#1C1917", font=f_note)
    d.text((70, 782), "1 AI system", fill="#57534E", font=load_font(FONT_REG, 19))
    d.text((70, 804), "every day", fill="#57534E", font=load_font(FONT_REG, 19))

    # Right night window (late-night hustle vibe)
    d.rounded_rectangle([692, 738, 1034, 982], radius=12, fill="#1E293B", outline="#7C5234", width=12)
    # Twilight sky bands
    d.rectangle([704, 750, 1022, 860], fill="#132238")
    d.rectangle([704, 860, 1022, 970], fill="#1D3354")
    # Crescent moon
    d.ellipse([900, 774, 962, 836], fill="#FEF08A")
    d.ellipse([918, 766, 978, 826], fill="#132238")
    # Twinkling stars
    stars = [(742, 784), (792, 816), (848, 776), (768, 876), (866, 842), (982, 888), (824, 902)]
    for idx, (sx, sy) in enumerate(stars):
        pulse = 0.55 + 0.45 * math.sin(t_sec * 2.8 + idx * 1.4)
        sr = max(2, int(5 * pulse))
        col = "#FEF9C3" if pulse > 0.72 else "#CBD5E1"
        d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=col)
    # Window cross muntins
    d.rectangle([858, 750, 868, 970], fill="#7C5234")
    d.rectangle([704, 855, 1022, 865], fill="#7C5234")

    # Desk mat & thick wooden desk surface
    d.rectangle([0, 1140, W, 1280], fill="#244436")
    d.rectangle([0, 1280, W, H], fill="#8E5B3C")
    d.rectangle([0, 1280, W, 1300], fill="#B68259")
    d.rectangle([0, 1300, W, 1314], fill="#6C4329")

    # Coral coffee mug + gentle animated steam
    d.rounded_rectangle([54, 1205, 140, 1302], radius=16, fill="#E11D48")
    d.arc([124, 1222, 162, 1282], -90, 90, fill="#E11D48", width=10)
    d.rectangle([58, 1206, 136, 1218], fill="#3B1D14")
    for idx in range(2):
        wy = int((t_sec * 28 + idx * 24) % 44)
        sx = 82 + idx * 26 + int(math.sin(t_sec * 3.0 + idx) * 6)
        d.line([(sx, 1198 - wy), (sx + 6, 1176 - wy)], fill=(255, 255, 255, 110), width=4)

    # Stacked notebooks on left of desk
    d.polygon([(172, 1280), (336, 1260), (356, 1300), (190, 1320)], fill="#FACC15")
    d.polygon([(172, 1300), (336, 1280), (356, 1312), (190, 1332)], fill="#DC2626")

    # Room micro-zoom on whisper beats
    if zoom > 1.001:
        nw, nh = int(W / zoom), int(H / zoom)
        left, top = (W - nw) // 2, (H - nh) // 2
        img = img.crop((left, top, left + nw, top + nh)).resize((W, H), Image.Resampling.LANCZOS)

    if dim_level > 0.01:
        alpha = int(min(90, 56 * dim_level))
        shade = Image.new("RGBA", (W, H), (14, 10, 8, alpha))
        img = Image.alpha_composite(img, shade)

    return img


def draw_avatar_and_laptop(frame_rgba, pose, expr, mouth_open, blink, t_sec, pose_dt, laptop_text):
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    # Idle breathing + lively spring pop at beat change
    bob = math.sin(t_sec * 2.5) * 4.5
    spring = -math.exp(-pose_dt * 8.5) * math.sin(pose_dt * 20.0) * 18.0 if pose_dt < 0.5 else 0.0
    oy = int(bob + spring)

    skin = "#C98755"
    skin_dark = "#A8683C"

    # Torso (mustard SkillVault hoodie)
    d.rounded_rectangle([388, 1068 + oy, 692, 1295 + oy], radius=70, fill="#F5B841")
    d.pieslice([488, 1044 + oy, 592, 1110 + oy], 0, 180, fill="#D99B26")
    # Small SkillVault shield mark on chest
    draw_vector_icon(d, "shield_logo", 620, 1152 + oy, 54)

    # Neck & head
    d.rectangle([506, 1018 + oy, 574, 1084 + oy], fill=skin_dark)
    d.ellipse([392, 902 + oy, 426, 950 + oy], fill=skin_dark)
    d.ellipse([654, 902 + oy, 688, 950 + oy], fill=skin_dark)
    d.ellipse([412, 792 + oy, 668, 1048 + oy], fill=skin)
    # Soft cheek warmth
    d.ellipse([434, 954 + oy, 478, 982 + oy], fill=(217, 110, 90, 95))
    d.ellipse([602, 954 + oy, 646, 982 + oy], fill=(217, 110, 90, 95))

    # Hair
    d.pieslice([406, 770 + oy, 674, 952 + oy], 180, 360, fill="#1C1917")
    d.ellipse([424, 766 + oy, 548, 840 + oy], fill="#1C1917")
    d.ellipse([512, 760 + oy, 646, 834 + oy], fill="#1C1917")
    d.arc([508, 750 + oy, 566, 794 + oy], 160, 320, fill="#1C1917", width=9)

    # Glasses
    d.rounded_rectangle([435, 886 + oy, 527, 948 + oy], radius=16, fill=(255, 255, 255, 28), outline="#1C1917", width=7)
    d.rounded_rectangle([553, 886 + oy, 645, 948 + oy], radius=16, fill=(255, 255, 255, 28), outline="#1C1917", width=7)
    d.line([(527, 914 + oy), (553, 914 + oy)], fill="#1C1917", width=7)
    # Subtle lens highlight glints
    d.line([(448, 898 + oy), (464, 914 + oy)], fill=(255, 255, 255, 110), width=4)
    d.line([(566, 898 + oy), (582, 914 + oy)], fill=(255, 255, 255, 110), width=4)

    # Eyes
    if expr == "grin_squint":
        d.arc([462, 902 + oy, 502, 932 + oy], 190, 350, fill="#1C1917", width=6)
        d.arc([578, 902 + oy, 618, 932 + oy], 190, 350, fill="#1C1917", width=6)
    elif blink:
        d.line([(462, 918 + oy), (502, 918 + oy)], fill="#1C1917", width=5)
        d.line([(578, 918 + oy), (618, 918 + oy)], fill="#1C1917", width=5)
    else:
        er = 12 if expr == "wow_o" else 10
        d.ellipse([482 - er, 917 + oy - er, 482 + er, 917 + oy + er], fill="#1C1917")
        d.ellipse([598 - er, 917 + oy - er, 598 + er, 917 + oy + er], fill="#1C1917")
        d.ellipse([485, 910 + oy, 491, 916 + oy], fill="#FFFFFF")
        d.ellipse([601, 910 + oy, 607, 916 + oy], fill="#FFFFFF")

    # Eyebrows driven by expression
    if expr == "sad_frown":
        d.line([(454, 882 + oy), (508, 864 + oy)], fill="#1C1917", width=6)
        d.line([(572, 864 + oy), (626, 882 + oy)], fill="#1C1917", width=6)
    elif expr == "wow_o":
        d.arc([452, 850 + oy, 512, 876 + oy], 185, 355, fill="#1C1917", width=6)
        d.arc([568, 850 + oy, 628, 876 + oy], 185, 355, fill="#1C1917", width=6)
    elif expr == "curious_o":
        d.arc([452, 868 + oy, 510, 888 + oy], 190, 350, fill="#1C1917", width=6)
        d.arc([568, 848 + oy, 628, 874 + oy], 185, 355, fill="#1C1917", width=6)
    elif expr == "focused_smile":
        d.line([(454, 872 + oy), (510, 880 + oy)], fill="#1C1917", width=6)
        d.line([(570, 880 + oy), (626, 872 + oy)], fill="#1C1917", width=6)
    else:
        d.arc([454, 864 + oy, 510, 884 + oy], 190, 350, fill="#1C1917", width=6)
        d.arc([570, 864 + oy, 626, 884 + oy], 190, 350, fill="#1C1917", width=6)

    # Mouth (amplitude lip-sync + expression shape)
    if expr == "sad_frown" and mouth_open < 0.35:
        d.arc([514, 976 + oy, 566, 1006 + oy], 195, 345, fill="#1C1917", width=6)
    elif expr == "focused_smile" and mouth_open < 0.3:
        d.arc([518, 964 + oy, 568, 992 + oy], 10, 145, fill="#1C1917", width=6)
    elif expr in ("wow_o", "curious_o") or (0.28 < mouth_open <= 0.58):
        mr = 18 if expr == "wow_o" else 14
        d.ellipse([540 - mr, 984 + oy - int(mr * 0.9), 540 + mr, 984 + oy + int(mr * 0.9)], fill="#7F1D1D")
    elif mouth_open > 0.58:
        d.pieslice([504, 962 + oy, 576, 1018 + oy], 0, 180, fill="#7F1D1D")
        d.pieslice([516, 988 + oy, 564, 1016 + oy], 0, 180, fill="#F43F5E")
        d.rectangle([514, 966 + oy, 566, 974 + oy], fill="#FFFFFF")
    else:
        d.arc([508, 960 + oy, 572, 1000 + oy], 12, 168, fill="#1C1917", width=6)

    # 8 Expressive Arm Poses
    if pose in ("arms_up", "celebrate"):
        d.line([(412, 1106 + oy), (312, 922 + oy)], fill="#F5B841", width=44)
        d.ellipse([278, 882 + oy, 340, 944 + oy], fill=skin)
        d.line([(668, 1106 + oy), (768, 922 + oy)], fill="#F5B841", width=44)
        d.ellipse([740, 882 + oy, 802, 944 + oy], fill=skin)
        if pose == "celebrate":
            draw_vector_icon(d, "sparkle", 252, 868 + oy, 36, color="#FACC15")
            draw_vector_icon(d, "sparkle", 830, 868 + oy, 36, color="#FACC15")
    elif pose == "hands_hips":
        d.line([(412, 1106 + oy), (316, 1184 + oy), (392, 1244 + oy)], fill="#F5B841", width=38, joint="curve")
        d.ellipse([368, 1218 + oy, 422, 1268 + oy], fill=skin)
        d.line([(668, 1106 + oy), (764, 1184 + oy), (688, 1244 + oy)], fill="#F5B841", width=38, joint="curve")
        d.ellipse([658, 1218 + oy, 712, 1268 + oy], fill=skin)
    elif pose == "hand_chest":
        d.line([(412, 1106 + oy), (366, 1260 + oy)], fill="#F5B841", width=40)
        d.line([(668, 1106 + oy), (568, 1172 + oy)], fill="#F5B841", width=40)
        d.ellipse([534, 1144 + oy, 594, 1200 + oy], fill=skin)
    elif pose == "open_palm":
        d.line([(412, 1106 + oy), (362, 1254 + oy)], fill="#F5B841", width=40)
        d.line([(668, 1106 + oy), (776, 1084 + oy)], fill="#F5B841", width=40)
        d.ellipse([756, 1044 + oy, 816, 1106 + oy], fill=skin)
    elif pose == "high_point":
        d.line([(412, 1106 + oy), (366, 1258 + oy)], fill="#F5B841", width=40)
        d.line([(668, 1106 + oy), (748, 868 + oy)], fill="#F5B841", width=40)
        d.ellipse([724, 834 + oy, 780, 886 + oy], fill=skin)
        d.line([(752, 844 + oy), (752, 774 + oy)], fill=skin, width=18)
    elif pose == "wave":
        wx = int(math.sin(t_sec * 11.0) * 26)
        d.line([(412, 1106 + oy), (366, 1258 + oy)], fill="#F5B841", width=40)
        d.line([(668, 1106 + oy), (772 + wx, 956 + oy)], fill="#F5B841", width=40)
        d.ellipse([748 + wx, 916 + oy, 808 + wx, 980 + oy], fill=skin)
    else:  # thumb_point
        d.line([(412, 1106 + oy), (368, 1256 + oy)], fill="#F5B841", width=40)
        d.line([(668, 1106 + oy), (756, 1002 + oy)], fill="#F5B841", width=40)
        d.ellipse([732, 974 + oy, 788, 1026 + oy], fill=skin)
        d.line([(760, 982 + oy), (760, 926 + oy)], fill=skin, width=16)

    # Laptop on right side of desk with live status
    d.polygon([(748, 1138), (1052, 1138), (1022, 1296), (718, 1296)], fill="#CBD5E1", outline="#64748B", width=4)
    d.polygon([(764, 1152), (1034, 1152), (1008, 1280), (738, 1280)], fill="#0F172A")
    status_col = "#4ADE80" if ("ready" in laptop_text.lower() or "live" in laptop_text.lower() or "rs" in laptop_text.lower()) else "#38BDF8"
    d.ellipse([770, 1170, 786, 1186], fill=status_col)
    d.text((796, 1166), "SkillVault AI", fill="#94A3B8", font=load_font(FONT_BOLD, 18))
    l_lines = wrap_px(d, laptop_text, load_font(FONT_BOLD, 24), 230, max_lines=2)
    for li, ltxt in enumerate(l_lines):
        d.text((768, 1204 + li * 30), ltxt, fill=status_col, font=load_font(FONT_BOLD, 24))

    return Image.alpha_composite(frame_rgba, overlay)


def draw_hud(frame_rgba, day_num, challenge_goal):
    d = ImageDraw.Draw(frame_rgba)
    d.rounded_rectangle([38, 62, W - 38, 138], radius=38, fill="#1C1917", outline="#3E352F", width=3)
    f_top = load_font(FONT_BOLD, 28)
    d.text((70, 84), f"DAY {day_num}/100", fill="#FACC15", font=f_top)
    bar_x0, bar_x1 = 286, 668
    d.rounded_rectangle([bar_x0, 92, bar_x1, 110], radius=9, fill="#44403C")
    fill_w = max(bar_x0 + 24, bar_x0 + int((bar_x1 - bar_x0) * min(1.0, max(0.06, day_num / 100.0))))
    d.rounded_rectangle([bar_x0, 92, fill_w, 110], radius=9, fill="#F59E0B")
    goal_txt = clean_display_text(challenge_goal) or "Rs.1.5L challenge"
    gw = d.textlength(goal_txt, font=f_top)
    d.text((W - 70 - gw, 84), goal_txt, fill="#FFFFFF", font=f_top)


def draw_solid_card(frame_rgba, beat, local_t, beat_dur, day_num):
    ctype = str(beat.get("cardType", "vs_split")).lower().strip()
    ease = 1.0 - (1.0 - min(1.0, local_t / 0.24)) ** 3
    slide_y = int((1.0 - ease) * 32)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = 54, 166 + slide_y, W - 54, 712 + slide_y
    # Soft drop shadow
    d.rounded_rectangle([x0, y0 + 14, x1, y1 + 14], radius=34, fill=(18, 13, 9, 68))
    # SOLID OPAQUE warm cream card — zero background bleeding
    d.rounded_rectangle([x0, y0, x1, y1], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)

    # Category pill badge
    badge_txt = clean_display_text(beat.get("cardBadge", "SKILLVAULT SYSTEM")).upper()
    f_badge = load_font(FONT_BOLD, 24)
    bw = d.textlength(badge_txt, font=f_badge)
    d.rounded_rectangle([x0 + 36, y0 + 32, x0 + 36 + bw + 40, y0 + 82], radius=24, fill="#1C1917")
    d.text((x0 + 56, y0 + 43), badge_txt, fill="#FACC15", font=f_badge)

    stat_raw = clean_display_text(beat.get("bigStat", ""))
    left_txt = clean_display_text(beat.get("leftPill", ""))
    right_txt = clean_display_text(beat.get("rightPill", ""))

    if ctype == "counter":
        # Animated rolling counter on hook!
        m = re.search(r"(\d[\d,]*)", stat_raw)
        disp_stat = stat_raw or "Rs.199"
        if m:
            raw_num = int(m.group(1).replace(",", ""))
            p = min(1.0, local_t / 1.05)
            ep = 1.0 - (1.0 - p) ** 3
            cur_val = max(1, int(raw_num * ep))
            disp_stat = stat_raw[:m.start()] + f"{cur_val:,}" + stat_raw[m.end():]
        f_stat = load_font(FONT_BOLD, 108)
        sw = d.textlength(disp_stat, font=f_stat)
        d.text(((W - sw) / 2, y0 + 132), disp_stat, fill="#DC2626", font=f_stat)
        draw_vector_icon(d, "sparkle", x0 + 96, y0 + 178, 42, color="#F5B841")
        draw_vector_icon(d, "sparkle", x1 - 96, y0 + 178, 42, color="#F5B841")
        f_sub = load_font(FONT_BOLD, 38)
        sub_lines = wrap_px(d, left_txt or "First sale with AI systems", f_sub, x1 - x0 - 100, max_lines=2)
        for idx, line in enumerate(sub_lines):
            lw = d.textlength(line, font=f_sub)
            d.text(((W - lw) / 2, y0 + 286 + idx * 50), line, fill="#1E293B", font=f_sub)
        if right_txt:
            f_pill = load_font(FONT_BOLD, 30)
            pw = d.textlength(right_txt, font=f_pill)
            px0 = (W - pw) / 2 - 30
            d.rounded_rectangle([px0, y0 + 414, px0 + pw + 60, y0 + 480], radius=30, fill="#15803D")
            d.text((px0 + 30, y0 + 430), right_txt, fill="#FFFFFF", font=f_pill)

    elif ctype == "chat_fail":
        # User prompt bubble (purple)
        f_bub = load_font(FONT_BOLD, 34)
        u_lines = wrap_px(d, left_txt or "write an ebook for me", f_bub, 610, max_lines=2)
        uh = 54 + len(u_lines) * 44
        d.rounded_rectangle([x0 + 40, y0 + 126, x0 + 700, y0 + 126 + uh], radius=26, fill="#6D28D9")
        d.text((x0 + 68, y0 + 140), "YOU:", fill="#DDD6FE", font=load_font(FONT_BOLD, 20))
        for li, ltxt in enumerate(u_lines):
            d.text((x0 + 68, y0 + 168 + li * 42), ltxt, fill="#FFFFFF", font=f_bub)

        # Generic AI reply bubble pops in at 0.45s
        if local_t >= 0.42:
            r_lines = wrap_px(d, right_txt or "Chapter 1: Intro (40 pages)...", f_bub, 630, max_lines=3)
            rh = 58 + len(r_lines) * 44
            ry = y0 + 158 + uh
            d.rounded_rectangle([x1 - 710, ry, x1 - 40, ry + rh], radius=26, fill="#E5E7EB", outline="#CBD5E1", width=3)
            d.text((x1 - 680, ry + 14), "AI REPLY:", fill="#64748B", font=load_font(FONT_BOLD, 20))
            for li, ltxt in enumerate(r_lines):
                d.text((x1 - 680, ry + 42 + li * 42), ltxt, fill="#1E293B", font=f_bub)

    elif ctype == "red_pills":
        if stat_raw:
            f_stat = load_font(FONT_BOLD, 70)
            sw = d.textlength(stat_raw, font=f_stat)
            d.text(((W - sw) / 2, y0 + 120), stat_raw, fill="#1C1917", font=f_stat)
        f_pill = load_font(FONT_BOLD, 38)
        p1_txt = left_txt or "BORING OUTPUT"
        p2_txt = right_txt or "SALES: 0"
        d.rounded_rectangle([x0 + 54, y0 + 236, x1 - 54, y0 + 344], radius=26, fill="#BE123C")
        draw_vector_icon(d, "cross", x0 + 114, y0 + 290, 48, color="#FFFFFF", bg="#9F1239")
        d.text((x0 + 162, y0 + 266), p1_txt[:24], fill="#FFFFFF", font=f_pill)
        if local_t >= 0.35:
            d.rounded_rectangle([x0 + 54, y0 + 372, x1 - 54, y0 + 480], radius=26, fill="#991B1B")
            draw_vector_icon(d, "warning", x0 + 114, y0 + 426, 48, color="#FACC15")
            d.text((x0 + 162, y0 + 402), p2_txt[:24], fill="#FEF08A", font=f_pill)

    elif ctype == "secret_punch":
        f_top = load_font(FONT_BOLD, 42)
        t_line = left_txt or "Not 1 random prompt..."
        tw = d.textlength(t_line, font=f_top)
        d.text(((W - tw) / 2, y0 + 164), t_line, fill="#475569", font=f_top)
        f_big = load_font(FONT_BOLD, 102)
        b_line = stat_raw or "5 STEPS"
        bw2 = d.textlength(b_line, font=f_big)
        d.text(((W - bw2) / 2, y0 + 242), b_line, fill="#DC2626", font=f_big)
        d.rounded_rectangle([W // 2 - 170, y0 + 382, W // 2 + 170, y0 + 394], radius=6, fill="#F5B841")
        if right_txt:
            f_sm = load_font(FONT_BOLD, 32)
            rw = d.textlength(right_txt, font=f_sm)
            d.text(((W - rw) / 2, y0 + 422), right_txt, fill="#1E293B", font=f_sm)

    elif ctype == "checklist":
        raw_items = beat.get("listItems")
        items = [clean_display_text(x) for x in raw_items if clean_display_text(x)][:5] if isinstance(raw_items, list) and raw_items else []
        if not items:
            items = [x for x in [left_txt, right_txt, stat_raw] if x][:3] or ["Step 1: Validate Topic", "Step 2: Structure Outline", "Step 3: Price & Launch"]
        f_row = load_font(FONT_BOLD, 32)
        step_gap = (beat_dur * 0.65) / max(1, len(items))
        row_h = 74 if len(items) <= 4 else 64
        for idx, itxt in enumerate(items):
            if local_t >= idx * step_gap * 0.85:
                ry = y0 + 114 + idx * (row_h + 12)
                d.rounded_rectangle([x0 + 42, ry, x1 - 42, ry + row_h], radius=18, fill="#FFFFFF", outline="#E2D8C3", width=3)
                d.ellipse([x0 + 60, ry + 11, x0 + 60 + row_h - 22, ry + row_h - 11], fill="#F5B841")
                f_n = load_font(FONT_BOLD, 26)
                d.text((x0 + 78, ry + (row_h - 32) // 2), str(idx + 1), fill="#1C1917", font=f_n)
                disp = wrap_px(d, itxt, f_row, x1 - x0 - 200, max_lines=1)
                d.text((x0 + 132, ry + (row_h - 36) // 2), disp[0] if disp else itxt, fill="#1C1917", font=f_row)

    elif ctype == "cta_gift":
        draw_vector_icon(d, "gift", x1 - 92, y0 + 72, 68, color="#DC2626")
        f_big = load_font(FONT_BOLD, 66)
        headline = stat_raw or 'COMMENT "PROMPT"'
        hl_lines = wrap_px(d, headline, f_big, x1 - x0 - 100, max_lines=1)
        ht = hl_lines[0] if hl_lines else headline
        hw = d.textlength(ht, font=f_big)
        d.text(((W - hw) / 2, y0 + 148), ht, fill="#DC2626", font=f_big)

        f_sub = load_font(FONT_BOLD, 34)
        sub_line = left_txt or "or drop a fire emoji for instant link"
        sw = d.textlength(sub_line, font=f_sub)
        sx = (W - sw) / 2
        d.text((sx, y0 + 242), sub_line, fill="#1E293B", font=f_sub)
        draw_vector_icon(d, "flame", sx - 32, y0 + 260, 34, color="#EA580C")

        # Animated DM Toast Bubble slides in halfway
        if local_t >= 0.45:
            d.rounded_rectangle([x0 + 110, y0 + 318, x1 - 110, y0 + 394], radius=36, fill="#15803D")
            draw_vector_icon(d, "check", x0 + 160, y0 + 356, 40, color="#FFFFFF", bg="#166534")
            f_t = load_font(FONT_BOLD, 30)
            msg = "Exact link sent straight to your DM"
            mw = d.textlength(msg, font=f_t)
            d.text(((W - mw) / 2 + 22, y0 + 338), msg, fill="#FFFFFF", font=f_t)

        f_bot = load_font(FONT_BOLD, 28)
        b_msg = right_txt or f"Follow for Day {day_num + 1}/100"
        bw3 = d.textlength(b_msg, font=f_bot)
        d.text(((W - bw3) / 2, y0 + 440), b_msg, fill="#64748B", font=f_bot)

    else:  # vs_split
        if stat_raw:
            f_stat = load_font(FONT_BOLD, 56)
            sw = d.textlength(stat_raw, font=f_stat)
            d.text(((W - sw) / 2, y0 + 108), stat_raw, fill="#0F172A", font=f_stat)
        d.rounded_rectangle([x0 + 36, y0 + 198, W // 2 - 14, y1 - 54], radius=24, fill="#BE123C")
        d.rounded_rectangle([W // 2 + 14, y0 + 198, x1 - 36, y1 - 54], radius=24, fill="#15803D")
        draw_vector_icon(d, "cross", x0 + 88, y0 + 248, 42, color="#FFFFFF", bg="#9F1239")
        draw_vector_icon(d, "check", W // 2 + 66, y0 + 248, 42, color="#FFFFFF", bg="#166534")
        f_p = load_font(FONT_BOLD, 33)
        for li, ln in enumerate(wrap_px(d, left_txt or "1 Prompt = Waste", f_p, 385, max_lines=3)):
            d.text((x0 + 62, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)
        for li, ln in enumerate(wrap_px(d, right_txt or "5 Steps = Sales", f_p, 385, max_lines=3)):
            d.text((W // 2 + 40, y0 + 296 + li * 48), ln, fill="#FFFFFF", font=f_p)

    return Image.alpha_composite(frame_rgba, overlay)


def draw_karaoke_caption(frame_rgba, w_timings, t_sec, highlight_fallback=""):
    if not w_timings:
        return frame_rgba

    # Determine active word index
    active_idx = 0
    for i, (s0, s1, _) in enumerate(w_timings):
        if t_sec >= s0:
            active_idx = i

    # Group into crisp chunks of max 6 words so captions stay 1-2 short punchy lines
    chunk_size = 6
    c_start = (active_idx // chunk_size) * chunk_size
    c_end = min(len(w_timings), c_start + chunk_size)
    chunk_words = [clean_display_text(w_timings[i][2]) for i in range(c_start, c_end)]
    chunk_words = [w for w in chunk_words if w]
    if not chunk_words:
        return frame_rgba
    local_active = min(len(chunk_words) - 1, active_idx - c_start)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    f_sub = load_font(FONT_BOLD, 44)
    space_w = d.textlength(" ", font=f_sub)

    # Split chunk into 1 or 2 balanced lines fitting inside 860px safe width
    max_line_w = 840
    lines = []
    cur = []
    cur_w = 0
    for idx, w in enumerate(chunk_words):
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
        [78, y_top, W - 78, y_top + box_h],
        radius=26,
        fill=(26, 20, 16, 238),
        outline=(78, 64, 52, 220),
        width=3,
    )

    for r_i, line in enumerate(lines):
        total_w = sum(item[2] for item in line) + space_w * max(0, len(line) - 1)
        x = (W - total_w) / 2
        y = y_top + 22 + r_i * line_h
        for idx, w, ww in line:
            is_active = (idx == local_active) or (
                highlight_fallback and highlight_fallback.lower() in w.lower() and idx == local_active
            )
            if is_active:
                d.rounded_rectangle([x - 10, y - 6, x + ww + 10, y + 52], radius=14, fill="#FACC15")
                d.text((x, y - 2), w, fill="#1C1917", font=f_sub)
            else:
                d.text((x, y), w, fill="#FFFFFF", font=f_sub)
            x += ww + space_w

    return Image.alpha_composite(frame_rgba, overlay)


def generate_cover(day_num, headline, keyword, price, challenge_goal):
    cov = draw_room_rgba(1.2, 0.0, 1.0)
    cov = draw_avatar_and_laptop(cov, "celebrate", "grin_squint", 0.0, False, 0.5, 1.0, f"topmate: Rs.{price}")
    draw_hud(cov, day_num, challenge_goal)
    d = ImageDraw.Draw(cov)
    d.rounded_rectangle([54, 166, W - 54, 712], radius=34, fill=(251, 247, 238, 255), outline="#E2D8C3", width=4)
    f_h = load_font(FONT_BOLD, 62)
    for i, line in enumerate(wrap_px(d, headline.upper(), f_h, W - 200, max_lines=3)):
        d.text((96, 214 + i * 78), line, fill="#0F172A", font=f_h)
    d.rounded_rectangle([88, 496, W // 2 - 14, 668], radius=24, fill="#BE123C")
    d.rounded_rectangle([W // 2 + 14, 496, W - 88, 668], radius=24, fill="#15803D")
    f_p = load_font(FONT_BOLD, 34)
    d.text((120, 536), "OLD WAY =", fill="#FFFFFF", font=f_p)
    d.text((120, 582), "0 SALES", fill="#FEF08A", font=f_p)
    d.text((W // 2 + 46, 536), "AI SYSTEM =", fill="#FFFFFF", font=f_p)
    d.text((W // 2 + 46, 582), f"Rs.{price} KIT", fill="#FEF08A", font=f_p)
    d.rounded_rectangle([78, 1380, W - 78, 1484], radius=28, fill="#1C1917", outline="#FACC15", width=4)
    cta = f'COMMENT "{keyword.upper()}" BELOW'
    f_c = load_font(FONT_BOLD, 38)
    cw = d.textlength(cta, font=f_c)
    cx = (W - cw) / 2
    d.text((cx, 1412), cta, fill="#FACC15", font=f_c)
    draw_vector_icon(d, "flame", cx - 34, 1432, 34, color="#EA580C")
    os.makedirs("output", exist_ok=True)
    cov.convert("RGB").save("output/cover.jpg", "JPEG", quality=93)


def normalize_beats(data, fallback_script, day_num, keyword, price):
    raw_beats = data.get("beats")
    if not isinstance(raw_beats, list) or not raw_beats:
        return [
            {
                "narration": f"This 5-step AI system got my first Rs.{price} sale online.",
                "emotion": "excited", "pose": "arms_up", "expression": "happy_d",
                "cardType": "counter", "cardBadge": f"DAY {day_num} PROOF",
                "bigStat": f"Rs.{price}", "leftPill": "First digital sale with AI",
                "rightPill": "Copy-paste ready", "laptopText": f"topmate: Rs.{price}", "sfx": "coin_roll",
            },
            {
                "narration": "Most people just ask AI: write an ebook. Result? Generic boring text.",
                "emotion": "sigh", "pose": "hands_hips", "expression": "sad_frown",
                "cardType": "red_pills", "cardBadge": "THE MISTAKE",
                "bigStat": "RESULT?", "leftPill": "BORING OUTPUT", "rightPill": "SALES: 0",
                "laptopText": "draft: failed", "sfx": "fail_thud",
            },
            {
                "narration": "Here is the real secret. It is not one prompt. It is 5 steps.",
                "emotion": "whisper", "pose": "hand_chest", "expression": "focused_smile",
                "cardType": "secret_punch", "cardBadge": "REAL SECRET",
                "bigStat": "5 STEPS", "leftPill": "Not 1 random prompt...",
                "rightPill": "Simple repeatable system", "laptopText": "secret: loaded",
                "sfx": "whisper_whoosh", "dimRoom": True,
            },
            {
                "narration": "Step 1 topic test. Step 2 outline. Step 3 draft. Step 4 title and price.",
                "emotion": "punchy", "pose": "high_point", "expression": "happy_d",
                "cardType": "checklist", "cardBadge": "5-STEP SYSTEM",
                "listItems": ["Topic test (will people pay?)", "Crisp outline", "Fast chapter draft", "Hook title + pricing"],
                "laptopText": "building kit...", "sfx": "pill_pop",
            },
            {
                "narration": f"Comment {keyword} or drop a fire emoji below and I will DM the exact link. Day {day_num} of 100.",
                "emotion": "upbeat", "pose": "wave", "expression": "grin_squint",
                "cardType": "cta_gift", "cardBadge": "FREE LINK IN DM",
                "bigStat": f'COMMENT "{keyword}"', "leftPill": "or drop a fire emoji for link",
                "rightPill": f"Follow for Day {day_num + 1}/100", "laptopText": "topmate: ready!", "sfx": "chime",
            },
        ]

    # Backward compatibility with older 5-beat Agent 2 payloads
    out = []
    for i, b in enumerate(raw_beats):
        nb = dict(b)
        nb.setdefault("cardType", FALLBACK_CARD_CYCLE[i % len(FALLBACK_CARD_CYCLE)])
        raw_pose = str(nb.get("pose", "")).lower().strip()
        if raw_pose == "point":
            raw_pose = "thumb_point"
        elif raw_pose == "chest":
            raw_pose = "hand_chest"
        elif not raw_pose:
            raw_pose = FALLBACK_POSE_CYCLE[i % len(FALLBACK_POSE_CYCLE)]
        nb["pose"] = raw_pose
        nb.setdefault("expression", "focused_smile" if nb.get("emotion") == "whisper" else "happy_d")
        nb.setdefault("emotion", "whisper" if nb.get("dimRoom") else "conversational")
        nb.setdefault("laptopText", "gemini: building..." if i < len(raw_beats) - 2 else f"topmate: Rs.{price}")
        if not nb.get("narration"):
            nb["narration"] = nb.get("subtitle") or ""
        out.append(nb)

    if not any(b.get("narration", "").strip() for b in out) and fallback_script:
        out[0]["narration"] = fallback_script
    return out


async def main():
    raw_env = os.environ.get("REEL_PAYLOAD", "{}").strip()
    data = json.loads(raw_env) if raw_env else {}
    fallback_script = data.get(
        "voiceoverScript",
        "This 5-step AI system got my first digital product sale. Comment PROMPT below.",
    )
    voice = data.get("voiceId", "en-IN-PrabhatNeural")
    day_num = int(data.get("challengeDay", 18))
    keyword = str(data.get("dmKeyword", "PROMPT")).upper().strip() or "PROMPT"
    price = str(data.get("price", "199")).strip() or "199"
    challenge_goal = str(data.get("challengeGoal", "Rs.1.5L challenge"))

    beats = normalize_beats(data, fallback_script, day_num, keyword, price)
    wav_path, total_sec, amps, timeline = await build_audio_timeline(beats, fallback_script, voice)
    total_frames = max(FPS * 4, int(total_sec * FPS))

    generate_cover(
        day_num,
        data.get("coverHeadline", "5 AI PROMPTS FOR FIRST SALE"),
        keyword,
        price,
        challenge_goal,
    )

    os.makedirs("output", exist_ok=True)
    log_file = open("ffmpeg_log.txt", "wb")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-",
            "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "21",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-shortest",
            "output/reel.mp4",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log_file,
    )

    dim_cur = 0.0
    zoom_cur = 1.0
    t_idx = 0

    for f_idx in range(total_frames):
        t_sec = f_idx / float(FPS)
        while t_idx < len(timeline) - 1 and t_sec >= timeline[t_idx]["end_s"]:
            t_idx += 1
        seg = timeline[t_idx]
        beat = seg["beat"]
        local_t = max(0.0, t_sec - seg["start_s"])

        # Smooth room dim & zoom transitions for whisper beats
        wants_dim = bool(beat.get("dimRoom")) or beat.get("emotion") in ("whisper", "warm_whisper")
        dim_target = 1.0 if wants_dim else 0.0
        zoom_target = 1.055 if wants_dim else 1.0
        dim_cur += (dim_target - dim_cur) * 0.14
        zoom_cur += (zoom_target - zoom_cur) * 0.12

        # Pose overrides for intro hook & outro visual loop
        pose = beat.get("pose", "thumb_point")
        if t_idx == 0 and local_t > 1.7:
            pose = "arms_up"
        if t_idx == len(timeline) - 1 and seg["dur_s"] - local_t < 1.8:
            pose = "arms_up"

        amp = amps[f_idx] if f_idx < len(amps) else 0.0
        blink = (f_idx % 78) in (0, 1, 2)

        frame = draw_room_rgba(t_sec, dim_cur, zoom_cur)
        frame = draw_avatar_and_laptop(
            frame,
            pose,
            beat.get("expression", "happy_d"),
            amp,
            blink,
            t_sec,
            local_t,
            clean_display_text(beat.get("laptopText", "SkillVault AI")),
        )
        draw_hud(frame, day_num, challenge_goal)
        frame = draw_solid_card(frame, beat, local_t, seg["dur_s"], day_num)
        frame = draw_karaoke_caption(frame, seg["word_timings"], t_sec, beat.get("highlightWord", ""))

        proc.stdin.write(frame.convert("RGB").tobytes())

    proc.stdin.close()
    rc = proc.wait()
    log_file.close()
    if rc != 0:
        with open("ffmpeg_log.txt", "r", encoding="utf-8", errors="ignore") as lf:
            tail = lf.read()[-1200:]
        raise RuntimeError(f"FFmpeg failed ({rc}):\n{tail}")


if __name__ == "__main__":
    asyncio.run(main())
