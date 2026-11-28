"""Fallback video renderer using Pillow scene cards (with Indic font support + scene images) + real WAV durations + ffmpeg concat."""

import argparse
import json
from pathlib import Path
import subprocess
import textwrap
import wave

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Pillow is installed in the render container (python3-pil)
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]

GOOGLE_BLUE = (66, 133, 244)
GOOGLE_RED = (234, 67, 53)
GOOGLE_YELLOW = (251, 188, 4)
GOOGLE_GREEN = (52, 168, 83)
ACCENTS = [GOOGLE_BLUE, GOOGLE_RED, GOOGLE_YELLOW, GOOGLE_GREEN]
AUDIO_TAIL_SECONDS = 0.30

_SCRIPT_FONT_STEMS: dict[str, list[str]] = {
    "hi": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "mr": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "ne": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "mai": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "bho": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "awa": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "mag": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "hne": ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"],
    "bn": ["NotoSansBengali-Bold.ttf", "NotoSansBengali-Regular.ttf"],
    "as": ["NotoSansBengali-Bold.ttf", "NotoSansBengali-Regular.ttf"],
    "mni": ["NotoSansBengali-Bold.ttf", "NotoSansBengali-Regular.ttf"],
    "ta": ["NotoSansTamil-Bold.ttf", "NotoSansTamil-Regular.ttf"],
    "te": ["NotoSansTelugu-Bold.ttf", "NotoSansTelugu-Regular.ttf"],
    "kn": ["NotoSansKannada-Bold.ttf", "NotoSansKannada-Regular.ttf"],
    "gu": ["NotoSansGujarati-Bold.ttf", "NotoSansGujarati-Regular.ttf"],
    "ml": ["NotoSansMalayalam-Bold.ttf", "NotoSansMalayalam-Regular.ttf"],
    "pa": ["NotoSansGurmukhi-Bold.ttf", "NotoSansGurmukhi-Regular.ttf"],
    "or": ["NotoSansOriya-Bold.ttf", "NotoSansOriya-Regular.ttf"],
    "si": ["NotoSansSinhala-Bold.ttf", "NotoSansSinhala-Regular.ttf"],
    "sat": ["NotoSansOlChiki-Bold.ttf", "NotoSansOlChiki-Regular.ttf"],
    "ar": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "arz": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "arb": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "fa": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "prs": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "pbt": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "sd": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "ug": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "ckb": ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"],
    "he": ["NotoSansHebrew-Bold.ttf", "NotoSansHebrew-Regular.ttf"],
    "th": ["NotoSansThai-Bold.ttf", "NotoSansThai-Regular.ttf"],
    "lo": ["NotoSansLao-Bold.ttf", "NotoSansLao-Regular.ttf"],
    "km": ["NotoSansKhmer-Bold.ttf", "NotoSansKhmer-Regular.ttf"],
    "my": ["NotoSansMyanmar-Bold.ttf", "NotoSansMyanmar-Regular.ttf"],
    "am": ["NotoSansEthiopic-Bold.ttf", "NotoSansEthiopic-Regular.ttf"],
    "ti": ["NotoSansEthiopic-Bold.ttf", "NotoSansEthiopic-Regular.ttf"],
    "ka": ["NotoSansGeorgian-Bold.ttf", "NotoSansGeorgian-Regular.ttf"],
    "hy": ["NotoSansArmenian-Bold.ttf", "NotoSansArmenian-Regular.ttf"],
    "dz": ["NotoSerifTibetan-Bold.ttf", "NotoSerifTibetan-Regular.ttf"],
    "zh": ["NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc"],
    "yue": ["NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc"],
    "ja": ["NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc"],
    "ko": ["NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc"],
}


def _compact_num(val: float, decimals: int = 2) -> str:
    text = f"{val:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _indian_group(integer_part: str) -> str:
    if len(integer_part) <= 3:
        return integer_part
    last3 = integer_part[-3:]
    rest = integer_part[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return ",".join(reversed(groups)) + "," + last3


def format_indian_number(value: float, unit: str) -> str:
    """Format a number into compact Indian / standard display units."""
    n = float(value)
    sign = "-" if n < 0 else ""
    a = abs(n)

    if unit == "INR":
        if a >= 1e7:
            return f"{sign}₹{_compact_num(a / 1e7, 2)} Cr"
        if a >= 1e5:
            return f"{sign}₹{_compact_num(a / 1e5, 2)} lakh"
        if a >= 100:
            return f"{sign}₹{_indian_group(str(int(round(a))))}"
        return f"{sign}₹{_compact_num(a, 1)}"

    if unit == "USD":
        if a >= 1e9:
            return f"{sign}${_compact_num(a / 1e9, 2)}B"
        if a >= 1e6:
            return f"{sign}${_compact_num(a / 1e6, 2)}M"
        if a >= 1e3:
            return f"{sign}${_compact_num(a / 1e3, 2)}K"
        return f"{sign}${_compact_num(a, 2)}"

    if unit == "%":
        return f"{sign}{_compact_num(a, 1)}%"
    if unit in ("months", "years"):
        return f"{sign}{_compact_num(a, 1)}"

    if a >= 1e9:
        return f"{sign}{_compact_num(a / 1e9, 2)}B"
    if a >= 1e6:
        return f"{sign}{_compact_num(a / 1e6, 2)}M"
    return f"{sign}{_indian_group(str(int(round(a))))}" if a >= 100 and a == int(a) else f"{sign}{_compact_num(a, 1)}"


def fill_text(text: str, facts: list[dict]) -> str:
    result = text
    for fact in facts:
        placeholder = "{" + fact["id"] + "}"
        if placeholder in result:
            formatted = fact.get("display_value") or format_indian_number(float(fact["value"]), fact.get("unit", ""))
            result = result.replace(placeholder, formatted)
    return result


def read_wav_duration(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    except Exception:
        return None


def load_font(size: int, language: str = "en-IN"):
    tag = (language or "en-IN").strip()
    lang_prefix = tag.split("-")[0].lower()
    if "-arab" in tag.lower():
        script_files = ["NotoSansArabic-Bold.ttf", "NotoSansArabic-Regular.ttf"]
    elif "-deva" in tag.lower():
        script_files = ["NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"]
    else:
        script_files = _SCRIPT_FONT_STEMS.get(lang_prefix, [])
    font_dirs = [
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/share/fonts/opentype/noto"),
        Path("/usr/share/fonts/truetype/inter"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/System/Library/Fonts/Supplemental"),
        Path("/System/Library/Fonts"),
    ]
    candidates: list[Path] = []
    for fname in script_files:
        for d in font_dirs:
            candidates.append(d / fname)

    for fname in ("NotoSans-Bold.ttf", "NotoSans-Regular.ttf", "DejaVuSans-Bold.ttf", "Arial Unicode.ttf"):
        for d in font_dirs:
            candidates.append(d / fname)

    for candidate in candidates:
        if candidate.exists():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_scene_card(
    width: int,
    height: int,
    title: str,
    body: str,
    sources_line: str,
    disclaimer: str,
    accent: tuple[int, int, int],
    output_path: Path,
    language: str = "en-IN",
    scene_image_path: Path | None = None,
) -> None:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, width, 16], fill=accent)

    vertical = width < height
    title_font = load_font(50 if vertical else 54, language)
    body_font = load_font(36 if vertical else 38, language)
    meta_font = load_font(26, language)

    margin = 64 if vertical else 96
    draw.text((margin, 80 if vertical else 60), "DataReel", fill=GOOGLE_BLUE, font=meta_font)

    y = 156 if vertical else 130
    for line in textwrap.wrap(title, width=26 if vertical else 42)[:3]:
        draw.text((margin, y), line, fill=(31, 31, 31), font=title_font)
        y += 66

    if scene_image_path and scene_image_path.exists():
        try:
            with Image.open(scene_image_path) as raw_pic:
                pic = raw_pic.convert("RGB")
                max_w = width - margin * 2 if vertical else int((width - margin * 2) * 0.48)
                max_h = 520 if vertical else 420
                pic.thumbnail((max_w, max_h))
                img.paste(pic, (margin, y + 16))
                if vertical:
                    y += pic.height + 40
        except Exception:
            pass

    y += 28
    for line in textwrap.wrap(body, width=34 if vertical else 58)[:6]:
        draw.text((margin, y), line, fill=(60, 64, 67), font=body_font)
        y += 50

    if sources_line:
        draw.rounded_rectangle(
            [margin, height - 200, width - margin, height - 134],
            radius=28,
            fill=(232, 240, 254),
            outline=GOOGLE_BLUE,
            width=2,
        )
        draw.text((margin + 24, height - 180), f"Source: {sources_line[:64]}", fill=(23, 78, 166), font=meta_font)

    draw.text((margin, height - 76), disclaimer[:92], fill=(95, 99, 104), font=meta_font)
    img.save(output_path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("output_mp4", type=Path)
    parser.add_argument("--format", choices=["reel", "explainer"], default="reel")
    args = parser.parse_args()

    manifest = json.loads((args.work_dir / "manifest.json").read_text(encoding="utf-8"))
    facts = manifest.get("facts", [])
    facts_by_id = {f["id"]: f for f in facts}
    storyboard = manifest.get("storyboard", {})
    scenes = storyboard.get("scenes", [])
    language = (manifest.get("plan") or {}).get("language", "en-IN")
    known_durations = manifest.get("scene_audio_seconds") or {}
    disclaimer = manifest.get(
        "disclaimer",
        "Educational explainer using public data. Not investment advice.",
    )

    width, height = (1080, 1920) if args.format == "reel" else (1920, 1080)
    frames_dir = args.work_dir / f"fallback_{args.format}"
    frames_dir.mkdir(parents=True, exist_ok=True)

    concat_lines = []
    audio_files = []

    for idx, scene in enumerate(scenes):
        scene_id = scene["id"]
        frame_path = frames_dir / f"scene_{scene_id}.png"
        on_screen = fill_text(scene.get("on_screen_text", ""), facts)
        narration = fill_text(scene.get("narration", ""), facts)

        src_ids = []
        for fid in scene.get("fact_ids", []):
            src_ids.extend(facts_by_id.get(fid, {}).get("source_ids", []))
        sources_line = ", ".join(dict.fromkeys(src_ids))
        img_candidate = args.work_dir / f"img_{scene_id}.png"

        render_scene_card(
            width=width,
            height=height,
            title=on_screen or storyboard.get("title", "DataReel"),
            body=narration,
            sources_line=sources_line,
            disclaimer=disclaimer,
            accent=ACCENTS[idx % len(ACCENTS)],
            output_path=frame_path,
            language=language,
            scene_image_path=img_candidate if img_candidate.exists() else None,
        )

        voice_path = args.work_dir / f"voice_{scene_id}.wav"
        wav_sec = read_wav_duration(voice_path)
        if wav_sec is not None:
            duration = wav_sec + AUDIO_TAIL_SECONDS
            audio_files.append(voice_path)
        elif str(scene_id) in known_durations:
            duration = float(known_durations[str(scene_id)])
        else:
            duration = max(2.5, float(scene.get("seconds", 5.0)))

        concat_lines.append(f"file '{frame_path.as_posix()}'")
        concat_lines.append(f"duration {duration:.3f}")

    if concat_lines:
        concat_lines.append(concat_lines[-2])

    frames_txt = frames_dir / "frames.txt"
    frames_txt.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(frames_txt)]
    if audio_files:
        audio_list = frames_dir / "audio.txt"
        audio_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in audio_files) + "\n",
            encoding="utf-8",
        )
        merged_wav = frames_dir / "voice_merged.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(audio_list), "-c", "copy", str(merged_wav)],
            check=True,
        )
        cmd.extend(["-i", str(merged_wav), "-c:a", "aac"])

    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", str(args.output_mp4)])
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
