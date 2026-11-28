"""Storyboard agent (Gemini 4 Carbon with BuiltInPlanner thinking mode) and zero-digit check."""

import re

from google.adk import Agent, Context, Event
from google.genai import types

from .models import STORYBOARD_MODEL, thinking_planner
from .schemas import Storyboard
from .status import set_stage

_PLACEHOLDER_RE = re.compile(r"\{(f\d+)\}")
_DIGIT_RE = re.compile(r"\d")


def _storyboard_instruction(ctx) -> str:
    facts_public = ctx.state.get("facts_public", [])
    charts_public = ctx.state.get("charts_public", [])
    plan = ctx.state.get("plan", {})
    plan_lang = plan.get("language") if isinstance(plan, dict) else None
    language = ctx.state.get("user:lang") or plan_lang or "en-IN"
    audience = ctx.state.get("user:audience") or "general public"
    tone = ctx.state.get("user:tone") or "warm, clear explainer"
    question = plan.get("question", "") if isinstance(plan, dict) else ""
    period_start = plan.get("period_start") if isinstance(plan, dict) else None
    period_end = plan.get("period_end") if isinstance(plan, dict) else None
    time_range = plan.get("time_range") if isinstance(plan, dict) else None
    return (
        "Write a crisp data explainer storyboard with about five to seven short scenes.\n"
        f"Question: {question}\n"
        f"Resolved plan window: time_range={time_range}, period_start={period_start}, period_end={period_end}\n"
        f"Target language code: {language}\n"
        f"Target audience: {audience}\n"
        f"Desired tone: {tone}\n"
        f"Facts (IDs, labels, units ONLY — never invent values): {facts_public}\n"
        f"Available charts (IDs and types): {charts_public}\n\n"
        "Rules:\n"
        f"- Write every word in title, hook, cta, narration, and on_screen_text — including all unit words (such as months or years next to {{fN}}) — strictly in target language/script '{language}', adapting vocabulary, examples, hook, and CTA for '{audience}' in a '{tone}' tone. Keep only proper nouns and ticker symbols in their original form.\n"
        "- NEVER write any digit (0-9 or local script numerals) anywhere in title, hook, cta, narration, or on_screen_text.\n"
        "- Spell out numbers inside proper nouns or index names as words in the target language/script (for example, spell out fifty rather than writing 50).\n"
        "- Refer to computed figures and durations ONLY with placeholders like {f1}, {f2}. Mention data coverage or time span ONLY via {fN} placeholders (note that non-currency, non-percentage placeholders expand to bare numbers, so place the translated unit word in the target language next to {fN}) and NEVER invent a duration.\n"
        "- Prefer a chart (`chart_id` plus a `visual` matching that chart's type from Available charts) on every data scene; use `title`, `image`, or `broll` (with `image_prompt`) only for the opening hook and closing takeaway.\n"
        "- Hook the viewer immediately, one clear idea per scene, short punchy headlines.\n"
        "- Keep each scene's narration concise and brisk (one or two short sentences, roughly fifteen to twenty-two words per scene) and on_screen_text under eight words.\n"
        "- Estimate `seconds` loosely as a fallback; the renderer will match real voiceover length.\n"
        "- End with an educational takeaway (not investment advice) and a sources callout."
    )


storyboard = Agent(
    name="storyboard",
    model=STORYBOARD_MODEL,
    planner=thinking_planner(types.ThinkingLevel.HIGH),
    instruction=_storyboard_instruction,
    output_schema=Storyboard,
    output_key="storyboard",
)


def validate_storyboard_placeholders(storyboard_data: dict, facts: list[dict]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    scenes = storyboard_data.get("scenes") or []
    if not (4 <= len(scenes) <= 8):
        errors.append(f"Expected 4 to 8 scenes, got {len(scenes)}")

    valid_ids = {f["id"] for f in facts}
    parts = [
        storyboard_data.get("title", ""),
        storyboard_data.get("hook", ""),
        storyboard_data.get("cta", ""),
    ]
    for scene in scenes:
        parts.append(scene.get("narration", ""))
        parts.append(scene.get("on_screen_text", ""))

    combined = " ".join(parts)
    used_ids = set(_PLACEHOLDER_RE.findall(combined))
    unknown = used_ids - valid_ids
    if unknown:
        errors.append(f"Unknown placeholders: {sorted(unknown)}")
    if _DIGIT_RE.search(_PLACEHOLDER_RE.sub("", combined)):
        errors.append("Digits found in title, hook, cta, narration, or on_screen_text")
    if not used_ids:
        errors.append("Must reference at least one fact placeholder")

    return len(errors) == 0, errors


def check(storyboard: dict, facts: list, storyboard_tries: int = 0, ctx: Context | None = None):
    ok, errors = validate_storyboard_placeholders(storyboard, facts)
    if ok:
        return Event(state={"storyboard_tries": 0}, route="OK")
    if storyboard_tries >= 2:
        if ctx is not None and getattr(ctx, "session", None) is not None:
            run_id = re.sub(r"[^a-zA-Z0-9_-]", "_", ctx.session.id)
            set_stage(run_id, "storyboard", "failed", {"errors": errors})
        raise ValueError("Storyboard check failed after retries: " + "; ".join(errors))
    return Event(
        output="Fix: " + "; ".join(errors),
        route="FIX",
        state={"storyboard_tries": storyboard_tries + 1},
    )
