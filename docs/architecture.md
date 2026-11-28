# DataReel Architecture

## System Overview

```mermaid
flowchart LR
  U[User question<br/>+ Indian languages] --> UI[Cloud Run: FastAPI + ADK API<br/>Material 3 UI]
  UI -->|/run_sse| WF{{ADK 2.x Workflow}}

  subgraph WF_NODES[Graph workflow nodes]
    P[planner<br/>BuiltInPlanner + thinking] --> D[discover<br/>Google Search + Kaggle MCP<br/>+ Hugging Face + BigQuery]
    D --> I[ingest<br/>Official + Kaggle + HF<br/>→ BigQuery / DuckDB → sandbox]
    I --> A[analyst<br/>BuiltInPlanner + BigQueryToolset<br/>+ AgentEngineSandboxCodeExecutor]
    A --> V{validate<br/>re-run checks}
    V -- FIX --> A
    V -- OK --> S[storyboard<br/>gemini-4-carbon + thinking<br/>placeholders only]
    S --> C{check<br/>no digits anywhere}
    C -- FIX --> S
    C -- OK --> PR[producer<br/>TTS WAV · Nano Banana · Lyria · Omni]
    PR --> R[render<br/>trigger Cloud Run Job]
  end

  WF --- WF_NODES
  D -.-> KG[(Kaggle MCP)]
  D -.-> HF[(Hugging Face API)]
  D -.-> GS[(Google Search)]
  I -.-> OFF[(Official Portals<br/>data.gov.in · MoSPI · RBI · AMFI · SEBI)]
  I -.-> BQ[(Google BigQuery)]
  A -.-> BQ
  A -.-> SB[[Agent Runtime<br/>Code Execution sandbox]]
  R --> JOB[[Cloud Run Job: Remotion<br/>fallback: Marp / ffmpeg]]
  JOB --> GCS[(Cloud Storage<br/>artifacts + outputs)]
  WF -.-> ART[(GcsArtifactService)]
  WF -.-> SES[(Agent Runtime sessions<br/>agentengine://)]
  WF -.-> FS[(Firestore runs/run_id)]
  SM[(Secret Manager<br/>KAGGLE_API_TOKEN)] -.-> UI
```

## Trust Model

LLM agents plan, discover datasets, and write prose. They never produce figures. All numbers come from BigQuery SQL or Python executed inside the **Agent Runtime sandbox** (which has no secrets and no GCS credentials). The analyst writes `facts.json` (values, units, source IDs, methods, and DuckDB verification expressions) and `charts.json`. The `validate` node independently re-runs the verification queries against ingested parquet files outside the sandbox and rejects mismatches. The storyboard only receives `facts_public` (IDs, labels, units) and may only use `{fN}` placeholders; `check` rejects any digit in `title`, `hook`, `cta`, `narration`, or `on_screen_text`. The producer and renderer substitute formatted values (`en_IN`) at the end.

All Gemini models authenticate via Vertex AI (`GOOGLE_GENAI_USE_ENTERPRISE=true`) using the Cloud Run service account (ADC)—no Gemini API key is required.
