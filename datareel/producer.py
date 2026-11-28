"""Producer node: compact Indian formatting, concurrent WAV TTS, scene images, music, and optional B-roll."""

import asyncio
import base64
import io
import logging
import os
import re
import wave

from babel.numbers import format_decimal
from google import genai
from google.adk import Context, Event
from google.adk.workflow import RetryConfig, node
from google.genai import types as gtypes

from .models import BROLL_MODEL, IMAGE_MODEL, MUSIC_MODEL, TTS_MODEL
from .status import set_run_data, set_stage

logger = logging.getLogger(__name__)

DEFAULT_VOICE = "Kore"
DEFAULT_PCM_RATE = 24000
AUDIO_TAIL_SECONDS = 0.30
MAX_MEDIA_CONCURRENCY = 4
_RATE_RE = re.compile(r"rate=(\d+)")


def _compact_num(val: float, decimals: int = 2) -> str:
    text = f"{val:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_fact_value(value: float, unit: str) -> str:
    """Format a raw numeric fact into compact Indian / standard display units."""
    n = float(value)
    sign = "-" if n < 0 else ""
    a = abs(n)

    if unit == "INR":
        if a >= 1e7:
            return f"{sign}₹{_compact_num(a / 1e7, 2)} Cr"
        if a >= 1e5:
            return f"{sign}₹{_compact_num(a / 1e5, 2)} lakh"
        rounded = round(a) if a >= 100 else round(a, 1)
        return f"{sign}₹{format_decimal(rounded, locale='en_IN')}"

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
    rounded = round(a) if a >= 100 and a == int(a) else round(a, 1)
    return f"{sign}{format_decimal(rounded, locale='en_IN')}"


def enrich_facts_display(facts: list[dict]) -> list[dict]:
    """Attach canonical pre-formatted `display_value` to every fact dict."""
    enriched: list[dict] = []
    for fact in facts:
        copy = dict(fact)
        if "value" in copy:
            copy["display_value"] = format_fact_value(copy["value"], copy.get("unit", ""))
        enriched.append(copy)
    return enriched


def fill(text: str, facts: list[dict]) -> str:
    """Substitute {fN} placeholders with compact formatted fact values."""
    result = text
    for fact in facts:
        formatted = fact.get("display_value") or format_fact_value(fact["value"], fact.get("unit", ""))
        result = result.replace("{" + fact["id"] + "}", formatted)
    return result


def pcm_to_wav(
    audio_bytes: bytes,
    mime_type: str | None = None,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> bytes:
    """Wrap raw 16-bit PCM (audio/l16) in a valid WAV header; pass through WAV and MP3."""
    mime = (mime_type or "").lower()
    if audio_bytes.startswith(b"RIFF") or "audio/wav" in mime or "audio/mpeg" in mime:
        return audio_bytes

    rate = sample_rate
    if not rate:
        match = _RATE_RE.search(mime)
        rate = int(match.group(1)) if match else DEFAULT_PCM_RATE
    nchannels = channels or 1

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(audio_bytes)
    wav_bytes = buf.getvalue()

    # Verify the generated WAV header is readable.
    with wave.open(io.BytesIO(wav_bytes), "rb") as check_wf:
        assert check_wf.getframerate() > 0 and check_wf.getnframes() > 0
    return wav_bytes


def wav_duration_seconds(wav_bytes: bytes) -> float:
    """Read exact audio duration in seconds from a WAV header."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def synthesize_voice_wav(
    client: genai.Client,
    text: str,
    voice: str = DEFAULT_VOICE,
    style: str = "warm, clear explainer",
) -> tuple[bytes, float]:
    """Call Gemini TTS and return (real WAV bytes, duration_seconds_with_tail)."""
    voice_resp = client.interactions.create(
        model=TTS_MODEL,
        input=[
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": text,
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }
                ],
            }
        ],
        response_format={"type": "audio"},
        generation_config={"speech_config": [{"voice": voice or DEFAULT_VOICE}]},
    )
    out_audio = voice_resp.output_audio
    raw = base64.b64decode(out_audio.data)
    wav_bytes = pcm_to_wav(
        raw,
        mime_type=getattr(out_audio, "mime_type", None),
        sample_rate=getattr(out_audio, "sample_rate", None),
        channels=getattr(out_audio, "channels", None),
    )
    duration = round(wav_duration_seconds(wav_bytes) + AUDIO_TAIL_SECONDS, 3)
    return wav_bytes, duration


def _generate_image_bytes(client: genai.Client, prompt: str) -> bytes:
    img = client.interactions.create(
        model=IMAGE_MODEL,
        input=(
            f"{prompt} Clean Material 3 editorial illustration, white background, "
            "Google blue/red/yellow/green accents, no text or numbers."
        ),
        # 4:3 fits both the 9:16 Reel visual card (~840x620) and 16:9 Explainer split pane (~930x560) cleanly.
        response_format={"type": "image", "aspect_ratio": "4:3"},
    )
    return base64.b64decode(img.output_image.data)


def _generate_music_bytes(client: genai.Client, title: str) -> bytes:
    music = client.interactions.create(
        model=MUSIC_MODEL,
        input=f"Light, optimistic instrumental background track for a short data explainer titled '{title}', no vocals.",
    )
    return base64.b64decode(music.output_audio.data)


def _generate_broll_bytes(client: genai.Client, prompt: str) -> bytes:
    broll = client.interactions.create(
        model=BROLL_MODEL,
        input=f"Clean cinematic editorial B-roll illustrating '{prompt}', warm natural light, no text.",
        response_format={"aspect_ratio": "16:9", "duration": "5s"},
    )
    return base64.b64decode(broll.output_video.data)


@node(retry_config=RetryConfig(max_attempts=1), timeout=1200.0)
async def producer(ctx: Context, storyboard: dict, facts: list, plan: dict | None = None):
    run_id = re.sub(r"[^a-zA-Z0-9_-]", "_", ctx.session.id)
    set_stage(run_id, "storyboard", "done")
    set_stage(run_id, "produce", "running")

    enriched_facts = enrich_facts_display(facts)
    plan_lang = plan.get("language") if isinstance(plan, dict) else None
    language = ctx.state.get("user:lang") or plan_lang or "en-IN"
    audience = ctx.state.get("user:audience") or "general public"
    tone = ctx.state.get("user:tone") or "warm, clear explainer"
    voice = ctx.state.get("user:voice") or DEFAULT_VOICE
    personalisation = {"language": language, "audience": audience, "tone": tone, "voice": voice}
    set_run_data(run_id, {"personalisation": personalisation})
    tts_style = f"{tone} for {audience}"
    client = genai.Client()
    title = fill(storyboard.get("title", "Data explainer"), enriched_facts)
    scenes = storyboard.get("scenes", [])
    sem = asyncio.Semaphore(MAX_MEDIA_CONCURRENCY)

    async def _tts_for_scene(scene: dict) -> tuple[int, bytes, float]:
        scene_id = int(scene["id"])
        narration = fill(scene["narration"], enriched_facts)
        async with sem:
            wav_bytes, duration = await asyncio.to_thread(
                synthesize_voice_wav, client, narration, voice, tts_style
            )
        return scene_id, wav_bytes, duration

    async def _img_for_scene(scene: dict) -> tuple[int, bytes] | None:
        prompt = scene.get("image_prompt")
        if not prompt:
            return None
        scene_id = int(scene["id"])
        try:
            async with sem:
                png_bytes = await asyncio.to_thread(_generate_image_bytes, client, prompt)
            return scene_id, png_bytes
        except Exception as exc:
            logger.warning("Image generation skipped for scene %s: %s", scene_id, exc)
            return None

    async def _music_task() -> bytes | None:
        if os.environ.get("ENABLE_LYRIA", "true").lower() != "true":
            return None
        try:
            async with sem:
                return await asyncio.to_thread(_generate_music_bytes, client, title)
        except Exception as exc:
            logger.warning("Lyria music skipped: %s", exc)
            return None

    async def _broll_task() -> tuple[int, bytes] | None:
        if os.environ.get("ENABLE_BROLL", "false").lower() != "true" or not scenes:
            return None
        broll_scene = next((s for s in scenes if s.get("visual") == "broll"), scenes[0])
        broll_id = int(broll_scene["id"])
        prompt = broll_scene.get("image_prompt") or title
        try:
            async with sem:
                mp4_bytes = await asyncio.to_thread(_generate_broll_bytes, client, prompt)
            return broll_id, mp4_bytes
        except Exception as exc:
            logger.warning("Omni B-roll skipped: %s", exc)
            return None

    try:
        tts_results, img_results, music_bytes, broll_result = await asyncio.gather(
            asyncio.gather(*(_tts_for_scene(s) for s in scenes)),
            asyncio.gather(*(_img_for_scene(s) for s in scenes)),
            _music_task(),
            _broll_task(),
        )
    except BaseException as exc:
        set_stage(run_id, "produce", "failed", {"error": str(exc)})
        raise

    scene_audio_seconds: dict[str, float] = {}
    for scene_id, wav_bytes, duration in tts_results:
        scene_audio_seconds[str(scene_id)] = duration
        await ctx.save_artifact(
            f"voice_{scene_id}.wav",
            gtypes.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
        )

    for item in img_results:
        if item is not None:
            scene_id, png_bytes = item
            await ctx.save_artifact(
                f"img_{scene_id}.png",
                gtypes.Part.from_bytes(data=png_bytes, mime_type="image/png"),
            )

    if music_bytes is not None:
        await ctx.save_artifact(
            "music.mp3",
            gtypes.Part.from_bytes(data=music_bytes, mime_type="audio/mpeg"),
        )

    if broll_result is not None:
        broll_id, mp4_bytes = broll_result
        await ctx.save_artifact(
            f"broll_{broll_id}.mp4",
            gtypes.Part.from_bytes(data=mp4_bytes, mime_type="video/mp4"),
        )

    set_stage(run_id, "produce", "done")
    yield Event(
        output="Media ready.",
        state={
            "facts": enriched_facts,
            "scene_audio_seconds": scene_audio_seconds,
            "personalisation": personalisation,
        },
    )
