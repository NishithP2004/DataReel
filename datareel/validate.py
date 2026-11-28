"""Generic Validate node: checks provenance, numeric integrity, chart shapes, and re-runs verify_sql in locked-down DuckDB."""

import asyncio
import json
import math
import re

import duckdb
from google.adk import Context, Event
import pyarrow.parquet as pq

from .ingest import cleanup_run_workspace
from .status import set_run_data, set_stage

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(read_csv|read_parquet|read_json|read_text|read_blob|parquet_scan|csv_scan|json_scan|glob|"
    r"copy|attach|detach|install|load|pragma|set|call|export|import|create|insert|update|delete|drop|alter)\b",
    re.IGNORECASE,
)


def _is_finite_number(val: object) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _sanitize_verify_sql(sql: str) -> str:
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("verify_sql is empty")
    if ";" in cleaned:
        raise ValueError("verify_sql must be a single SELECT/WITH query")
    first_token = cleaned.split(None, 1)[0].upper()
    if first_token not in ("SELECT", "WITH"):
        raise ValueError("verify_sql must start with SELECT or WITH")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise ValueError("verify_sql contains disallowed SQL keyword or external reader")
    return cleaned


def _run_verify_sql(sql: str, local_parquets: dict[str, str]) -> float:
    safe_sql = _sanitize_verify_sql(sql)
    con = duckdb.connect(":memory:")
    try:
        for name, path in local_parquets.items():
            safe_view = re.sub(r"[^a-zA-Z0-9_]", "_", name)
            con.register(safe_view, pq.read_table(path))
        # Block all host filesystem and network access inside DuckDB before running LLM-authored SQL.
        con.execute("SET enable_external_access = false")
        row = con.execute(safe_sql).fetchone()
        if not row or row[0] is None:
            raise ValueError("verify_sql returned no scalar value")
        return float(row[0])
    finally:
        con.close()


def validate_facts_payload(
    facts: list[dict],
    allowed_source_ids: set[str],
    charts: list[dict] | None = None,
    local_parquets: dict[str, str] | None = None,
) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not facts:
        return False, ["facts list is empty"]

    verified_count = 0
    has_local_fact = False

    for fact in facts:
        fid = fact.get("id", "unknown")
        val = fact.get("value")
        if not _is_finite_number(val):
            errors.append(f"{fid} value is not a finite number")
        src_ids = fact.get("source_ids") or []
        if not src_ids or not set(src_ids).issubset(allowed_source_ids):
            errors.append(f"{fid} has invalid source_ids: {src_ids}")
        if not fact.get("method"):
            errors.append(f"{fid} is missing method")

        if any(not str(s).startswith("bigquery:") for s in src_ids):
            has_local_fact = True

        verify_sql = fact.get("verify_sql")
        if verify_sql and local_parquets:
            try:
                expected = _run_verify_sql(verify_sql, local_parquets)
                if not _is_finite_number(expected):
                    errors.append(f"{fid} verify_sql returned non-finite number")
                else:
                    tol = max(1e-3, abs(expected) * 0.005)
                    if _is_finite_number(val) and abs(float(val) - expected) > tol:
                        errors.append(f"{fid} verify_sql mismatch: {val} vs {expected:.4f}")
                    else:
                        verified_count += 1
            except Exception as exc:
                errors.append(f"{fid} verify_sql failed: {exc}")

    if local_parquets and has_local_fact and verified_count == 0 and not errors:
        errors.append("At least one headline fact from local parquet datasets must include a passing verify_sql query")

    for chart in charts or []:
        cid = chart.get("id", "unknown")
        ctype = chart.get("type", "bar")
        c_sources = chart.get("source_ids") or []
        if not c_sources or not set(c_sources).issubset(allowed_source_ids):
            errors.append(f"Chart {cid} has invalid or missing source_ids: {c_sources}")

        if ctype == "kpi":
            kpi_vals = (chart.get("series") or [{}])[0].get("values") or []
            if not kpi_vals or not all(_is_finite_number(v) for v in kpi_vals):
                errors.append(f"Chart {cid} (kpi) missing finite value")
            continue
        if ctype == "scatter":
            pts = chart.get("points") or []
            if not pts:
                errors.append(f"Chart {cid} (scatter) missing points")
            elif not all(_is_finite_number(p.get("x")) and _is_finite_number(p.get("y")) for p in pts):
                errors.append(f"Chart {cid} (scatter) contains non-finite coordinates")
            continue
        if ctype == "histogram":
            bins = chart.get("bins") or (chart.get("series") or [{}])[0].get("values") or []
            if not bins:
                errors.append(f"Chart {cid} (histogram) missing bins")
            elif not all(_is_finite_number(v) for v in bins):
                errors.append(f"Chart {cid} (histogram) contains non-finite bin values")
            continue
        if ctype == "heatmap":
            matrix = chart.get("matrix") or []
            if not matrix:
                errors.append(f"Chart {cid} (heatmap) missing matrix")
            elif not all(_is_finite_number(cell) for row in matrix for cell in (row or [])):
                errors.append(f"Chart {cid} (heatmap) contains non-finite matrix values")
            continue

        x_len = len(chart.get("x") or [])
        series_list = chart.get("series") or []
        if not series_list:
            errors.append(f"Chart {cid} ({ctype}) missing series")
        for series in series_list:
            vals = series.get("values") or []
            if x_len and len(vals) != x_len:
                errors.append(f"Chart {cid} series length mismatch")
            if not all(_is_finite_number(v) for v in vals):
                errors.append(f"Chart {cid} contains non-finite series values")

    return len(errors) == 0, errors


async def validate(
    ctx: Context,
    sources: dict | None = None,
    ingested_datasets: list | None = None,
    local_parquets: dict[str, str] | None = None,
    sandbox_name: str | None = None,
    validate_tries: int = 0,
):
    run_id = re.sub(r"[^a-zA-Z0-9_-]", "_", ctx.session.id)
    set_stage(run_id, "analyse", "done")
    set_stage(run_id, "validate", "running")

    artifact = await ctx.load_artifact("facts.json")
    if artifact is None or artifact.inline_data is None:
        if validate_tries >= 2:
            set_stage(run_id, "validate", "failed", {"errors": ["facts.json artifact missing after retries"]})
            await asyncio.to_thread(cleanup_run_workspace, run_id, sandbox_name, local_parquets)
            raise RuntimeError("facts.json artifact missing after retries.")
        yield Event(
            output="Fix: facts.json artifact was not found. Write facts.json in the sandbox.",
            route="FIX",
            state={"validate_tries": validate_tries + 1},
        )
        return

    facts = json.loads(artifact.inline_data.data.decode("utf-8")).get("facts", [])
    charts = None
    charts_art = await ctx.load_artifact("charts.json")
    if charts_art and charts_art.inline_data:
        charts = json.loads(charts_art.inline_data.data.decode("utf-8")).get("charts", [])

    allowed = {s["id"] for s in (sources or {}).get("sources") or [] if s.get("id")}
    allowed |= {d["source_id"] for d in (ingested_datasets or []) if d.get("source_id")}

    ok, errors = await asyncio.to_thread(
        validate_facts_payload, facts, allowed, charts, local_parquets
    )
    if ok:
        facts_public = [{"id": f["id"], "label": f["label"], "unit": f["unit"]} for f in facts]
        charts_public = [
            {"id": c.get("id"), "type": c.get("type", "bar"), "title": re.sub(r"\d+", "", c.get("title", "")).strip()}
            for c in (charts or [])
            if c.get("id")
        ]
        set_stage(run_id, "validate", "done", {"fact_count": len(facts)})
        set_stage(run_id, "storyboard", "running")
        set_run_data(run_id, {"facts": facts})
        await asyncio.to_thread(cleanup_run_workspace, run_id, sandbox_name, local_parquets)
        yield Event(
            state={
                "facts": facts,
                "facts_public": facts_public,
                "charts_public": charts_public,
                "validate_tries": 0,
            },
            route="OK",
        )
        return

    if validate_tries >= 2:
        set_stage(run_id, "validate", "failed", {"errors": errors})
        await asyncio.to_thread(cleanup_run_workspace, run_id, sandbox_name, local_parquets)
        raise RuntimeError("Validation failed: " + "; ".join(errors))

    yield Event(
        output="Fix: " + "; ".join(errors),
        route="FIX",
        state={"validate_tries": validate_tries + 1},
    )
