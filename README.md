# DataReel

Ask a data question. **DataReel** discovers official Indian public data first (`data.gov.in`, MoSPI, RBI, AMFI, SEBI), augments it with relevant **Kaggle** and **Hugging Face** datasets, stages large tables in **Google BigQuery**, analyses them in an isolated Code Execution sandbox, and returns a cited **9:16 reel**, a **16:9 explainer**, and a **slide deck** (PPTX & PDF), narrated in Indian languages and every language supported by Gemini TTS.

> **The model never types a number.** Every figure is computed in BigQuery or Python inside the sandbox, independently verified outside the sandbox, and substituted from `facts.json` at render time.

## Live Demo

- **Public Cloud Run URL:** https://datareel-863534066812.us-central1.run.app

## Personalise

Tailor every explainer by **audience** (preset or custom free text), **tone** (preset or custom free text), **voice** (all 30 Gemini TTS studio voices), and **language**—supporting Indian languages and every language supported by Gemini TTS via `/api/languages`, passed into the workflow through ADK `user:*` session state.

## Architecture

![DataReel Architecture](docs/architecture.png)

See [docs/architecture.md](docs/architecture.md) for the Mermaid source and trust model.

1. **Plan (`gemini-4-hydrogen` + `BuiltInPlanner` thinking mode)**: Produces a generic `Plan` (metrics, time range, geography, candidate sources, language).
2. **Discover (`gemini-4-hydrogen`)**: Searches official Indian portals via Google Search, discovers relevant BigQuery public tables, and ranks Kaggle (MCP) and Hugging Face datasets with publisher, URL, and licence metadata.
3. **Ingest (Python + DuckDB + BigQuery)**: Fetches relevant official, Kaggle, and Hugging Face datasets, stages large tables into BigQuery, and uploads compact parquet/CSV files into a per-session Agent Runtime sandbox.
4. **Analyse (`gemini-4-neon` + `BuiltInPlanner` + `BigQueryToolset` + `run_sandbox_python`)**: Queries large datasets in BigQuery via `BigQueryToolset` and executes Python via the `run_sandbox_python` tool against an isolated Agent Runtime sandbox (`agentplatform` sandboxes API) to emit `facts.json` and `charts.json`.
5. **Validate**: Re-runs verification checks against the ingested data outside the sandbox, verifies provenance and chart integrity, and strips values into `facts_public`.
6. **Storyboard (`gemini-4-carbon` + `BuiltInPlanner` thinking mode) + Check**: Writes 5–7 scenes adapted to the chosen audience, tone, and language using `{fN}` placeholders only; `check` rejects any digit in `title`, `hook`, `cta`, `narration`, or `on_screen_text`.
7. **Produce (Gemini Interactions API)**: Synthesizes voiceovers in the selected Gemini TTS voice and style into measured WAV files, generates Nano Banana scene art, and creates title-tailored Lyria music and optional Omni B-roll.
8. **Render (Cloud Run Job)**: Renders 9:16 Reel and 16:9 Explainer with Remotion (with Pillow + ffmpeg fallback) and builds Marp PPTX/PDF decks. Re-narrating reuses the existing storyboard and verified facts without re-running discovery or analysis.

## Local Run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
gcloud auth application-default login
cp .env.example .env
# Fill GOOGLE_CLOUD_PROJECT, AGENT_ENGINE, ARTIFACT_BUCKET, OUTPUT_BUCKET
.venv/bin/python main.py
```

## Deploy to Google Cloud

```bash
gcloud auth login
gcloud auth application-default login
export PROJECT_ID=<your-gcp-project>
export REGION=us-central1
bash scripts/setup_gcp.sh
```

`scripts/setup_gcp.sh` stores `GOOGLE_API_KEY`, `KAGGLE_API_TOKEN`, and `HF_TOKEN` as Google Cloud Secret Manager secrets and mounts them into the Cloud Run service alongside ADC permissions for BigQuery, Cloud Storage, Firestore, Agent Runtime sandboxes, and Cloud Run Jobs.

## Disclaimer

Educational explainer using public data. Not investment advice. Past returns do not guarantee future returns.

## Licence

Apache-2.0 — see [LICENSE](LICENSE).
