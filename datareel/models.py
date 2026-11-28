"""Gemini model IDs and ADK BuiltInPlanner thinking configuration."""

import os

from google.adk.planners import BuiltInPlanner
from google.genai import types

PLANNER_MODEL = os.environ.get("DATAREEL_PLANNER_MODEL", "gemini-4-hydrogen")
DISCOVER_MODEL = os.environ.get("DATAREEL_DISCOVER_MODEL", "gemini-4-hydrogen")
WEB_SEARCH_MODEL = os.environ.get("DATAREEL_WEB_SEARCH_MODEL", "gemini-4-hydrogen")
ANALYST_MODEL = os.environ.get("DATAREEL_ANALYST_MODEL", "gemini-4-neon")
STORYBOARD_MODEL = os.environ.get("DATAREEL_STORYBOARD_MODEL", "gemini-4-carbon")
TTS_MODEL = os.environ.get("DATAREEL_TTS_MODEL", "gemini-3.8-flash-tts")
IMAGE_MODEL = os.environ.get("DATAREEL_IMAGE_MODEL", "gemini-nano-banana-2.1")
MUSIC_MODEL = os.environ.get("DATAREEL_MUSIC_MODEL", "lyria-3-clip-preview")
BROLL_MODEL = os.environ.get("DATAREEL_BROLL_MODEL", "gemini-omni-1.2-flash")


def thinking_planner(level: types.ThinkingLevel = types.ThinkingLevel.MEDIUM) -> BuiltInPlanner:
    """ADK BuiltInPlanner with Gemini thinking mode enabled."""
    return BuiltInPlanner(
        thinking_config=types.ThinkingConfig(
            include_thoughts=True,
            thinking_level=level,
        )
    )
