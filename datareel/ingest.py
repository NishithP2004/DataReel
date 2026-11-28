"""Generic Ingest node: fetches ranked datasets, stages large tables in BigQuery, and uploads compact files to the sandbox."""

import asyncio
import logging
import os
from pathlib import Path
import re

import agentplatform
from agentplatform import types
from google.adk import Context, Event
from google.adk.workflow import RetryConfig, node
import pandas as pd

from .bigquery_store import sanitize_columns, stage_dataframe_to_bigquery
from .sources import (
    amfi_nav_history,
    fetch_huggingface_dataset_rows,
    fetch_kaggle_dataset_csv,
    fetch_url_table,
    mospi_cpi_general,
)
from .status import set_run_data, set_stage

logger = logging.getLogger(__name__)
LARGE_TABLE_ROWS = 10_000


def _agent_engine_location(resource_name: str | None = None) -> str:
    if resource_name:
        match = re.search(r"/locations/([^/]+)/", resource_name)
        if match:
            return match.group(1)
    if loc := os.environ.get("AGENT_ENGINE_LOCATION"):
        return loc
    match = re.search(r"/locations/([^/]+)/", os.environ.get("AGENT_ENGINE", ""))
    return match.group(1) if match else "us-central1"


def cleanup_run_workspace(
    run_id: str,
    sandbox_name: str | None = None,
    local_parquets: dict[str, str] | None = None,
) -> None:
    """Best-effort cleanup of temporary /tmp parquet/CSV files and the per-run Agent Engine sandbox."""
    tmp_dir = Path("/tmp/datareel").resolve()
    for path_str in (local_parquets or {}).values():
        try:
            p = Path(path_str).resolve()
            if str(p).startswith(str(tmp_dir) + os.sep) and p.is_file():
                p.unlink(missing_ok=True)
        except Exception as exc:
            logger.debug("Could not remove temp parquet %s: %s", path_str, exc)

    if tmp_dir.is_dir():
        safe_run = re.sub(r"[^a-zA-Z0-9_-]", "_", run_id)
        for p in tmp_dir.glob(f"*_{safe_run}.*"):
            try:
                resolved = p.resolve()
                if str(resolved).startswith(str(tmp_dir) + os.sep) and resolved.is_file():
                    resolved.unlink(missing_ok=True)
            except Exception as exc:
                logger.debug("Could not remove temp file %s: %s", p, exc)

    if sandbox_name and os.environ.get("GOOGLE_CLOUD_PROJECT"):
        try:
            client = agentplatform.Client(
                project=os.environ["GOOGLE_CLOUD_PROJECT"],
                location=_agent_engine_location(sandbox_name),
            )
            client.sandboxes.delete(name=sandbox_name)
        except Exception as exc:
            logger.debug("Sandbox %s cleanup skipped (will expire via TTL): %s", sandbox_name, exc)


def _add_table(
    df: pd.DataFrame,
    tmp_dir: Path,
    run_id: str,
    label: str,
    src: dict,
    sandbox_files: list[dict],
    ingested: list[dict],
    local_parquets: dict[str, str],
) -> None:
    if df is None or df.empty:
        return
    # Normalize columns once so BigQuery, sandbox files, and DuckDB verify_sql share identical column names.
    clean_df = sanitize_columns(df)
    safe_label = re.sub(r"[^a-zA-Z0-9_]", "_", label)
    local_pq = tmp_dir / f"{safe_label}_{run_id}.parquet"
    clean_df.to_parquet(local_pq, index=False)
    local_parquets[safe_label] = str(local_pq)

    # Stage large datasets in BigQuery; keep small ones in DuckDB/sandbox.
    bq_info = stage_dataframe_to_bigquery(clean_df, run_id, safe_label) if len(clean_df) >= LARGE_TABLE_ROWS else None
    sb_df = clean_df.head(5000) if bq_info else clean_df
    sb_pq = tmp_dir / f"sb_{safe_label}_{run_id}.parquet"
    sb_csv = tmp_dir / f"sb_{safe_label}_{run_id}.csv"
    sb_df.to_parquet(sb_pq, index=False)
    sb_df.to_csv(sb_csv, index=False)

    sandbox_files.append({"name": f"{safe_label}.parquet", "content": sb_pq.read_bytes()})
    sandbox_files.append({"name": f"{safe_label}.csv", "content": sb_csv.read_bytes()})

    # Remove intermediate sandbox upload copies immediately after reading into memory.
    sb_pq.unlink(missing_ok=True)
    sb_csv.unlink(missing_ok=True)

    ingested.append(
        {
            "source_id": src["id"],
            "kind": src.get("kind", "official"),
            "title": src.get("title", src["id"]),
            "url": src.get("url", ""),
            "licence": src.get("licence", ""),
            "file": f"{safe_label}.parquet",
            "rows": int(len(clean_df)),
            "columns": [str(c) for c in clean_df.columns[:25]],
            "bigquery_table": bq_info["table_id"] if bq_info else None,
        }
    )


_WORD_NUMS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
}


def resolve_plan_period(plan: dict, now_utc: pd.Timestamp | None = None) -> dict:
    """Resolve period_start and period_end on plan without shrinking stated durations."""
    now = now_utc or pd.Timestamp.now("UTC")
    cur_ym = now.strftime("%Y-%m")
    p_start = (plan.get("period_start") or "").strip() or None
    p_end = (plan.get("period_end") or "").strip() or None
    t_range = (plan.get("time_range") or "").strip()

    def _duration_offset(text: str) -> pd.DateOffset | None:
        low = text.lower()
        if "decade" in low:
            return pd.DateOffset(years=10)
        m_yr = re.search(r"(\d+)\s*(?:-\s*)?(?:year|yr)s?", low)
        if m_yr:
            return pd.DateOffset(years=int(m_yr.group(1)))
        for word, n in _WORD_NUMS.items():
            if re.search(rf"\b{word}\s*(?:-\s*)?(?:year|yr)s?\b", low):
                return pd.DateOffset(years=n)
        m_mo = re.search(r"(\d+)\s*(?:-\s*)?(?:month|mo)s?", low)
        if m_mo:
            return pd.DateOffset(months=int(m_mo.group(1)))
        return None

    if p_start or p_end:
        if not p_end:
            p_end = cur_ym
        if not p_start:
            off = _duration_offset(t_range) or pd.DateOffset(years=5)
            p_start = (pd.Timestamp(f"{p_end}-01") - off).strftime("%Y-%m")
    elif t_range:
        years_pair = re.findall(r"\b(19\d{2}|20\d{2})\b", t_range)
        off = _duration_offset(t_range)
        if len(years_pair) >= 2:
            p_start = f"{years_pair[0]}-01"
            p_end = f"{years_pair[-1]}-12"
        elif off is not None:
            p_end = cur_ym
            p_start = (now - off).strftime("%Y-%m")
        else:
            p_end = cur_ym
            p_start = (now - pd.DateOffset(years=5)).strftime("%Y-%m")
    else:
        p_end = cur_ym
        p_start = (now - pd.DateOffset(years=5)).strftime("%Y-%m")

    return {**plan, "period_start": p_start, "period_end": p_end}


def _ingest_sync(run_id: str, plan: dict, ranked_sources: list[dict]) -> tuple[str, dict[str, str], list[dict]]:
    tmp_dir = Path("/tmp/datareel")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    period_start = plan.get("period_start")
    period_end = plan.get("period_end")

    sandbox_files: list[dict] = []
    ingested: list[dict] = []
    local_parquets: dict[str, str] = {}
    counts = {"kaggle": 0, "huggingface": 0, "official": 0}

    primary = [s for s in ranked_sources if s.get("use_for_numbers", True)]
    secondary = [s for s in ranked_sources if not s.get("use_for_numbers", True)]

    for batch in (primary, secondary):
        if ingested:
            break
        for src in batch:
            kind = src.get("kind")
            src_id = src.get("id", "")
            params = src.get("params") or {}
            try:
                if src_id == "amfi_nav" and period_start and period_end and params.get("scheme_code") and params.get("mf"):
                    df = amfi_nav_history(params["scheme_code"], period_start, period_end, int(params["mf"]))
                    _add_table(df, tmp_dir, run_id, "amfi_nav", src, sandbox_files, ingested, local_parquets)
                elif src_id == "mospi_cpi" and period_start and period_end:
                    df = mospi_cpi_general(period_start, period_end)
                    _add_table(df, tmp_dir, run_id, "mospi_cpi", src, sandbox_files, ingested, local_parquets)
                elif kind == "official" and src.get("url") and counts["official"] < 2:
                    df = fetch_url_table(src["url"])
                    if df is not None and not df.empty:
                        counts["official"] += 1
                        _add_table(
                            df, tmp_dir, run_id, f"official_{counts['official']}", src, sandbox_files, ingested, local_parquets
                        )
                elif kind == "kaggle" and counts["kaggle"] < 2:
                    df = fetch_kaggle_dataset_csv(src_id)
                    if df is not None and not df.empty:
                        counts["kaggle"] += 1
                        _add_table(
                            df, tmp_dir, run_id, f"kaggle_{counts['kaggle']}", src, sandbox_files, ingested, local_parquets
                        )
                elif kind == "huggingface" and counts["huggingface"] < 2:
                    df = fetch_huggingface_dataset_rows(src_id)
                    if df is not None and not df.empty:
                        counts["huggingface"] += 1
                        _add_table(
                            df, tmp_dir, run_id, f"hf_{counts['huggingface']}", src, sandbox_files, ingested, local_parquets
                        )
                elif kind == "bigquery" and src_id:
                    ingested.append(
                        {
                            "source_id": src_id,
                            "kind": "bigquery",
                            "title": src.get("title", src_id),
                            "url": src.get("url", ""),
                            "licence": src.get("licence", ""),
                            "bigquery_table": src_id.removeprefix("bigquery:"),
                        }
                    )
            except Exception as exc:
                logger.warning("Skipped %s: %s", src_id, exc)

    if not ingested:
        raise RuntimeError("No usable public datasets or BigQuery tables could be ingested for this question.")

    client = agentplatform.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=_agent_engine_location(),
    )
    op = client.sandboxes.create(
        spec={"code_execution_environment": {}},
        name=os.environ["AGENT_ENGINE"],
        config=types.CreateRuntimeSandboxConfig(display_name=run_id, ttl="3600s"),
    )
    sandbox_name = op.response.name
    client.sandboxes.execute_code(
        name=sandbox_name,
        input_data={
            "code": "import os; print('Sandbox files:', sorted(os.listdir('.')))",
            "files": sandbox_files,
        },
    )
    return sandbox_name, local_parquets, ingested


@node(retry_config=RetryConfig(max_attempts=1), timeout=900.0)
async def ingest(ctx: Context, plan: dict, sources: dict | None = None):
    run_id = re.sub(r"[^a-zA-Z0-9_-]", "_", ctx.session.id)
    set_stage(run_id, "plan", "done")
    set_stage(run_id, "discover", "done")

    resolved_plan = resolve_plan_period(plan or {})
    personalisation = {
        "language": ctx.state.get("user:lang") or resolved_plan.get("language") or "en-IN",
        "voice": ctx.state.get("user:voice") or "Kore",
        "audience": ctx.state.get("user:audience") or "general public",
        "tone": ctx.state.get("user:tone") or "warm, clear explainer",
    }
    ranked_sources = sorted((sources or {}).get("sources") or [], key=lambda s: s.get("rank", 99))
    set_run_data(
        run_id,
        {
            "question": resolved_plan.get("question", ""),
            "plan": resolved_plan,
            "personalisation": personalisation,
            "sources": ranked_sources,
        },
    )
    set_stage(run_id, "ingest", "running")

    try:
        sandbox_name, local_parquets, ingested = await asyncio.to_thread(
            _ingest_sync, run_id, resolved_plan, ranked_sources
        )
    except BaseException as exc:
        set_stage(run_id, "ingest", "failed", {"error": str(exc)})
        raise

    set_run_data(run_id, {"ingested_datasets": ingested})
    set_stage(run_id, "ingest", "done", {"datasets": len(ingested)})
    set_stage(run_id, "analyse", "running")
    yield Event(
        state={
            "plan": resolved_plan,
            "sandbox_name": sandbox_name,
            "local_parquets": local_parquets,
            "ingested_datasets": ingested,
        }
    )
