"""DataReel ADK 2.x Workflow graph definition."""

from google.adk import Workflow

from .analyst import analyst
from .discover import discover
from .ingest import ingest
from .planner import planner
from .producer import producer
from .render import render
from .storyboard import check, storyboard
from .validate import validate

root_agent = Workflow(
    name="datareel",
    edges=[
        ("START", planner, discover, ingest, analyst, validate),
        (validate, {"OK": storyboard, "FIX": analyst}),
        (storyboard, check),
        (check, {"OK": producer, "FIX": storyboard}),
        (producer, render),
    ],
)
