import asyncio
import json
import math
import os
import subprocess
import struct
import textwrap
import wave
import edge_tts
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FPS = 24
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

def load_font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()

async def generate_tts(script_text, voice, wav_path):
    mp3_path = "temp_voice.mp3"
    communicate = edge_tts.Communicate(script_text, voice, rate="+6%")
    await communicate.save(mp3_path)
    subprocess.run(
        ["ffmpeg", "-y", "-i", mp3_path, "-ar", "24000", "-ac", "1", wav_path],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )

def analyze_amplitude(wav_path):
    with wave.open(wav_path, "rb") as wf:
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
        samples = struct.unpack(f"<{len(frames)//2}h", frames)
    total_sec = len(samples) / rate
    samples_per_frame = max(1, int(rate / FPS))
    amps = []
    for i in range(0, len(samples), samples_per_frame):
        chunk = samples[i:i + samples_per_frame]
        rms = math.sqrt(sum(s * s for s in chunk) / max(1, len(chunk)))
        amps.append(min(1.0, rms / 4500.0))
    return total_sec, amps

def draw_base_room():
    img = Image.new("RGB", (W, H), "#EFE7D6")
    d = ImageDraw.Draw(img)
    d.polygon([(340, 0), (740, 0), (960, 620), (120, 620)], fill="#F7F1E3")
    d.rectangle([534, 0, 546, 130], fill="#292524")
    d.pieslice([470, 110, 610, 195], 180, 360, fill="#1C1917")
    d.rounded_rectangle([40, 955, 430, 982], radius=8, fill="#9A6B43")
    for col, x1, y1, x2 in [("#DC2626", 65, 845, 95), ("#2563EB", 102, 855, 132), ("#16A34A", 138, 840, 168), ("#D97706", 174, 860, 204)]:
        d.rectangle([x1, y1, x2, 955], fill=col)
    d.pieslice([260, 885, 355, 975], 0, 180, fill="#C25934")
    d.ellipse([272, 855, 343, 910], fill="#15803D")
    d.rectangle([660, 740, 1040, 980], fill="#E7DEC8", outline="#B08968", width=10)
    d.rectangle([0, 1145, W, 1280], fill="#2F5241")
    d.rectangle([0, 1280, W, H], fill="#9C6644")
    d.rectangle([0, 1280, W, 1302], fill="#B07D56")
    d.rounded_rectangle([55, 1210, 145, 1305], radius=18, fill="#E11D48")
    d.arc([130, 1225, 168, 1285], -90, 90, fill="#E11D48", width=10)
    d.polygon([(180, 1285), (340, 1265), (360, 1305), (195, 1325)], fill="#FACC15")
    d.polygon([(180, 1305), (340, 1285), (360, 1315), (195, 1335)], fill="#E11D48")
    return img

def draw_avatar_and_props(img, pose, mouth_open, blink):
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([395, 1070, 685, 1285], radius=65, fill="#FACC15")
    d.rectangle([585, 1145, 635, 1175], fill="#E11D48")
    d.rectangle([510, 1025, 570, 1085], fill="#C68652")
    d.ellipse([415, 795, 665, 1045], fill="#D49563")
    d.pieslice([410, 780, 670, 955], 180, 360, fill="#1C1917")
    d.arc([515, 762, 565, 805], 160, 320, fill="#1C1917", width=8)
    d.ellipse([396, 900, 426, 945], fill="#C68652")
    d.ellipse([654, 900, 684, 945], fill="#C68652")
    d.rounded_rectangle([438, 888, 526, 946], radius=16, outline="#1C1917", width=7)
    d.rounded_rectangle([554, 888, 642, 946], radius=16, outline="#1C1917", width=7)
    d.line([(526, 914), (554, 914)], fill="#1C1917", width=7)
    if blink:
        d.line([(465, 918), (500, 918)], fill="#1C1917", width=5)
        d.line([(580, 918), (615, 918)], fill="#1C1917", width=5)
    else:
        d.ellipse([472, 907, 492, 927], fill="#1C1917")
        d.ellipse([588, 907, 608, 927], fill="#1C1917")
    d.arc([455, 868, 510, 888], 190, 350, fill="#1C1917", width=6)
    d.arc([570, 868, 625, 888], 190, 350, fill="#1C1917", width=6)
    if mouth_open > 0.55:
        d.pieslice([508, 962, 572, 1016], 0, 180, fill="#7F1D1D")
        d.pieslice([518, 986, 562, 1014], 0, 180, fill="#F43F5E")
    elif mouth_open > 0.22:
        d.ellipse([516, 970, 564, 1002], fill="#7F1D1D")
    else:
        d.arc([515, 965, 565, 995], 15, 165, fill="#1C1917", width=6)

    if pose == "celebrate":
        d.line([(415, 1110), (315, 935)], fill="#D49563", width=34)
        d.ellipse([285, 895, 345, 955], fill="#D49563")
        d.line([(665, 1110), (765, 935)], fill="#D49563", width=34)
        d.ellipse([735, 895, 795, 955], fill="#D49563")
    elif pose == "chest":
        d.line([(415, 1110), (370, 1255)], fill="#D49563", width=34)
        d.line([(665, 1110), (575, 1165)], fill="#D49563", width=34)
        d.ellipse([545, 1140, 600, 1190], fill="#D49563")
    else:
        d.line([(415, 1110), (375, 1255)], fill="#D49563", width=34)
        d.line([(665, 1110), (755, 1015)], fill="#D49563", width=34)
        d.ellipse([732, 985, 782, 1035], fill="#D49563")
        d.line([(757, 995), (757, 945)], fill="#D49563", width=16)

    d.polygon([(745, 1135), (1055, 1135), (1025, 1295), (715, 1295)], fill="#CBD5E1", outline="#64748B", width=4)
    d.polygon([(762, 1152), (1035, 1152), (1010, 1278), (738, 1278)], fill="#1E293B")
    d.text((805, 1200), "SkillVault AI", fill="#38BDF8", font=load_font(FONT_BOLD, 28))

def draw_hud_and_cards(img, day_num, beat, subtitle_text, highlight_word):
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([40, 75, W - 40, 152], radius=38, fill="#1C1917")
    f_top = load_font(FONT_BOLD, 30)
    d.text((72, 97), f"DAY {day_num}/100", fill="#FACC15", font=f_top)
    d.rounded_rectangle([295, 106, 650, 124], radius=9, fill="#44403C")
    fill_w = 295 + int(355 * min(1.0, max(0.08, day_num / 100.0)))
    d.rounded_rectangle([295, 106, fill_w, 124], radius=9, fill="#F59E0B")
    d.text((685, 97), "Rs.1.5L challenge", fill="#FFFFFF", font=f_top)

    d.rounded_rectangle([45, 185, W - 45, 735], radius=36, fill="#FAF6EE", outline="#E5DEC9", width=4)
    d.text((90, 225), beat.get("cardBadge", "SKILLVAULT SECRET"), fill="#1E293B", font=load_font(FONT_BOLD, 32))
    if beat.get("bigStat"):
        d.text((90, 305), beat["bigStat"], fill="#DC2626", font=load_font(FONT_BOLD, 74))

    d.rounded_rectangle([80, 445, 520, 645], radius=24, fill="#BE123C")
    d.rounded_rectangle([555, 445, 1000, 645], radius=24, fill="#15803D")
    f_pill = load_font(FONT_BOLD, 34)
    for idx, line in enumerate(textwrap.wrap(beat.get("leftPill", "1 Prompt = Waste"), width=16)[:3]):
        d.text((110, 480 + idx * 46), line, fill="#FFFFFF", font=f_pill)
    for idx, line in enumerate(textwrap.wrap(beat.get("rightPill", "5 Steps = Sales"), width=16)[:3]):
        d.text((585, 480 + idx * 46), line, fill="#FFFFFF", font=f_pill)

    if subtitle_text:
        f_sub = load_font(FONT_BOLD, 44)
        wrapped = textwrap.wrap(subtitle_text, width=28)[:2]
        box_h = 74 + len(wrapped) * 56
        y1 = 1365
        d.rounded_rectangle([95, y1, W - 95, y1 + box_h], radius=26, fill="#1C1917")
        for row_i, line in enumerate(wrapped):
            words = line.split(" ")
            line_w = sum(d.textlength(w + " ", font=f_sub) for w in words)
            cur_x = (W - line_w) / 2
            cur_y = y1 + 32 + row_i * 56
            for w in words:
                is_hi = highlight_word and highlight_word.lower() in w.lower()
                if is_hi:
                    ww = d.textlength(w, font=f_sub)
                    d.rounded_rectangle([cur_x - 8, cur_y - 4, cur_x + ww + 8, cur_y + 50], radius=10, fill="#FACC15")
                    d.text((cur_x, cur_y), w, fill="#1C1917", font=f_sub)
                else:
                    d.text((cur_x, cur_y), w, fill="#FFFFFF", font=f_sub)
                cur_x += d.textlength(w + " ", font=f_sub)

def generate_cover(base_room, day_num, headline, keyword, price):
    cov = base_room.copy()
    draw_avatar_and_props(cov, "celebrate", 0.0, False)
    d = ImageDraw.Draw(cov)
    d.rounded_rectangle([40, 75, W - 40, 152], radius=38, fill="#1C1917")
    f_top = load_font(FONT_BOLD, 30)
    d.text((72, 97), f"DAY {day_num}/100", fill="#FACC15", font=f_top)
    d.text((685, 97), "Rs.1.5L challenge", fill="#FFFFFF", font=f_top)
    d.rounded_rectangle([45, 185, W - 45, 740], radius=36, fill="#FAF6EE", outline="#E5DEC9", width=4)
    f_h = load_font(FONT_BOLD, 62)
    for i, line in enumerate(textwrap.wrap(headline.upper(), width=18)[:3]):
        d.text((90, 230 + i * 78), line, fill="#0F172A", font=f_h)
    d.rounded_rectangle([80, 500, 520, 680], radius=24, fill="#BE123C")
    d.rounded_rectangle([555, 500, 1000, 680], radius=24, fill="#15803D")
    f_p = load_font(FONT_BOLD, 34)
    d.text((115, 545), "OLD WAY =\n0 SALES X", fill="#FFFFFF", font=f_p)
    d.text((590, 545), f"AI SYSTEM =\nRs.{price} KIT", fill="#FFFFFF", font=f_p)
    d.rounded_rectangle([75, 1545, W - 75, 1645], radius=24, fill="#1C1917", outline="#FACC15", width=4)
    d.text((120, 1575), f'COMMENT "{keyword}" FOR LINK', fill="#FACC15", font=load_font(FONT_BOLD, 36))
    os.makedirs("output", exist_ok=True)
    cov.save("output/cover.jpg", "JPEG", quality=92)

async def main():
    data = json.loads(os.environ.get("REEL_PAYLOAD", "{}"))
    script = data.get("voiceoverScript", "Ee 5 AI prompts tho naa first digital product sale vachindhi. Kindha PROMPT ani comment cheyyandi.")
    voice = data.get("voiceId", "en-IN-PrabhatNeural")
    day_num = int(data.get("challengeDay", 18))
    beats = data.get("beats") or [{"cardBadge": "AI SECRET", "bigStat": "Rs.199 KIT", "leftPill": "Basic Prompt = Waste", "rightPill": "SkillVault = Sales", "subtitle": script, "highlightWord": "PROMPT", "pose": "point"}]

    wav_path = "voice.wav"
    await generate_tts(script, voice, wav_path)
    duration, amps = analyze_amplitude(wav_path)
    total_frames = max(FPS * 5, int(duration * FPS))

    base_room = draw_base_room()
    generate_cover(base_room, day_num, data.get("coverHeadline", "5 AI PROMPTS FOR FIRST SALE"), data.get("dmKeyword", "PROMPT"), data.get("price", "199"))

    os.makedirs("frames", exist_ok=True)
    frames_per_beat = max(1, total_frames // len(beats))
    for f_idx in range(total_frames):
        beat = beats[min(len(beats) - 1, f_idx // frames_per_beat)]
        amp = amps[f_idx] if f_idx < len(amps) else 0.0
        blink = (f_idx % 95) in (0, 1, 2)
        frame = base_room.copy()
        draw_avatar_and_props(frame, beat.get("pose", "point"), amp, blink)
        draw_hud_and_cards(frame, day_num, beat, beat.get("subtitle", ""), beat.get("highlightWord", ""))
        frame.save(f"frames/f_{f_idx:05d}.png")

    subprocess.run([
        "ffmpeg", "-y", "-framerate", str(FPS),
        "-i", "frames/f_%05d.png", "-i", wav_path,
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
        "-c:a", "aac", "-b:a", "128k", "-shortest",
        "output/reel.mp4"
    ], check=True)

if __name__ == "__main__":
    asyncio.run(main())
