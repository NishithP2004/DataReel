#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${RUN_ID:-}" || -z "${OUTPUT_BUCKET:-}" ]]; then
  echo "RUN_ID and OUTPUT_BUCKET must be set." >&2
  exit 1
fi

if [[ ! "$RUN_ID" =~ ^[a-zA-Z0-9_-]+$ ]]; then
  echo "Invalid RUN_ID format." >&2
  exit 1
fi

LANG_SUBPATH=""
if [[ -n "${LANG_TAG:-}" ]]; then
  if [[ ! "$LANG_TAG" =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "Invalid LANG_TAG format." >&2
    exit 1
  fi
  LANG_SUBPATH="${LANG_TAG}"
fi

WORK_DIR="/work/${RUN_ID}${LANG_SUBPATH:+_${LANG_SUBPATH}}"
OUT_DIR="${WORK_DIR}/out"
mkdir -p "${OUT_DIR}"

# Download base run assets (manifest, charts, images, music, broll, base voices)
for EXT in json wav png mp3 mp4; do
  gcloud storage cp "gs://${OUTPUT_BUCKET}/runs/${RUN_ID}/*.${EXT}" "${WORK_DIR}/" 2>/dev/null || true
done

# Overlay language-specific manifest and voiceovers when re-narrating
if [[ -n "${LANG_SUBPATH}" ]]; then
  gcloud storage cp "gs://${OUTPUT_BUCKET}/runs/${RUN_ID}/langs/${LANG_SUBPATH}/*" "${WORK_DIR}/"
fi

# Copy media assets into Remotion's public directory (both pre-bundled and source fallback)
mkdir -p /app/public /app/bundle/public
rm -f /app/public/* /app/bundle/public/* 2>/dev/null || true
for TARGET_PUB in /app/public /app/bundle/public; do
  cp -f "${WORK_DIR}"/*.wav "${WORK_DIR}"/*.png "${WORK_DIR}"/*.mp3 "${WORK_DIR}"/*.mp4 "${TARGET_PUB}/" 2>/dev/null || true
done

cd /app

SERVE_TARGET="remotion/index.ts"
if [[ -d "/app/bundle" && -f "/app/bundle/index.html" ]]; then
  SERVE_TARGET="/app/bundle"
fi

CONCURRENCY="${REMOTION_CONCURRENCY:-4}"

# Render 9:16 Reel (with Python Pillow + ffmpeg fallback if Chromium/Remotion fails)
if ! npx remotion render "${SERVE_TARGET}" Reel "${OUT_DIR}/reel_9x16.mp4" \
  --props="${WORK_DIR}/manifest.json" \
  --concurrency="${CONCURRENCY}" \
  --browser-executable="${REMOTION_CHROME_EXECUTABLE:-/usr/bin/chromium}"; then
  echo "Remotion Reel render failed; invoking Pillow + ffmpeg fallback." >&2
  python3 /app/fallback_render.py "${WORK_DIR}" "${OUT_DIR}/reel_9x16.mp4" --format reel
fi

# Render 16:9 Explainer (with fallback)
if ! npx remotion render "${SERVE_TARGET}" Explainer "${OUT_DIR}/explainer_16x9.mp4" \
  --props="${WORK_DIR}/manifest.json" \
  --concurrency="${CONCURRENCY}" \
  --browser-executable="${REMOTION_CHROME_EXECUTABLE:-/usr/bin/chromium}"; then
  echo "Remotion Explainer render failed; invoking Pillow + ffmpeg fallback." >&2
  python3 /app/fallback_render.py "${WORK_DIR}" "${OUT_DIR}/explainer_16x9.mp4" --format explainer
fi

# Build Marp slide deck (PPTX + PDF) with embedded chart SVGs and scene images
node /app/marp/build.js "${WORK_DIR}/manifest.json" > "${WORK_DIR}/deck.md"
if ! CHROME_NO_SANDBOX=true npx @marp-team/marp-cli "${WORK_DIR}/deck.md" --no-stdin --pptx -o "${OUT_DIR}/slides.pptx" --allow-local-files; then
  echo "WARNING: Marp PPTX export failed for ${RUN_ID}." >&2
fi
if ! CHROME_NO_SANDBOX=true npx @marp-team/marp-cli "${WORK_DIR}/deck.md" --no-stdin --pdf -o "${OUT_DIR}/slides.pdf" --allow-local-files; then
  echo "WARNING: Marp PDF export failed for ${RUN_ID}." >&2
fi

if [[ -n "${LANG_SUBPATH}" ]]; then
  gcloud storage cp -r "${OUT_DIR}" "gs://${OUTPUT_BUCKET}/runs/${RUN_ID}/langs/${LANG_SUBPATH}/"
else
  gcloud storage cp -r "${OUT_DIR}" "gs://${OUTPUT_BUCKET}/runs/${RUN_ID}/"
fi

echo "Render job completed for ${RUN_ID}${LANG_SUBPATH:+ (${LANG_SUBPATH})}."
