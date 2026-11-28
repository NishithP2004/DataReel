"""Generic Analyst agent: BuiltInPlanner (thinking mode), BigQueryToolset, and Agent Runtime sandbox tool."""

import asyncio
import json
import mimetypes
import os
import re

import agentplatform
from google.adk import Agent
from google.adk.tools import ToolContext
from google.genai import types

from .bigquery_store import build_bigquery_toolset
from .models import ANALYST_MODEL, thinking_planner


def _sandbox_location(sandbox_name: str) -> str:
    match = re.search(r"/locations/([^/]+)/", sandbox_name)
    return match.group(1) if match else os.environ.get("AGENT_ENGINE_LOCATION", "us-central1")


def _execute_sandbox_code_sync(sandbox_name: str, code: str):
    client = agentplatform.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=_sandbox_location(sandbox_name),
    )
    return client.sandboxes.execute_code(name=sandbox_name, input_data={"code": code})


async def run_sandbox_python(code: str, tool_context: ToolContext) -> dict:
    """Execute Python inside the isolated Agent Runtime sandbox and save any created files as artifacts."""
    sandbox_name = tool_context.state.get("sandbox_name")
    if not sandbox_name:
        return {"error": "No sandbox_name found in session state."}

    resp = await asyncio.to_thread(_execute_sandbox_code_sync, sandbox_name, code)

    stdout, stderr, saved_files = "", "", []
    for out in resp.outputs or []:
        attrs = (out.metadata.attributes or {}) if out.metadata else {}
        if out.mime_type == "application/json" and "file_name" not in attrs:
            data = json.loads(out.data.decode("utf-8"))
            stdout = data.get("msg_out", "")
            stderr = data.get("msg_err", "")
        else:
            raw_name = attrs.get("file_name", b"")
            name = raw_name.decode("utf-8") if isinstance(raw_name, bytes) else str(raw_name)
            safe_name = os.path.basename(name)
            if not safe_name:
                continue
            mime = out.mime_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
            await tool_context.save_artifact(safe_name, types.Part.from_bytes(data=out.data, mime_type=mime))
            saved_files.append(safe_name)

    return {"stdout": stdout, "stderr": stderr, "saved_artifacts": saved_files}


def _build_tools() -> list:
    tools: list = [run_sandbox_python]
    bq = build_bigquery_toolset()
    if bq:
        tools.append(bq)
    return tools


def _analyst_instruction(ctx) -> str:
    plan = ctx.state.get("plan", {})
    sources = ctx.state.get("sources", {})
    ingested_datasets = ctx.state.get("ingested_datasets", [])
    return f"""You are a data analyst.
Plan: {json.dumps(plan, ensure_ascii=False)}
Sources: {json.dumps(sources, ensure_ascii=False)}
Ingested datasets: {json.dumps(ingested_datasets, ensure_ascii=False)}

Tools:
- Use BigQuery tools (`execute_sql`, `get_table_info`) for large staged BigQuery tables (`bigquery_table` in `ingested_datasets`) and `bigquery-public-data.*` tables.
- Use `run_sandbox_python` to run Python in the isolated Agent Runtime sandbox (where local `.parquet` and `.csv` files live, sharing exact column names with staged BigQuery tables). Any files you write to disk (`facts.json`, `charts.json`) are saved as artifacts.

Write two files in the sandbox using `run_sandbox_python`:
1. `facts.json` (store raw finite numbers; do not pre-round into "lakh" or "M"):
   {{"facts": [{{"id": "f1", "label": "...", "value": <number>, "unit": "INR"|"USD"|"%"|"months"|"years"|"count"|"index", "source_ids": ["<exact source_id>"], "method": "<one-line formula>", "verify_sql": "<SELECT/WITH DuckDB SQL returning a single numeric value against table names matching the parquet stems — REQUIRED for headline facts computed from local parquet datasets>"}}]}}
   Include facts for the actual coverage span (such as total months or years observed, or first and last observation years) computed directly from the ingested dataset rows rather than from any fallback assumption.

2. `charts.json` — pick as many charts as the data honestly supports, typically one per data scene (about 3–5 charts), using a DIFFERENT chart type for each when the data fits, chosen from:
   - `line`, `multi-line`, `area`: one or more series over time
   - `stacked-area`, `stacked-bar`: composition over time or categories
   - `bar`, `grouped-bar`: category comparison
   - `horizontal-bar`: long category labels
   - `donut`: share of a whole (few slices)
   - `scatter`: relationship between two numeric measures (use `points: [{{x, y, label}}]`)
   - `histogram`: distribution of one measure (use `x` bin labels + `bins: [...]`)
   - `heatmap`: value across two axes (use `x`, `series: [{{name}}]` for y labels, and `matrix: [[...]]`)
   - `waterfall`: walk from a start value to an end value
   - `slope`, `bump`: change in value or rank between a few periods
   - `kpi`: a single big number + label (pair with a richer second chart)
   Schema: {{"charts": [{{"id": "c1", "type": "<type>", "title": "...", "x": [...], "series": [{{"name": "...", "values": [<numbers>]}}], "source_ids": ["<exact source_id>"], "unit": "INR"|"%"|...}}]}}

Prefer official sources for headline numbers. Every chart MUST include valid `source_ids`. Never guess or type any number; compute every value in code or BigQuery SQL."""


analyst = Agent(
    name="analyst",
    model=ANALYST_MODEL,
    planner=thinking_planner(types.ThinkingLevel.HIGH),
    instruction=_analyst_instruction,
    tools=_build_tools(),
    output_key="analysis_notes",
)
