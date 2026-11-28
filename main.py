"""FastAPI application: ADK 2.x API server + Range-aware media streaming + non-destructive re-narrate + Material 3 UI."""

import asyncio
from collections import defaultdict, deque
import json
import os
import re
import time

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.adk.cli.fast_api import get_fast_api_app
from google.api_core.exceptions import NotFound
from pydantic import BaseModel, Field

from datareel.languages import TTS_LANGUAGES, TTS_VOICES
from datareel.models import STORYBOARD_MODEL
from datareel.producer import DEFAULT_VOICE, MAX_MEDIA_CONCURRENCY, enrich_facts_display, fill, synthesize_voice_wav
from datareel.render import collect_rendered_outputs, trigger_render_job_async
from datareel.schemas import Storyboard
from datareel.sources import get_storage_client
from datareel.status import get_run, set_run_data, set_stage
from datareel.storyboard import validate_storyboard_placeholders

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_RUN_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
_LANG_RE = re.compile(r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8}){0,2}$")
_RANGE_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MB per open-ended range chunk
_MEDIA_FILES = {
    "reel_9x16.mp4": ("out/reel_9x16.mp4", "video/mp4"),
    "explainer_16x9.mp4": ("out/explainer_16x9.mp4", "video/mp4"),
    "slides.pdf": ("out/slides.pdf", "application/pdf"),
    "slides.pptx": (
        "out/slides.pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ),
    "manifest.json": ("manifest.json", "application/json"),
    "facts.json": ("facts.json", "application/json"),
    "charts.json": ("charts.json", "application/json"),
}

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

# Restrict CORS origins to configured origins (defaulting to local dev origins rather than wildcard '*').
_raw_origins = os.environ.get("ALLOWED_ORIGINS", "http://127.0.0.1:8080,http://localhost:8080")
_allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip() and o.strip() != "*"]

agent_engine = os.environ.get("AGENT_ENGINE", "").strip()
artifact_bucket = os.environ.get("ARTIFACT_BUCKET", "").strip()

# TODO(security): Enforce Cloud IAP / OAuth 2.0 authentication in front of public Cloud Run deployments
# when multi-tenant user isolation is required.
app = get_fast_api_app(
    agents_dir=os.path.dirname(os.path.abspath(__file__)),
    session_service_uri=f"agentengine://{agent_engine}" if agent_engine else "memory://",
    artifact_service_uri=f"gs://{artifact_bucket}" if artifact_bucket else None,
    allow_origins=_allowed_origins,
    web=False,
)

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def _is_expensive_post(request: Request) -> bool:
    if request.method != "POST":
        return False
    path = request.url.path
    return path in ("/run_sse", "/run") or path.endswith("/renarrate")


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    rpm_limit = int(os.environ.get("RATE_LIMIT_RPM", "10"))
    if rpm_limit > 0 and _is_expensive_post(request):
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        window = _rate_buckets[client_ip]
        while window and now - window[0] > 60.0:
            window.popleft()
        if len(window) >= rpm_limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please wait a minute before starting another run."},
                headers={"Retry-After": "60", "X-Content-Type-Options": "nosniff"},
            )
        window.append(now)

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Content-Security-Policy", _CSP_POLICY)
    return response


class SseKeepalive:
    """Send ': keepalive' SSE comments on /run_sse so idle proxies don't close long runs."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/run_sse":
            return await self.app(scope, receive, send)
        lock = asyncio.Lock()
        state = {"open": False}

        async def locked_send(message):
            async with lock:
                if message["type"] == "http.response.start":
                    state["open"] = True
                if message["type"] == "http.response.body" and not message.get("more_body"):
                    state["open"] = False
                await send(message)

        async def ping():
            while True:
                await asyncio.sleep(15)
                async with lock:
                    if state["open"]:
                        await send({"type": "http.response.body", "body": b": keepalive\n\n", "more_body": True})

        task = asyncio.create_task(ping())
        try:
            await self.app(scope, receive, locked_send)
        finally:
            task.cancel()


app.add_middleware(SseKeepalive)


def _safe_run_id(run_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", (run_id or "").strip())
    if not _RUN_ID_RE.match(cleaned):
        raise HTTPException(status_code=400, detail="Invalid run_id.")
    return cleaned


def _safe_lang_tag(lang: str) -> str:
    cleaned = (lang or "").strip()
    if not _LANG_RE.match(cleaned):
        raise HTTPException(status_code=400, detail="Invalid language code.")
    return cleaned


class RenarrateRequest(BaseModel):
    language: str = Field(..., min_length=2, max_length=24)
    voice: str | None = None
    audience: str | None = None
    tone: str | None = None
    force: bool = False


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/languages")
def get_languages():
    return {"languages": TTS_LANGUAGES, "voices": TTS_VOICES}


@app.get("/api/runs/{run_id}")
def get_run_status(run_id: str):
    doc = get_run(_safe_run_id(run_id))
    return doc or {"stages": {}}


@app.get("/api/media/{run_id}/{filename}")
def get_run_media(run_id: str, filename: str, request: Request, download: int = 0, lang: str | None = None):
    if filename not in _MEDIA_FILES:
        raise HTTPException(status_code=404, detail="Not found.")

    safe_id = _safe_run_id(run_id)
    rel_path, media_type = _MEDIA_FILES[filename]
    bucket = get_storage_client().bucket(os.environ["OUTPUT_BUCKET"])

    blob = None
    if lang:
        safe_lang = _safe_lang_tag(lang)
        candidate = bucket.blob(f"runs/{safe_id}/langs/{safe_lang}/{rel_path}")
        try:
            candidate.reload()
            blob = candidate
        except NotFound:
            blob = None

    if blob is None:
        blob = bucket.blob(f"runs/{safe_id}/{rel_path}")
        try:
            blob.reload()
        except NotFound as exc:
            raise HTTPException(status_code=404, detail="Not ready yet.") from exc

    size = blob.size or 0
    disposition = f'attachment; filename="{filename}"' if download else f'inline; filename="{filename}"'
    range_header = request.headers.get("range")

    if range_header and size > 0:
        match = _RANGE_RE.match(range_header.strip())
        if not match:
            raise HTTPException(status_code=416, detail="Invalid Range header.")
        start_s, end_s = match.groups()
        if start_s == "" and end_s != "":
            suffix = int(end_s)
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else min(start + _RANGE_CHUNK_BYTES - 1, size - 1)
        end = min(end, size - 1)
        if start > end or start >= size:
            raise HTTPException(status_code=416, detail="Requested range not satisfiable.")

        chunk = blob.download_as_bytes(start=start, end=end)
        return Response(
            content=chunk,
            status_code=206,
            media_type=media_type,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes {start}-{end}/{size}",
                "Content-Length": str(len(chunk)),
                "Content-Disposition": disposition,
                "X-Content-Type-Options": "nosniff",
            },
        )

    def _stream():
        with blob.open("rb") as fh:
            while data := fh.read(512 * 1024):
                yield data

    return StreamingResponse(
        _stream(),
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(size),
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
        },
    )


def _adapt_storyboard_with_retries(
    client: genai.Client,
    existing_sb: dict,
    facts: list[dict],
    target_language: str,
    audience: str = "general public",
    tone: str = "warm, clear explainer",
    max_attempts: int = 3,
) -> dict:
    feedback = ""
    last_errors: list[str] = []
    for _ in range(max_attempts):
        prompt = (
            f"Adapt this storyboard into target language/script code '{target_language}' for audience '{audience}' in a '{tone}' tone.\n"
            "Write every word in title, hook, cta, narration, and on_screen_text — including unit words next to {fN} — strictly in the target language/script, keeping only proper nouns and ticker symbols in their original form.\n"
            "Keep the exact same scene ids, visual types, chart_ids, image_prompts, fact_ids, and seconds.\n"
            "Keep each scene's narration concise and brisk (one or two short sentences per scene) and on_screen_text short and punchy.\n"
            "Preserve every {fN} placeholder verbatim and NEVER write any digit (0-9 or local script numerals) anywhere in title, hook, cta, narration, or on_screen_text.\n"
            "Spell out numbers inside proper nouns or index names as words in the target language/script.\n"
            f"{feedback}"
            f"Storyboard JSON: {json.dumps(existing_sb, ensure_ascii=False)}"
        )
        resp = client.models.generate_content(
            model=STORYBOARD_MODEL,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": Storyboard,
            },
        )
        candidate = json.loads(resp.text)
        ok, errors = validate_storyboard_placeholders(candidate, facts)
        if ok:
            return candidate
        last_errors = errors
        feedback = f"Previous attempt failed validation ({'; '.join(errors)}). Fix every violation.\n"

    raise HTTPException(status_code=422, detail="Re-narration check failed: " + "; ".join(last_errors))


@app.post("/api/runs/{run_id}/renarrate")
async def renarrate_run(run_id: str, req: RenarrateRequest):
    """Non-destructively adapt storyboard & voiceovers into another Indian language without overwriting base outputs."""
    safe_id = _safe_run_id(run_id)
    target_lang = _safe_lang_tag(req.language)
    bucket = get_storage_client().bucket(os.environ["OUTPUT_BUCKET"])
    manifest_blob = bucket.blob(f"runs/{safe_id}/manifest.json")

    try:
        raw_manifest = await asyncio.to_thread(manifest_blob.download_as_bytes)
        manifest = json.loads(raw_manifest.decode("utf-8"))
    except NotFound as exc:
        raise HTTPException(status_code=404, detail="Existing storyboard manifest not found.") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Stored manifest is malformed.") from exc
    base_lang = (manifest.get("plan") or {}).get("language", "en-IN")

    saved_pers = manifest.get("personalisation") or {}
    voice = req.voice or saved_pers.get("voice") or DEFAULT_VOICE
    audience = req.audience or saved_pers.get("audience") or "general public"
    tone = req.tone or saved_pers.get("tone") or "warm, clear explainer"
    tts_style = f"{tone} for {audience}"

    # Fast path: reuse already-rendered outputs when voice/persona was not overridden.
    if not req.force and not req.voice and not req.audience and not req.tone:
        if target_lang == base_lang:
            existing_base = await asyncio.to_thread(collect_rendered_outputs, bucket, safe_id, None)
            if "reel" in existing_base and "explainer" in existing_base:
                return {"status": "ok", "run_id": safe_id, "language": target_lang, "cached": True, "outputs": existing_base}
        existing_lang = await asyncio.to_thread(collect_rendered_outputs, bucket, safe_id, target_lang)
        if "reel" in existing_lang and "explainer" in existing_lang:
            return {"status": "ok", "run_id": safe_id, "language": target_lang, "cached": True, "outputs": existing_lang}

    facts = enrich_facts_display(manifest.get("facts", []))
    existing_sb = manifest["storyboard"]

    set_stage(safe_id, "produce", "running")
    client = genai.Client()

    try:
        new_sb = await asyncio.to_thread(
            _adapt_storyboard_with_retries, client, existing_sb, facts, target_lang, audience, tone
        )

        sem = asyncio.Semaphore(MAX_MEDIA_CONCURRENCY)

        async def _synth_and_upload(scene: dict) -> tuple[str, float]:
            sid = scene["id"]
            narration = fill(scene["narration"], facts)
            async with sem:
                wav_bytes, duration = await asyncio.to_thread(
                    synthesize_voice_wav, client, narration, voice, tts_style
                )
            await asyncio.to_thread(
                bucket.blob(f"runs/{safe_id}/langs/{target_lang}/voice_{sid}.wav").upload_from_string,
                wav_bytes,
                content_type="audio/wav",
            )
            return str(sid), duration

        pairs = await asyncio.gather(*(_synth_and_upload(s) for s in new_sb["scenes"]))
        scene_audio_seconds = dict(pairs)

        lang_manifest = {
            **manifest,
            "facts": facts,
            "storyboard": new_sb,
            "scene_audio_seconds": scene_audio_seconds,
            "personalisation": {"audience": audience, "tone": tone, "voice": voice},
            "plan": {**(manifest.get("plan") or {}), "language": target_lang},
        }
        await asyncio.to_thread(
            bucket.blob(f"runs/{safe_id}/langs/{target_lang}/manifest.json").upload_from_string,
            json.dumps(lang_manifest, ensure_ascii=False, indent=2),
            content_type="application/json",
        )
        set_stage(safe_id, "produce", "done")
    except Exception as exc:
        set_stage(safe_id, "produce", "failed", {"error": str(exc)})
        raise

    set_stage(safe_id, "render", "running")
    try:
        await trigger_render_job_async(safe_id, lang_tag=target_lang)
        outputs = await asyncio.to_thread(collect_rendered_outputs, bucket, safe_id, target_lang)
        if "reel" not in outputs or "explainer" not in outputs:
            raise RuntimeError("Re-narration render job finished without video outputs.")
    except Exception as exc:
        set_stage(safe_id, "render", "failed", {"error": str(exc)})
        raise

    set_run_data(safe_id, {"language_outputs": {target_lang: outputs}})
    set_stage(safe_id, "render", "done")
    return {"status": "ok", "run_id": safe_id, "language": target_lang, "cached": False, "outputs": outputs}


app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "web"), html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8080")))
