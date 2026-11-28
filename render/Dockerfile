FROM node:22-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    ffmpeg \
    python3 \
    python3-pil \
    fonts-inter \
    fonts-noto-core \
    fonts-noto-extra \
    fonts-noto-cjk \
    fonts-dejavu-core \
    curl \
    ca-certificates \
    gnupg \
    && rm -rf /var/lib/apt/lists/*

# Install Google Cloud CLI for gcloud storage cp
RUN curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" > /etc/apt/sources.list.d/google-cloud-sdk.list \
    && apt-get update && apt-get install -y --no-install-recommends google-cloud-cli \
    && rm -rf /var/lib/apt/lists/*

ENV PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    CHROME_PATH=/usr/bin/chromium \
    REMOTION_CHROME_EXECUTABLE=/usr/bin/chromium \
    CHROME_NO_SANDBOX=true

WORKDIR /app

COPY package.json package-lock.json tsconfig.json ./
RUN npm ci --no-audit --no-fund

COPY remotion/ ./remotion/
RUN npx remotion bundle remotion/index.ts --out-dir /app/bundle

COPY marp/ ./marp/
COPY fallback_render.py run.sh ./
RUN chmod +x /app/run.sh \
    && mkdir -p /work /app/public /app/bundle/public \
    && useradd --create-home --uid 10001 renderuser \
    && chown -R renderuser:renderuser /app /work

USER renderuser

ENTRYPOINT ["/app/run.sh"]
