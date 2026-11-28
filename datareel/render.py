"""Render node: uploads run bundle (with measured WAV durations) to GCS and triggers the Cloud Run render job."""

import asyncio
import json
import os
import re

from google.adk import Context, Event
from google.adk.workflow import RetryConfig, node
from google.cloud import run_v2

from .producer import enrich_facts_display
from .sources import get_storage_client
from .status import set_outputs, set_stage


def trigger_render_job(run_id: str, lang_tag: str | None = None) -> None:
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    location = os.environ.get("AGENT_ENGINE_LOCATION") or "us-central1"
    render_job = os.environ.get("RENDER_JOB", "datareel-render")
    env_vars = [run_v2.EnvVar(name="RUN_ID", value=run_id)]
    if lang_tag:
        env_vars.append(run_v2.EnvVar(name="LANG_TAG", value=lang_tag))

    run_v2.JobsClient().run_job(
        request=run_v2.RunJobRequest(
            name=f"projects/{project}/locations/{location}/jobs/{render_job}",
            overrides=run_v2.RunJobRequest.Overrides(
                container_overrides=[run_v2.RunJobRequest.Overrides.ContainerOverride(env=env_vars)]
            ),
        )
    ).result(timeout=1800)


async def trigger_render_job_async(run_id: str, lang_tag: str | None = None) -> None:
    """Execute Cloud Run render job without blocking the asyncio event loop."""
    await asyncio.to_thread(trigger_render_job, run_id, lang_tag)


def collect_rendered_outputs(bucket, run_id: str, lang_tag: str | None = None) -> dict[str, str]:
    """Verify rendered output blobs exist in GCS and build client media URLs."""
    prefix = f"runs/{run_id}/langs/{lang_tag}/out" if lang_tag else f"runs/{run_id}/out"
    suffix = f"?lang={lang_tag}" if lang_tag else ""

    outputs: dict[str, str] = {}
    if bucket.blob(f"{prefix}/reel_9x16.mp4").exists():
        outputs["reel"] = f"/api/media/{run_id}/reel_9x16.mp4{suffix}"
    if bucket.blob(f"{prefix}/explainer_16x9.mp4").exists():
        outputs["explainer"] = f"/api/media/{run_id}/explainer_16x9.mp4{suffix}"
    if bucket.blob(f"{prefix}/slides.pdf").exists():
        outputs["slides_pdf"] = f"/api/media/{run_id}/slides.pdf{suffix}"
    if bucket.blob(f"{prefix}/slides.pptx").exists():
        outputs["slides_pptx"] = f"/api/media/{run_id}/slides.pptx{suffix}"
    return outputs


@node(retry_config=RetryConfig(max_attempts=1), timeout=1800.0)
async def render(
    ctx: Context,
    storyboard: dict,
    facts: list,
    plan: dict | None = None,
    sources: dict | None = None,
    scene_audio_seconds: dict | None = None,
    personalisation: dict | None = None,
):
    run_id = re.sub(r"[^a-zA-Z0-9_-]", "_", ctx.session.id)
    set_stage(run_id, "render", "running")

    bucket = get_storage_client().bucket(os.environ["OUTPUT_BUCKET"])
    artifact_names = list(await ctx.list_artifacts())
    charts_data = None
    available_images: list[int] = []
    available_broll: list[int] = []

    for name in artifact_names:
        safe_name = os.path.basename(name)
        part = await ctx.load_artifact(name)
        if part is None or part.inline_data is None:
            continue
        mime = part.inline_data.mime_type or "application/octet-stream"
        await asyncio.to_thread(
            bucket.blob(f"runs/{run_id}/{safe_name}").upload_from_string,
            part.inline_data.data,
            content_type=mime,
        )
        if safe_name == "charts.json":
            charts_data = json.loads(part.inline_data.data.decode("utf-8"))
        m_img = re.match(r"^img_(\d+)\.png$", safe_name)
        if m_img:
            available_images.append(int(m_img.group(1)))
        m_broll = re.match(r"^broll_(\d+)\.mp4$", safe_name)
        if m_broll:
            available_broll.append(int(m_broll.group(1)))

    enriched_facts = enrich_facts_display(facts)
    manifest = {
        "run_id": run_id,
        "plan": plan or {},
        "storyboard": storyboard,
        "facts": enriched_facts,
        "charts": (charts_data or {}).get("charts", []),
        "sources": (sources or {}).get("sources", []),
        "scene_audio_seconds": scene_audio_seconds or {},
        "personalisation": personalisation or {},
        "available_images": sorted(available_images),
        "available_broll": sorted(available_broll),
        "has_music": any(os.path.basename(n) == "music.mp3" for n in artifact_names),
        "disclaimer": (
            "Educational explainer using public data. Not investment advice. "
            "Past returns do not guarantee future returns."
        ),
    }
    await asyncio.to_thread(
        bucket.blob(f"runs/{run_id}/manifest.json").upload_from_string,
        json.dumps(manifest, ensure_ascii=False, indent=2),
        content_type="application/json",
    )

    try:
        await trigger_render_job_async(run_id)
        outputs = await asyncio.to_thread(collect_rendered_outputs, bucket, run_id)
        if "reel" not in outputs or "explainer" not in outputs:
            raise RuntimeError("Render job completed without producing both reel_9x16.mp4 and explainer_16x9.mp4.")
    except BaseException as exc:
        set_stage(run_id, "render", "failed", {"error": str(exc)})
        raise

    set_outputs(run_id, outputs)
    set_stage(run_id, "render", "done")
    yield Event(output=f"Rendered outputs ready for run {run_id}.")
