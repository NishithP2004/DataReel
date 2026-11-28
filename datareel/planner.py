"""Generic Planner agent with ADK BuiltInPlanner thinking mode."""

from datetime import datetime, timezone

from google.adk import Agent
from google.genai import types

from .models import PLANNER_MODEL, thinking_planner
from .schemas import Plan


def _planner_instruction(ctx) -> str:
    user_lang = ctx.state.get("user:lang") or "en-IN"
    current_ym = datetime.now(timezone.utc).strftime("%Y-%m")
    return (
        "Turn the user's question into a generic Plan without answering it or typing any prose answer.\n"
        f"Current month (UTC): {current_ym}\n"
        "Extract:\n"
        "- metrics: the quantitative metrics needed to answer the question\n"
        "- time_range, period_start (YYYY-MM), period_end (YYYY-MM): if the question states or implies a duration or window (for example a number of years, a decade, or explicit start/end dates), ALWAYS resolve and set both period_start and period_end as YYYY-MM (use the current month as period_end when the end is 'now', and subtract the stated duration for period_start). Leave period_start and period_end null ONLY when the question has no time window at all.\n"
        '- geography: default "India" unless another region is specified\n'
        "- candidate_sources: official Indian public portals to check first (e.g. data.gov.in, MoSPI, RBI, AMFI, SEBI) plus BigQuery, Kaggle, and Hugging Face\n"
        "- search_queries: 3 focused queries for discovering datasets\n"
        f'- language: set to "{user_lang}" unless the user explicitly requested a different language code in the question.'
    )


planner = Agent(
    name="planner",
    model=PLANNER_MODEL,
    planner=thinking_planner(types.ThinkingLevel.MEDIUM),
    instruction=_planner_instruction,
    output_schema=Plan,
    output_key="plan",
)
