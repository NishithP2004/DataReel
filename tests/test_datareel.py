"""Unit and security tests for DataReel: planning, BigQuery/DuckDB parity, SSRF/zip/SQL hardening, Range media API, and fallback rendering."""

import asyncio
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import wave
import zipfile

import duckdb
from fastapi.testclient import TestClient
from google.adk.planners import BuiltInPlanner
from google.api_core.exceptions import NotFound
import pandas as pd

try:
    from PIL import Image as PILImage
except ImportError:
    PILImage = None

from datareel.analyst import analyst
from datareel.bigquery_store import _safe_table_id, sanitize_columns
from datareel.discover import discover, web_search
from datareel.ingest import _add_table, ingest, resolve_plan_period
from datareel.languages import TTS_LANGUAGES, TTS_VOICES
from datareel.planner import planner
from datareel.producer import enrich_facts_display, fill, format_fact_value, pcm_to_wav, producer, wav_duration_seconds
from datareel.render import render
from datareel.schemas import Plan
from datareel.sources import (
    _infer_url_format,
    amfi_nav_history,
    fetch_kaggle_dataset_csv,
    mospi_cpi_general,
    parse_amfi_nav_text,
    validate_public_url,
)
from datareel.storyboard import check, storyboard, validate_storyboard_placeholders
from datareel.validate import _run_verify_sql, validate_facts_payload

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "render"))
import fallback_render  # noqa: E402


class TestDataReel(unittest.TestCase):
    def test_generic_plan_schema(self):
        plan = Plan(
            question="How fast did EV registrations grow across Indian states since 2020?",
            metrics=["total EV registrations", "YoY CAGR"],
            time_range="2020-2025",
            period_start="2020-01",
            period_end="2025-12",
            geography="India",
            candidate_sources=["data.gov.in", "Kaggle", "Hugging Face"],
            search_queries=["India EV registrations", "Vahan EV dataset"],
            language="en-IN",
        )
        self.assertEqual(plan.geography, "India")
        self.assertEqual(len(plan.metrics), 2)

    def test_builtin_planner_and_thinking_mode(self):
        for agent in (planner, analyst, storyboard):
            self.assertIsInstance(agent.planner, BuiltInPlanner)
            self.assertTrue(agent.planner.thinking_config.include_thoughts)

        # Ensure every agent instruction renders cleanly without ADK template KeyErrors (such as `{name}`).
        dummy_ctx = MagicMock()
        dummy_ctx.state = {"plan": {"question": "Test?", "language": "en-IN"}, "sources": {}, "ingested_datasets": [], "facts_public": []}
        for agent in (planner, discover, web_search, analyst, storyboard):
            if callable(agent.instruction):
                rendered = agent.instruction(dummy_ctx)
                self.assertIsInstance(rendered, str)
                self.assertTrue(len(rendered) > 20)
            else:
                self.assertNotRegex(agent.instruction, r"\{[a-zA-Z_][a-zA-Z0-9_]*\}")

    def test_pcm_to_wav_and_duration(self):
        pcm = b"\x00\x01" * 24000
        wav_bytes = pcm_to_wav(pcm, mime_type="audio/l16;rate=24000", sample_rate=16000, channels=1)
        self.assertTrue(wav_bytes.startswith(b"RIFF"))
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 16000)
        self.assertAlmostEqual(wav_duration_seconds(wav_bytes), 1.5, places=3)
        self.assertEqual(pcm_to_wav(wav_bytes), wav_bytes)
        mp3_fake = b"ID3\x03\x00"
        self.assertEqual(pcm_to_wav(mp3_fake, mime_type="audio/mpeg"), mp3_fake)

    def test_bigquery_and_duckdb_column_parity(self):
        self.assertEqual(_safe_table_id("run-123/abc", "kaggle data!"), "r_run_123_abc_kaggle_data")
        df = pd.DataFrame({"1st Metric (%)": [10, 20], "col name": [3, 4], "col-name": [5, 6]})
        cleaned = sanitize_columns(df)
        self.assertEqual(list(cleaned.columns), ["c_1st_Metric", "col_name", "col_name_1"])

        with tempfile.TemporaryDirectory() as tmpdir:
            sandbox_files: list[dict] = []
            ingested: list[dict] = []
            local_parquets: dict[str, str] = {}
            _add_table(
                df,
                Path(tmpdir),
                "run1",
                "sample",
                {"id": "official_test", "kind": "official", "title": "Test"},
                sandbox_files,
                ingested,
                local_parquets,
            )
            self.assertEqual(ingested[0]["columns"], ["c_1st_Metric", "col_name", "col_name_1"])
            # DuckDB verify_sql can query the exact sanitized column name used by BigQuery.
            val = _run_verify_sql("SELECT SUM(c_1st_Metric) FROM sample", local_parquets)
            self.assertEqual(val, 30.0)

    def test_duckdb_verify_sql_blocks_external_access_and_injection(self):
        df = pd.DataFrame({"x": [5, 7]})
        with tempfile.TemporaryDirectory() as tmpdir:
            pq_path = str(Path(tmpdir) / "t.parquet")
            df.to_parquet(pq_path, index=False)
            parquets = {"t": pq_path}

            self.assertEqual(_run_verify_sql("WITH s AS (SELECT SUM(x) AS v FROM t) SELECT v FROM s;", parquets), 12.0)
            for malicious in (
                "SELECT * FROM read_csv('/etc/passwd')",
                "COPY t TO '/tmp/leak.csv'",
                "SELECT 1; DROP TABLE t",
                "PRAGMA database_list",
            ):
                with self.assertRaises(Exception):
                    _run_verify_sql(malicious, parquets)

    def test_ssrf_url_validation_and_query_string_formats(self):
        self.assertEqual(_infer_url_format("https://data.gov.in/dataset/export.csv?download=1"), "csv")
        self.assertEqual(_infer_url_format("https://api.example.org/v1/records?format=json&limit=50"), "json")
        self.assertIsNone(_infer_url_format("https://example.org/landing-page"))

        with self.assertRaises(ValueError):
            validate_public_url("file:///etc/passwd")

        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 80))]):
            with self.assertRaises(ValueError):
                validate_public_url("http://metadata.google.internal/computeMetadata/v1/?format=json")

        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 8080))]):
            with self.assertRaises(ValueError):
                validate_public_url("http://localhost:8080/secret.csv")

    def test_kaggle_zip_bomb_protection(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("safe.csv", "a,b\n1,2\n")

        with patch.dict(os.environ, {"KAGGLE_API_TOKEN": "dummy"}), patch(
            "datareel.sources._safe_download_bytes", return_value=buf.getvalue()
        ):
            df = fetch_kaggle_dataset_csv("kaggle:owner/slug")
            self.assertEqual(len(df), 1)

            with patch("datareel.sources.MAX_UNCOMPRESSED_BYTES", 4):
                blocked = fetch_kaggle_dataset_csv("kaggle:owner/slug")
                self.assertIsNone(blocked)

    def test_empty_amfi_and_mospi_responses_do_not_crash(self):
        mock_resp = MagicMock()
        mock_resp.text = "Header only\n"
        mock_resp.json.return_value = {"data": []}
        mock_resp.raise_for_status.return_value = None

        with patch.dict(os.environ, {"OUTPUT_BUCKET": "", "ARTIFACT_BUCKET": ""}), patch(
            "requests.Session.get", return_value=mock_resp
        ), patch("requests.get", return_value=mock_resp):
            empty_amfi = amfi_nav_history("120716", "2024-01", "2024-02", 1)
            self.assertTrue(empty_amfi.empty)
            empty_mospi = mospi_cpi_general("2024-01", "2024-02")
            self.assertTrue(empty_mospi.empty)

    def test_parse_amfi_nav_text(self):
        raw = "\n".join(
            [
                "Scheme Code;Scheme Name;ISIN Div Payout;ISIN Div Reinvestment;Net Asset Value;Repurchase Price;Sale Price;Date",
                "120716;Fund A;INF000000001;-;51.2345;;;01-Jan-2020",
                "120716;Fund A;INF000000001;-;52.1000;;;01-Feb-2020",
            ]
        )
        df = parse_amfi_nav_text(raw, "120716")
        self.assertEqual(len(df), 2)
        self.assertAlmostEqual(float(df.iloc[0]["nav"]), 51.2345, places=4)

    def test_generic_validate_with_verify_sql_small_ratios_and_chart_provenance(self):
        df = pd.DataFrame({"year": [2021, 2022, 2023], "registrations": [300000, 1000000, 1500000], "share": [0.12, 0.15, 0.18]})
        with tempfile.TemporaryDirectory() as tmpdir:
            pq_path = str(Path(tmpdir) / "ev.parquet")
            con = duckdb.connect()
            con.register("df", df)
            con.sql("SELECT * FROM df").write_parquet(pq_path)
            con.close()

            facts = [
                {
                    "id": "f1",
                    "label": "Total EV registrations",
                    "value": 2800000,
                    "unit": "count",
                    "source_ids": ["kaggle:owner/india-ev"],
                    "method": "SUM(registrations)",
                    "verify_sql": "SELECT SUM(registrations) FROM ev",
                },
                {
                    "id": "f2",
                    "label": "Peak share",
                    "value": 0.18,
                    "unit": "%",
                    "source_ids": ["kaggle:owner/india-ev"],
                    "method": "MAX(share)",
                    "verify_sql": "SELECT MAX(share) FROM ev",
                },
            ]
            charts = [
                {
                    "id": "c1",
                    "type": "kpi",
                    "title": "Total EVs",
                    "x": [],
                    "series": [{"name": "EVs", "values": [2800000]}],
                    "source_ids": ["kaggle:owner/india-ev"],
                },
                {
                    "id": "c2",
                    "type": "scatter",
                    "title": "Growth",
                    "x": [],
                    "series": [],
                    "points": [{"x": 1, "y": 2}],
                    "source_ids": ["kaggle:owner/india-ev"],
                },
            ]
            ok, errors = validate_facts_payload(
                facts,
                allowed_source_ids={"kaggle:owner/india-ev"},
                charts=charts,
                local_parquets={"ev": pq_path},
            )
            self.assertTrue(ok, errors)

            # Small-ratio error (0.95 vs 0.18) must be rejected by tightened tolerance floor.
            bad_small_ratio = [facts[0], {**facts[1], "value": 0.95}]
            ok_ratio, _ = validate_facts_payload(
                bad_small_ratio,
                allowed_source_ids={"kaggle:owner/india-ev"},
                local_parquets={"ev": pq_path},
            )
            self.assertFalse(ok_ratio)

            # Unverified local facts (zero verify_sql) must be rejected when local_parquets exist.
            unverified = [{k: v for k, v in facts[0].items() if k != "verify_sql"}]
            ok_unv, _ = validate_facts_payload(
                unverified,
                allowed_source_ids={"kaggle:owner/india-ev"},
                local_parquets={"ev": pq_path},
            )
            self.assertFalse(ok_unv)

            # Unknown chart source_id must be rejected.
            bad_chart = [{**charts[0], "source_ids": ["unknown_src"]}]
            ok_chart, _ = validate_facts_payload(
                facts,
                allowed_source_ids={"kaggle:owner/india-ev"},
                charts=bad_chart,
                local_parquets={"ev": pq_path},
            )
            self.assertFalse(ok_chart)

    def test_storyboard_no_digits_including_title_hook_cta(self):
        facts = [{"id": "f1", "value": 600000, "unit": "INR"}]
        valid_sb = {
            "title": "How savings grow to {f1}",
            "hook": "Does steady investing reach {f1}?",
            "cta": "Check every official source below.",
            "scenes": [
                {"id": i, "narration": "Total reached {f1}.", "on_screen_text": "Reached {f1}"}
                for i in range(1, 6)
            ],
        }
        ok, errors = validate_storyboard_placeholders(valid_sb, facts)
        self.assertTrue(ok, errors)

        bad_sb = {**valid_sb, "title": "Top 5 funds reaching {f1}"}
        evt = check(bad_sb, facts)
        self.assertTrue(str(evt.output).startswith("Fix:"))

    def test_compact_number_formatting_and_canonical_display_value(self):
        self.assertEqual(format_fact_value(5000000, "INR"), "₹50 lakh")
        self.assertEqual(format_fact_value(23000000, "INR"), "₹2.3 Cr")
        self.assertEqual(format_fact_value(1234567, "INR"), "₹12.35 lakh")
        self.assertEqual(format_fact_value(45000, "INR"), "₹45,000")
        self.assertEqual(format_fact_value(5000000, "USD"), "$5M")
        self.assertEqual(format_fact_value(1200000000, "USD"), "$1.2B")
        self.assertEqual(format_fact_value(14.26, "%"), "14.3%")
        self.assertEqual(format_fact_value(36, "months"), "36")
        self.assertEqual(format_fact_value(10.5, "years"), "10.5")
        facts = enrich_facts_display(
            [{"id": "f1", "value": 5000000, "unit": "INR"}, {"id": "f2", "value": 23000000, "unit": "INR"}]
        )
        self.assertEqual(facts[0]["display_value"], "₹50 lakh")
        self.assertEqual(fill("From {f1} to {f2}.", facts), "From ₹50 lakh to ₹2.3 Cr.")

    def test_fallback_render_helpers_and_indic_font_map(self):
        self.assertIn("NotoSansDevanagari-Bold.ttf", fallback_render._SCRIPT_FONT_STEMS["hi"])
        self.assertIn("NotoSansTamil-Bold.ttf", fallback_render._SCRIPT_FONT_STEMS["ta"])
        facts = [{"id": "f1", "value": 5000000, "unit": "INR", "display_value": "₹50 lakh"}]
        self.assertEqual(fallback_render.fill_text("कुल राशि {f1}", facts), "कुल राशि ₹50 lakh")

        pcm = b"\x00\x01" * 16000
        wav_bytes = pcm_to_wav(pcm, sample_rate=16000, channels=1)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wav_path = tmp / "voice_1.wav"
            wav_path.write_bytes(wav_bytes)
            self.assertAlmostEqual(fallback_render.read_wav_duration(wav_path) or 0.0, 1.0, places=3)

            if PILImage is not None:
                sample_img = tmp / "img_1.png"
                PILImage.new("RGB", (400, 300), (66, 133, 244)).save(sample_img)
                out_card = tmp / "card_hi.png"
                fallback_render.render_scene_card(
                    width=1080,
                    height=1920,
                    title="निवेश की वृद्धि ₹50 lakh",
                    body="मुद्रास्फीति की तुलना में वास्तविक रिटर्न का विश्लेषण।",
                    sources_line="amfi_nav, mospi_cpi",
                    disclaimer="Educational explainer using public data.",
                    accent=fallback_render.GOOGLE_BLUE,
                    output_path=out_card,
                    language="hi-IN",
                    scene_image_path=sample_img,
                )
                self.assertTrue(out_card.exists())

    def test_fastapi_security_headers_range_streaming_and_rate_limit(self):
        import main

        payload_bytes = b"0123456789ABCDEF" * 64  # 1024 bytes

        class FakeBlob:
            def __init__(self, exists: bool, data: bytes = b""):
                self._exists = exists
                self._data = data
                self.size = len(data)

            def exists(self) -> bool:
                return self._exists

            def reload(self):
                if not self._exists:
                    raise NotFound("missing")

            def download_as_bytes(self, start: int = 0, end: int | None = None) -> bytes:
                if not self._exists:
                    raise NotFound("missing")
                return self._data[start : (end + 1 if end is not None else None)]

            def open(self, mode: str = "rb"):
                return io.BytesIO(self._data)

        class FakeBucket:
            def blob(self, path: str):
                if path == "runs/run_abc/manifest.json":
                    return FakeBlob(True, b'{"plan": {"language": "en-IN"}, "facts": [], "storyboard": {"scenes": []}}')
                if path in (
                    "runs/run_abc/langs/hi-IN/out/reel_9x16.mp4",
                    "runs/run_abc/langs/hi-IN/out/explainer_16x9.mp4",
                ):
                    return FakeBlob(True, b"HINDI_VIDEO_BYTES")
                if path == "runs/run_abc/out/reel_9x16.mp4":
                    return FakeBlob(True, payload_bytes)
                return FakeBlob(False)

        fake_storage = MagicMock()
        fake_storage.bucket.return_value = FakeBucket()

        main._rate_buckets.clear()
        with patch.dict(os.environ, {"OUTPUT_BUCKET": "test-out", "RATE_LIMIT_RPM": "2"}), patch(
            "main.get_storage_client", return_value=fake_storage
        ):
            client = TestClient(main.app)

            health_resp = client.get("/api/health")
            self.assertEqual(health_resp.status_code, 200)
            self.assertEqual(health_resp.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(health_resp.headers["X-Frame-Options"], "DENY")
            self.assertIn("script-src 'self' https://cdn.jsdelivr.net", health_resp.headers["Content-Security-Policy"])

            # Range request (206 Partial Content)
            range_resp = client.get("/api/media/run_abc/reel_9x16.mp4", headers={"Range": "bytes=0-15"})
            self.assertEqual(range_resp.status_code, 206)
            self.assertEqual(range_resp.content, b"0123456789ABCDEF")
            self.assertEqual(range_resp.headers["Content-Range"], "bytes 0-15/1024")

            # Language-scoped non-destructive media lookup
            hi_resp = client.get("/api/media/run_abc/reel_9x16.mp4?lang=hi-IN&download=1")
            self.assertEqual(hi_resp.status_code, 200)
            self.assertEqual(hi_resp.content, b"HINDI_VIDEO_BYTES")
            self.assertIn("attachment;", hi_resp.headers["Content-Disposition"])

            # Invalid range -> 416
            bad_range = client.get("/api/media/run_abc/reel_9x16.mp4", headers={"Range": "bytes=5000-6000"})
            self.assertEqual(bad_range.status_code, 416)

            # Cached re-narration fast-path + rate limiting on expensive POSTs -> 429 on 3rd request within 60s
            r1 = client.post("/api/runs/run_abc/renarrate", json={"language": "hi-IN"})
            r2 = client.post("/api/runs/run_abc/renarrate", json={"language": "hi-IN"})
            r3 = client.post("/api/runs/run_abc/renarrate", json={"language": "hi-IN"})
            self.assertEqual(r1.status_code, 200)
            self.assertTrue(r1.json()["cached"])
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)

            # /api/languages returns full Gemini TTS language and voice tables
            langs_resp = client.get("/api/languages")
            self.assertEqual(langs_resp.status_code, 200)
            langs_data = langs_resp.json()
            self.assertTrue(len(langs_data["languages"]) >= 130)
            for item in langs_data["languages"]:
                self.assertTrue(item.get("code"))
                self.assertTrue(item.get("label"))
            en_in = next(item for item in langs_data["languages"] if item["code"] == "en-IN")
            self.assertNotEqual(en_in["label"], "EN-IN")
            self.assertEqual(len(langs_data["voices"]), 30)

            # Missing run returns {"stages": {}} (200) instead of 404
            with patch("main.get_run", return_value=None):
                missing_resp = client.get("/api/runs/nonexistent_run_123")
                self.assertEqual(missing_resp.status_code, 200)
                self.assertEqual(missing_resp.json(), {"stages": {}})

    def test_ingest_cancelled_records_failed_stage_and_personalisation_state(self):
        # Verify personalisation state injection in planner and storyboard
        ctx = MagicMock()
        ctx.state = {
            "user:lang": "ta-IN",
            "user:audience": "students",
            "user:tone": "conversational and friendly",
            "user:voice": "Puck",
            "plan": {"question": "How did inflation move?"},
            "facts_public": [{"id": "f1", "label": "CPI", "unit": "index"}],
        }
        self.assertIn("ta-IN", planner.instruction(ctx))
        sb_prompt = storyboard.instruction(ctx)
        self.assertIn("ta-IN", sb_prompt)
        self.assertIn("students", sb_prompt)
        self.assertIn("conversational and friendly", sb_prompt)

        # Verify CancelledError (BaseException) inside ingest marks stage 'failed'
        recorded_stages: list[tuple[str, str, str]] = []

        def _fake_set_stage(run_id, stage, status, detail=None):
            recorded_stages.append((run_id, stage, status))

        async def _cancel_to_thread(*_args, **_kwargs):
            raise asyncio.CancelledError("simulated NodeTimeoutError cancel")

        self.assertEqual(ingest.timeout, 900.0)
        self.assertEqual(ingest.retry_config.max_attempts, 1)
        self.assertEqual(producer.timeout, 1200.0)
        self.assertEqual(producer.retry_config.max_attempts, 1)
        self.assertEqual(render.timeout, 1800.0)
        self.assertEqual(render.retry_config.max_attempts, 1)

        async def _drive_ingest():
            fake_ctx = MagicMock()
            fake_ctx.session.id = "timeout_run_1"
            with patch("datareel.ingest.set_stage", side_effect=_fake_set_stage), patch(
                "datareel.ingest.set_run_data"
            ), patch("datareel.ingest.asyncio.to_thread", side_effect=_cancel_to_thread):
                async for _ in ingest._unwrapped_func(fake_ctx, {"question": "test"}, {"sources": []}):
                    pass

        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(_drive_ingest())
        self.assertIn(("timeout_run_1", "ingest", "failed"), recorded_stages)

    def test_sse_keepalive_middleware_emits_comment_frames(self):
        import main

        real_sleep = asyncio.sleep

        async def _fast_sleep(_delay: float):
            await real_sleep(0.01)

        async def _fake_sse_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
            await real_sleep(0.035)
            await send({"type": "http.response.body", "body": b'data: {"ok": true}\n\n', "more_body": False})

        sent_messages: list[dict] = []

        async def _record_send(msg):
            sent_messages.append(msg)

        async def _drive_keepalive():
            mw = main.SseKeepalive(_fake_sse_app)
            with patch("main.asyncio.sleep", side_effect=_fast_sleep):
                await mw({"type": "http", "path": "/run_sse"}, None, _record_send)

        asyncio.run(_drive_keepalive())
        bodies = [m.get("body", b"") for m in sent_messages if m["type"] == "http.response.body"]
        self.assertIn(b": keepalive\n\n", bodies)
        self.assertEqual(bodies[-1], b'data: {"ok": true}\n\n')

    def test_ten_year_window_is_preserved_not_shrunk_to_five_years(self):
        ref_now = pd.Timestamp("2026-11-15", tz="UTC")
        explicit = resolve_plan_period(
            {"question": "10 year SIP", "period_start": "2016-01", "period_end": "2025-12"},
            now_utc=ref_now,
        )
        self.assertEqual(explicit["period_start"], "2016-01")
        self.assertEqual(explicit["period_end"], "2025-12")

        relative_10y = resolve_plan_period(
            {"question": "10 year SIP", "time_range": "last 10 years", "period_start": None, "period_end": None},
            now_utc=ref_now,
        )
        self.assertEqual(relative_10y["period_start"], "2016-11")
        self.assertEqual(relative_10y["period_end"], "2026-11")

        word_decade = resolve_plan_period(
            {"question": "Decade SIP", "time_range": "ten years", "period_start": None, "period_end": None},
            now_utc=ref_now,
        )
        self.assertEqual(word_decade["period_start"], "2016-11")
        self.assertEqual(word_decade["period_end"], "2026-11")

        # Five-year fallback applies ONLY when period_start, period_end, and time_range are all empty.
        no_window = resolve_plan_period({"question": "Compare funds", "time_range": None}, now_utc=ref_now)
        self.assertEqual(no_window["period_start"], "2021-11")
        self.assertEqual(no_window["period_end"], "2026-11")


if __name__ == "__main__":
    unittest.main()
