"""Generic Discover agent: ranks official Indian portals first, then BigQuery, Kaggle MCP, and Hugging Face."""

import json
import os

import requests
from google.adk import Agent
from google.adk.tools import google_search
from google.genai import types

from .bigquery_store import build_bigquery_toolset
from .models import DISCOVER_MODEL, WEB_SEARCH_MODEL
from .schemas import SourceList

web_search = Agent(
    name="web_search",
    model=WEB_SEARCH_MODEL,
    description="Searches the web for official Indian public data portals.",
    instruction="Find official Indian public data pages (data.gov.in, mospi.gov.in, rbi.org.in, amfiindia.com, sebi.gov.in, etc.). Cite exact URLs, publishers, and licences.",
    tools=[google_search],
    generate_content_config=types.GenerateContentConfig(
        tool_config=types.ToolConfig(include_server_side_tool_invocations=True)
    ),
    mode="single_turn",
)


def search_huggingface(query: str) -> list[dict]:
    """Search public Hugging Face datasets."""
    token = os.environ.get("HF_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = requests.get(
        "https://huggingface.co/api/datasets",
        params={"search": query, "limit": 5},
        headers=headers,
        timeout=15,
    )
    r.raise_for_status()
    return [
        {
            "id": d["id"],
            "url": f"https://huggingface.co/datasets/{d['id']}",
            "publisher": d.get("author") or d["id"].split("/")[0],
            "licence": str((d.get("cardData") or {}).get("license") or "See dataset card"),
        }
        for d in r.json()
        if d.get("id")
    ]


def _build_tools() -> list:
    tools: list = [search_huggingface]
    bq = build_bigquery_toolset(["list_dataset_ids", "list_table_ids", "get_table_info"])
    if bq:
        tools.append(bq)
    kaggle_token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if kaggle_token:
        try:
            from google.adk.tools.mcp_tool import McpToolset
            from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

            tools.insert(
                0,
                McpToolset(
                    connection_params=StreamableHTTPConnectionParams(
                        url="https://www.kaggle.com/mcp",
                        headers={"Authorization": f"Bearer {kaggle_token}"},
                    ),
                    tool_filter=["search_datasets", "get_dataset_info", "get_dataset_files_summary"],
                ),
            )
        except ImportError:
            pass
    return tools


def _discover_instruction(ctx) -> str:
    plan = ctx.state.get("plan", {})
    return (
        f"Plan: {json.dumps(plan, ensure_ascii=False)}\n"
        "Find and rank the best public datasets for this question (rank=1 is highest priority):\n"
        "1. Search official Indian data sources first (data.gov.in, MoSPI, RBI, AMFI, SEBI, etc.) using web_search.\n"
        '   - If an AMFI mutual fund scheme is needed, use id="amfi_nav", kind="official", and put {"scheme_code": "...", "mf": "..."} in params.\n'
        '   - If MoSPI CPI inflation is needed, use id="mospi_cpi", kind="official".\n'
        '   - For other direct official CSV/JSON/Parquet links, use kind="official" with the direct download URL.\n'
        '2. Check BigQuery public tables if relevant (id="bigquery:<project>.<dataset>.<table>", kind="bigquery").\n'
        '3. Search Kaggle (search_datasets) and Hugging Face (search_huggingface) and include relevant datasets (id="kaggle:<owner>/<slug>", kind="kaggle"; id="hf:<dataset_id>", kind="huggingface").\n'
        "Record url, publisher, licence, rank, and use_for_numbers for every candidate source."
    )


discover = Agent(
    name="discover",
    model=DISCOVER_MODEL,
    instruction=_discover_instruction,
    tools=_build_tools(),
    sub_agents=[web_search],
    output_schema=SourceList,
    output_key="sources",
)
