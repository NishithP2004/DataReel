"""BigQuery staging and read-only ADK BigQueryToolset integration for large dataset analysis."""

import logging
import os
import re
from datetime import datetime, timedelta, timezone

import pandas as pd

logger = logging.getLogger(__name__)

_SAFE_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]")
DEFAULT_BQ_DATASET = "datareel_runs"
DEFAULT_BQ_LOCATION = "US"
MAX_BYTES_BILLED = 1_000_000_000  # 1 GB safety cap per BigQuery query
TABLE_TTL_HOURS = 24


def _safe_table_id(run_id: str, label: str) -> str:
    prefix = _SAFE_IDENT_RE.sub("_", run_id)[:40].strip("_") or "run"
    suffix = _SAFE_IDENT_RE.sub("_", label)[:40].strip("_") or "data"
    return f"r_{prefix}_{suffix}".lower()


def sanitize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize column names to valid BigQuery / DuckDB SQL identifiers."""
    cleaned = df.copy()
    seen: dict[str, int] = {}
    new_cols: list[str] = []
    for raw_col in cleaned.columns:
        col = _SAFE_IDENT_RE.sub("_", str(raw_col).strip()).strip("_") or "col"
        if col[0].isdigit():
            col = f"c_{col}"
        col = col[:120]
        if col in seen:
            seen[col] += 1
            col = f"{col}_{seen[col]}"
        else:
            seen[col] = 0
        new_cols.append(col)
    cleaned.columns = new_cols
    return cleaned


# Keep private alias for backwards compatibility with existing callers/tests.
_sanitize_columns = sanitize_columns


def stage_dataframe_to_bigquery(
    df: pd.DataFrame,
    run_id: str,
    label: str,
) -> dict | None:
    """Load an ingested DataFrame into a temporary BigQuery table for scalable SQL analytics."""
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    if not project or df.empty:
        return None

    dataset_id = os.environ.get("BIGQUERY_DATASET", DEFAULT_BQ_DATASET).strip()
    location = os.environ.get("BIGQUERY_LOCATION", DEFAULT_BQ_LOCATION).strip()
    table_name = _safe_table_id(run_id, label)
    full_table_id = f"{project}.{dataset_id}.{table_name}"

    try:
        from google.cloud import bigquery
    except ImportError:
        logger.info("google-cloud-bigquery not installed; skipping BigQuery staging for %s.", label)
        return None

    try:
        client = bigquery.Client(project=project, location=location)
        dataset_ref = bigquery.Dataset(f"{project}.{dataset_id}")
        dataset_ref.location = location
        client.create_dataset(dataset_ref, exists_ok=True)

        clean_df = _sanitize_columns(df)
        job_config = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
            autodetect=True,
            labels={"app": "datareel"},
        )
        load_job = client.load_table_from_dataframe(clean_df, full_table_id, job_config=job_config)
        load_job.result()

        table = client.get_table(full_table_id)
        table.expires = datetime.now(timezone.utc) + timedelta(hours=TABLE_TTL_HOURS)
        client.update_table(table, ["expires"])

        logger.info("Staged %d rows to BigQuery table %s", len(clean_df), full_table_id)
        return {
            "table_id": full_table_id,
            "rows": int(len(clean_df)),
            "columns": list(clean_df.columns[:30]),
        }
    except Exception as exc:
        logger.warning("BigQuery staging skipped for %s: %s", label, exc)
        return None


def build_bigquery_toolset(tool_filter: list[str] | None = None):
    """Build ADK's official read-only BigQueryToolset (WriteMode.BLOCKED) when BigQuery is configured."""
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    if not project:
        logger.info("GOOGLE_CLOUD_PROJECT not set; BigQueryToolset disabled.")
        return None

    try:
        import google.auth
        from google.adk.integrations.bigquery import (
            BigQueryCredentialsConfig,
            BigQueryToolset,
        )
        from google.adk.integrations.bigquery.config import (
            BigQueryToolConfig,
            WriteMode,
        )
    except ImportError:
        logger.info("google-cloud-bigquery not installed; BigQueryToolset disabled.")
        return None

    try:
        credentials, _ = google.auth.default()
        creds_config = BigQueryCredentialsConfig(credentials=credentials)
    except Exception as exc:
        logger.warning("ADC unavailable for BigQueryToolset; skipping: %s", exc)
        return None

    dataset_id = os.environ.get("BIGQUERY_DATASET", DEFAULT_BQ_DATASET).strip()
    location = os.environ.get("BIGQUERY_LOCATION", DEFAULT_BQ_LOCATION).strip()

    tool_config = BigQueryToolConfig(
        write_mode=WriteMode.BLOCKED,
        maximum_bytes_billed=MAX_BYTES_BILLED,
        max_query_result_rows=200,
        compute_project_id=project,
        default_project_id=project,
        default_dataset_id=dataset_id,
        location=location,
        job_labels={"app": "datareel"},
    )

    selected_tools = tool_filter or [
        "list_dataset_ids",
        "list_table_ids",
        "get_dataset_info",
        "get_table_info",
        "execute_sql",
        "forecast",
        "analyze_contribution",
    ]
    return BigQueryToolset(
        tool_filter=selected_tools,
        credentials_config=creds_config,
        bigquery_tool_config=tool_config,
    )
