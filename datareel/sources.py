"""Public dataset fetchers: official Indian portals (AMFI, MoSPI, direct CSV/JSON), Kaggle, and Hugging Face."""

from concurrent.futures import ThreadPoolExecutor
import io
import ipaddress
import logging
import os
import socket
from urllib.parse import parse_qs, urljoin, urlparse
import zipfile

from google.api_core.exceptions import NotFound
from google.cloud import storage
import pandas as pd
import requests

logger = logging.getLogger(__name__)

AMFI_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
MOSPI_CPI_URL = "https://api.mospi.gov.in/api/cpi/getCPIIndex"
HF_DATASETS_SERVER = "https://datasets-server.huggingface.co"
KAGGLE_DOWNLOAD_API = "https://www.kaggle.com/api/v1/datasets/download"
MAX_DATASET_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_REDIRECTS = 5

_storage_client: storage.Client | None = None


def get_storage_client() -> storage.Client:
    """Return a cached Google Cloud Storage client."""
    global _storage_client
    if _storage_client is None:
        _storage_client = storage.Client()
    return _storage_client


def validate_public_url(url: str) -> str:
    """Validate that a URL uses HTTP(S) and resolves strictly to public IP addresses (anti-SSRF)."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported URL scheme or missing host: {url!r}")

    hostname = parsed.hostname
    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Cannot resolve host {hostname!r}") from exc

    if not addr_infos:
        raise ValueError(f"No network addresses found for {hostname!r}")

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Blocked non-public address for {hostname!r}")
    return url.strip()


def _safe_download_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_DATASET_BYTES,
    timeout: int = 30,
) -> bytes:
    """Download up to max_bytes from a validated public URL, verifying every redirect hop."""
    current_url = validate_public_url(url)
    session = requests.Session()

    for _ in range(MAX_REDIRECTS + 1):
        with session.get(
            current_url,
            headers=headers,
            stream=True,
            allow_redirects=False,
            timeout=timeout,
        ) as resp:
            if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    raise ValueError("Redirect missing Location header.")
                current_url = validate_public_url(urljoin(current_url, location))
                continue

            resp.raise_for_status()
            buf = io.BytesIO()
            for chunk in resp.iter_content(65536):
                if not chunk:
                    continue
                buf.write(chunk)
                if buf.tell() > max_bytes:
                    raise ValueError(f"Dataset exceeds {max_bytes} byte limit.")
            return buf.getvalue()

    raise ValueError("Too many redirects while fetching dataset.")


def _load_cache(blob_name: str) -> pd.DataFrame | None:
    bucket = os.environ.get("OUTPUT_BUCKET") or os.environ.get("ARTIFACT_BUCKET")
    if not bucket:
        return None
    try:
        raw = get_storage_client().bucket(bucket).blob(blob_name).download_as_bytes()
        return pd.read_parquet(io.BytesIO(raw))
    except NotFound:
        return None
    except Exception as exc:
        logger.debug("Cache read skipped for %s: %s", blob_name, exc)
        return None


def _save_cache(blob_name: str, df: pd.DataFrame) -> None:
    bucket = os.environ.get("OUTPUT_BUCKET") or os.environ.get("ARTIFACT_BUCKET")
    if not bucket or df.empty:
        return
    try:
        buf = io.BytesIO()
        df.to_parquet(buf, index=False)
        get_storage_client().bucket(bucket).blob(blob_name).upload_from_string(
            buf.getvalue(), content_type="application/octet-stream"
        )
    except Exception as exc:
        logger.debug("Cache write skipped for %s: %s", blob_name, exc)


def parse_amfi_nav_text(text: str, scheme_code: str) -> pd.DataFrame:
    """Parse AMFI semicolon-separated NAV history for one scheme."""
    prefix = f"{scheme_code};"
    rows = []
    for line in text.splitlines():
        if not line.startswith(prefix):
            continue
        parts = line.split(";")
        if len(parts) < 8:
            continue
        for idx in (4, 6):
            try:
                rows.append({"date": parts[7].strip(), "nav": float(parts[idx].strip())})
                break
            except ValueError:
                continue
    if not rows:
        return pd.DataFrame(columns=["date", "nav"])
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], format="%d-%b-%Y", errors="coerce")
    return df.dropna().drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)


def amfi_nav_history(scheme_code: str, start: str, end: str, mf: int) -> pd.DataFrame:
    """Daily NAVs for one AMFI scheme, fetched in 90-day chunks with GCS caching."""
    cache_key = f"cache/amfi_nav_{scheme_code}_{start}_{end}.parquet"
    cached = _load_cache(cache_key)
    if cached is not None:
        return cached

    start_ts = pd.Timestamp(f"{start}-01")
    end_ts = pd.Timestamp(f"{end}-01") + pd.offsets.MonthEnd(0)
    session = requests.Session()
    frames: list[pd.DataFrame] = []
    cur = start_ts
    while cur <= end_ts:
        c_end = min(end_ts, cur + pd.Timedelta(days=89))
        resp = session.get(
            AMFI_URL,
            params={"frmdt": f"{cur:%d-%b-%Y}", "todt": f"{c_end:%d-%b-%Y}", "mf": mf, "tp": 1},
            timeout=30,
        )
        resp.raise_for_status()
        chunk = parse_amfi_nav_text(resp.text, scheme_code)
        if not chunk.empty:
            frames.append(chunk)
        cur = c_end + pd.Timedelta(days=1)

    if not frames:
        return pd.DataFrame(columns=["date", "nav"])

    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    _save_cache(cache_key, df)
    return df


def _fetch_mospi_month(month: pd.Period) -> dict | None:
    r = requests.get(
        MOSPI_CPI_URL,
        params={
            "base_year": 2012,
            "series": "Current",
            "year": month.year,
            "month_code": month.month,
            "state_code": 99,
            "sector_code": 3,
            "group_code": 0,
            "format": "json",
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json().get("data") or []
    if data and data[0].get("index") is not None:
        return {"month": str(month), "cpi_index": float(data[0]["index"])}
    return None


def mospi_cpi_general(start: str, end: str) -> pd.DataFrame:
    """All-India Combined CPI General index (base 2012=100) from MoSPI, fetched concurrently."""
    cache_key = f"cache/mospi_cpi_{start}_{end}.parquet"
    cached = _load_cache(cache_key)
    if cached is not None:
        return cached

    periods = list(pd.period_range(start, end, freq="M"))
    if not periods:
        return pd.DataFrame(columns=["month", "cpi_index"])

    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, len(periods))) as pool:
        for item in pool.map(_fetch_mospi_month, periods):
            if item is not None:
                rows.append(item)

    if not rows:
        return pd.DataFrame(columns=["month", "cpi_index"])

    df = pd.DataFrame(rows).sort_values("month").reset_index(drop=True)
    _save_cache(cache_key, df)
    return df


def _infer_url_format(url: str) -> str | None:
    parsed = urlparse(url.strip())
    path_lower = parsed.path.lower()
    for ext in (".parquet", ".json", ".csv"):
        if path_lower.endswith(ext):
            return ext.lstrip(".")
    fmt_vals = [v.lower() for v in parse_qs(parsed.query).get("format", [])]
    for fmt in fmt_vals:
        if fmt in ("parquet", "json", "csv"):
            return fmt
    return None


def fetch_url_table(url: str) -> pd.DataFrame | None:
    """Fetch a direct CSV, Parquet, or JSON table from a validated public portal URL."""
    fmt = _infer_url_format(url)
    if fmt is None:
        return None

    content = _safe_download_bytes(url, max_bytes=MAX_DATASET_BYTES, timeout=30)
    if fmt == "parquet":
        return pd.read_parquet(io.BytesIO(content))
    if fmt == "json":
        data = pd.io.json.ujson_loads(content.decode("utf-8")) if hasattr(pd.io.json, "ujson_loads") else None
        if data is None:
            import json

            data = json.loads(content.decode("utf-8"))
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [])
        return pd.DataFrame(data) if data else None
    return pd.read_csv(io.BytesIO(content), nrows=100_000)


def fetch_huggingface_dataset_rows(dataset_id: str, limit: int = 500) -> pd.DataFrame | None:
    """Fetch tabular rows from a Hugging Face dataset."""
    clean_id = dataset_id.removeprefix("hf:").strip()
    token = os.environ.get("HF_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    splits_resp = requests.get(
        f"{HF_DATASETS_SERVER}/splits",
        params={"dataset": clean_id},
        headers=headers,
        timeout=20,
    )
    splits_resp.raise_for_status()
    splits = splits_resp.json().get("splits") or []
    if not splits:
        return None
    config, split = splits[0]["config"], splits[0]["split"]

    rows: list[dict] = []
    for offset in range(0, limit, 100):
        batch_resp = requests.get(
            f"{HF_DATASETS_SERVER}/rows",
            params={
                "dataset": clean_id,
                "config": config,
                "split": split,
                "offset": offset,
                "length": min(100, limit - offset),
            },
            headers=headers,
            timeout=25,
        )
        batch_resp.raise_for_status()
        batch = batch_resp.json().get("rows") or []
        if not batch:
            break
        rows.extend(item["row"] for item in batch if "row" in item)
        if len(batch) < 100:
            break
    return pd.DataFrame(rows) if rows else None


def fetch_kaggle_dataset_csv(owner_slug: str) -> pd.DataFrame | None:
    """Download a public Kaggle dataset archive and load its first CSV/Parquet table safely."""
    token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if not token:
        return None
    clean_slug = owner_slug.removeprefix("kaggle:").strip()
    if not clean_slug or "/" not in clean_slug or ".." in clean_slug:
        return None

    try:
        archive_bytes = _safe_download_bytes(
            f"{KAGGLE_DOWNLOAD_API}/{clean_slug}",
            headers={"Authorization": f"Bearer {token}"},
            max_bytes=MAX_DATASET_BYTES,
            timeout=30,
        )
    except ValueError:
        return None

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
        tabular = [
            n
            for n in zf.namelist()
            if ".." not in n and not n.startswith(("/", "\\")) and "\\" not in n and n.lower().endswith((".csv", ".parquet"))
        ]
        if not tabular:
            return None
        target = tabular[0]
        info = zf.getinfo(target)
        if info.file_size > MAX_UNCOMPRESSED_BYTES:
            logger.warning("Skipping Kaggle file %s exceeding uncompressed limit (%d bytes).", target, info.file_size)
            return None
        raw = zf.read(target)
        return (
            pd.read_parquet(io.BytesIO(raw))
            if target.lower().endswith(".parquet")
            else pd.read_csv(io.BytesIO(raw), nrows=100_000)
        )
