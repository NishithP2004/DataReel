#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${PROJECT_ID:-}" ]]; then
  echo "Set PROJECT_ID first, e.g.: export PROJECT_ID=my-gcp-project" >&2
  exit 1
fi

REGION="${REGION:-us-central1}"
RETENTION_DAYS="${BUCKET_RETENTION_DAYS:-30}"
gcloud config set project "${PROJECT_ID}"
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)' 2>/dev/null || true)"

echo "==> 1. Enabling required Google Cloud APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  aiplatform.googleapis.com \
  bigquery.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  storage.googleapis.com \
  generativelanguage.googleapis.com \
  iam.googleapis.com || echo "INFO: Some APIs may already be pre-enabled."

echo "==> 2. Creating GCS buckets with ${RETENTION_DAYS}-day lifecycle cleanup..."
LIFECYCLE_FILE="$(mktemp)"
trap 'rm -f "${LIFECYCLE_FILE}"' EXIT
cat > "${LIFECYCLE_FILE}" <<EOF
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {"age": ${RETENTION_DAYS}}
    }
  ]
}
EOF

for BUCKET in "gs://${PROJECT_ID}-datareel-artifacts" "gs://${PROJECT_ID}-datareel-out"; do
  if gcloud storage buckets describe "${BUCKET}" >/dev/null 2>&1; then
    echo "INFO: Bucket ${BUCKET} already exists."
  else
    gcloud storage buckets create "${BUCKET}" --location="${REGION}" --uniform-bucket-level-access
  fi
  gcloud storage buckets update "${BUCKET}" --lifecycle-file="${LIFECYCLE_FILE}" >/dev/null || true
done

echo "==> 3. Creating Firestore database (Native mode)..."
if gcloud firestore databases describe --database="(default)" >/dev/null 2>&1; then
  echo "INFO: Firestore (default) database already exists, skipping."
else
  gcloud firestore databases create --location="${REGION}"
fi

echo "==> 4. Configuring runtime service account..."
SA_FLAG=()
if gcloud iam service-accounts create datareel-sa --display-name="DataReel runtime" 2>/dev/null || \
   gcloud iam service-accounts describe "datareel-sa@${PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1; then
  SA="datareel-sa@${PROJECT_ID}.iam.gserviceaccount.com"
  IAM_OK=true
  for ROLE in \
    roles/aiplatform.user \
    roles/bigquery.dataEditor \
    roles/bigquery.jobUser \
    roles/datastore.user \
    roles/secretmanager.secretAccessor \
    roles/run.developer \
    roles/iam.serviceAccountUser \
    roles/logging.logWriter; do
    if ! gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
      --member="serviceAccount:${SA}" \
      --role="${ROLE}" >/dev/null 2>&1; then
      IAM_OK=false
      break
    fi
  done

  if [[ "${IAM_OK}" == "true" ]]; then
    gcloud storage buckets add-iam-policy-binding "gs://${PROJECT_ID}-datareel-artifacts" \
      --member="serviceAccount:${SA}" --role="roles/storage.objectAdmin" >/dev/null || true
    gcloud storage buckets add-iam-policy-binding "gs://${PROJECT_ID}-datareel-out" \
      --member="serviceAccount:${SA}" --role="roles/storage.objectAdmin" >/dev/null || true
    SA_FLAG=(--service-account="${SA}")
  else
    echo "INFO: Using default Compute Engine service account."
  fi
fi

if [[ -n "${PROJECT_NUMBER}" ]]; then
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
    --role="roles/cloudbuild.builds.builder" >/dev/null 2>&1 || true
fi

echo "==> 5. Configuring secrets in Secret Manager..."
SECRET_BINDINGS=()
VERTEX_ENV="GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_GENAI_USE_ENTERPRISE=true,"

if gcloud secrets describe GOOGLE_API_KEY >/dev/null 2>&1; then
  echo "INFO: Secret GOOGLE_API_KEY already exists, mounting it."
  SECRET_BINDINGS+=("GOOGLE_API_KEY=GOOGLE_API_KEY:latest")
  VERTEX_ENV=""
else
  read -rs -p "Optional Gemini API key (press Enter to use Vertex AI ADC instead): " KEY_VAL
  echo ""
  if [[ -n "${KEY_VAL}" ]]; then
    printf %s "${KEY_VAL}" | gcloud secrets create GOOGLE_API_KEY --data-file=-
    SECRET_BINDINGS+=("GOOGLE_API_KEY=GOOGLE_API_KEY:latest")
    VERTEX_ENV=""
  fi
  unset KEY_VAL
fi

if gcloud secrets describe KAGGLE_API_TOKEN >/dev/null 2>&1; then
  echo "INFO: Secret KAGGLE_API_TOKEN already exists, skipping creation."
  SECRET_BINDINGS+=("KAGGLE_API_TOKEN=KAGGLE_API_TOKEN:latest")
else
  read -rs -p "Kaggle API token (KGAT_..., press Enter to skip): " KEY_VAL
  echo ""
  if [[ -n "${KEY_VAL}" ]]; then
    printf %s "${KEY_VAL}" | gcloud secrets create KAGGLE_API_TOKEN --data-file=-
    SECRET_BINDINGS+=("KAGGLE_API_TOKEN=KAGGLE_API_TOKEN:latest")
  fi
  unset KEY_VAL
fi

if gcloud secrets describe HF_TOKEN >/dev/null 2>&1; then
  echo "INFO: Secret HF_TOKEN already exists, skipping creation."
  SECRET_BINDINGS+=("HF_TOKEN=HF_TOKEN:latest")
else
  read -rs -p "Optional Hugging Face token (hf_..., press Enter to skip): " KEY_VAL
  echo ""
  if [[ -n "${KEY_VAL}" ]]; then
    printf %s "${KEY_VAL}" | gcloud secrets create HF_TOKEN --data-file=-
    SECRET_BINDINGS+=("HF_TOKEN=HF_TOKEN:latest")
  fi
  unset KEY_VAL
fi

RUNTIME_SA="${SA:-}"
if [[ ${#SA_FLAG[@]} -eq 0 && -n "${PROJECT_NUMBER}" ]]; then
  RUNTIME_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
fi
if [[ -n "${RUNTIME_SA}" ]]; then
  for SECRET_NAME in GOOGLE_API_KEY KAGGLE_API_TOKEN HF_TOKEN; do
    if gcloud secrets describe "${SECRET_NAME}" >/dev/null 2>&1; then
      gcloud secrets add-iam-policy-binding "${SECRET_NAME}" \
        --member="serviceAccount:${RUNTIME_SA}" \
        --role="roles/secretmanager.secretAccessor" >/dev/null || true
    fi
  done
fi

SECRET_ARGS=()
if [[ ${#SECRET_BINDINGS[@]} -gt 0 ]]; then
  IFS=, eval 'JOINED_SECRETS="${SECRET_BINDINGS[*]}"'
  SECRET_ARGS=(--set-secrets="${JOINED_SECRETS}")
fi

echo "==> 6. Creating Agent Runtime instance..."
if [[ -n "${AGENT_ENGINE:-}" ]]; then
  echo "INFO: Reusing existing AGENT_ENGINE=${AGENT_ENGINE}"
else
  PYTHON_BIN=".venv/bin/python"
  if [[ ! -x "${PYTHON_BIN}" ]]; then
    PYTHON_BIN="python3"
  fi
  AGENT_ENGINE="$(PROJECT_ID="${PROJECT_ID}" REGION="${REGION}" "${PYTHON_BIN}" scripts/create_agent_engine.py)"
  echo "AGENT_ENGINE=${AGENT_ENGINE}"
fi

echo "==> 7. Deploying Cloud Run render job (datareel-render)..."
gcloud run jobs deploy datareel-render \
  --source ./render \
  --region="${REGION}" \
  ${SA_FLAG[@]+"${SA_FLAG[@]}"} \
  --memory=8Gi \
  --cpu=8 \
  --task-timeout=1800 \
  --max-retries=1 \
  --set-env-vars="OUTPUT_BUCKET=${PROJECT_ID}-datareel-out,REMOTION_CONCURRENCY=8"

echo "==> 8. Deploying Cloud Run web service (datareel)..."
gcloud run deploy datareel \
  --source . \
  --region="${REGION}" \
  ${SA_FLAG[@]+"${SA_FLAG[@]}"} \
  --allow-unauthenticated \
  --memory=4Gi \
  --cpu=2 \
  --no-cpu-throttling \
  --min-instances=1 \
  --max-instances=1 \
  --concurrency=10 \
  --timeout=3600 \
  ${SECRET_ARGS[@]+"${SECRET_ARGS[@]}"} \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},${VERTEX_ENV}AGENT_ENGINE_LOCATION=${REGION},AGENT_ENGINE=${AGENT_ENGINE},ARTIFACT_BUCKET=${PROJECT_ID}-datareel-artifacts,OUTPUT_BUCKET=${PROJECT_ID}-datareel-out,RENDER_JOB=datareel-render,BIGQUERY_DATASET=datareel_runs,BIGQUERY_LOCATION=US,RATE_LIMIT_RPM=10"

SERVICE_URL="$(gcloud run services describe datareel --region="${REGION}" --format='value(status.url)' 2>/dev/null || true)"
if [[ -n "${SERVICE_URL}" ]]; then
  gcloud run services update datareel \
    --region="${REGION}" \
    --update-env-vars="ALLOWED_ORIGINS=${SERVICE_URL}" >/dev/null || true
  echo "Deployment complete! Public URL: ${SERVICE_URL}"
else
  echo "Deployment complete!"
fi
