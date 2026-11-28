const APP_NAME = "datareel";
const USER_ID = "web-visitor";
const STAGES = [
  "plan",
  "discover",
  "ingest",
  "analyse",
  "validate",
  "storyboard",
  "produce",
  "render",
];

const ALLOWED_MD_ELEMENTS = [
  "p",
  "b",
  "i",
  "strong",
  "em",
  "code",
  "pre",
  "ul",
  "ol",
  "li",
  "blockquote",
  "a",
  "h1",
  "h2",
  "h3",
  "h4",
  "br",
  "hr",
  "table",
  "thead",
  "tbody",
  "tr",
  "th",
  "td",
];
const ALLOWED_MD_ATTRS = ["href", "class", "rel", "target"];

const form = document.getElementById("question-form");
const questionInput = document.getElementById("question-input");
const questionError = document.getElementById("question-error");
const languageSelect = document.getElementById("language-select");
const voiceSelect = document.getElementById("voice-select");
const audienceSelect = document.getElementById("audience-select");
const audienceCustom = document.getElementById("audience-custom");
const toneSelect = document.getElementById("tone-select");
const toneCustom = document.getElementById("tone-custom");
const runBtn = document.getElementById("run-btn");
const statusText = document.getElementById("run-status-text");
const progressBar = document.getElementById("stage-progress");
const liveSourcesEl = document.getElementById("live-sources");
const resultsSection = document.getElementById("results-section");
const factsGrid = document.getElementById("facts-grid");
const liveTranscript = document.getElementById("live-transcript");

const openSourcesBtn = document.getElementById("open-sources-btn");
const openSourcesInlineBtn = document.getElementById("open-sources-inline-btn");
const sourcesDrawer = document.getElementById("sources-drawer");
const drawerFactsList = document.getElementById("drawer-facts-list");
const drawerSourcesList = document.getElementById("drawer-sources-list");

const renarrateSelect = document.getElementById("renarrate-language");
const renarrateBtn = document.getElementById("renarrate-btn");

const reelVideo = document.getElementById("reel-video");
const reelDownload = document.getElementById("reel-download");
const explainerVideo = document.getElementById("explainer-video");
const explainerDownload = document.getElementById("explainer-download");
const slidesPdfLink = document.getElementById("slides-pdf-link");
const slidesPdfDownload = document.getElementById("slides-pdf-download");
const slidesPptxLink = document.getElementById("slides-pptx-link");

const inrFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
const intInrFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

let currentRunId = null;
let currentLang = null;
let currentFacts = [];
let currentSources = [];
let pollTimer = null;
let sseError = null;
let liveStages = {};

function safeRunId(id) {
  return String(id || "").replace(/[^a-zA-Z0-9_-]/g, "_");
}

function getSelectedAudience() {
  return (audienceCustom && audienceCustom.value.trim()) || audienceSelect.value || "general public";
}

function getSelectedTone() {
  return (toneCustom && toneCustom.value.trim()) || toneSelect.value || "warm, clear explainer";
}

function getSelectedVoice() {
  return (voiceSelect && voiceSelect.value) || "Kore";
}

function pickDefaultLanguageCode(languages) {
  const codes = languages.map((l) => l.code);
  const byLower = new Map(codes.map((c) => [c.toLowerCase(), c]));
  const browserLocales =
    navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""];

  for (const loc of browserLocales) {
    const clean = String(loc || "").trim().toLowerCase();
    if (!clean || clean === "en" || clean.startsWith("en-")) continue;
    const exact = byLower.get(clean);
    if (exact) return exact;
    if (!clean.includes("-")) {
      const prefixMatch = codes.find((c) => c.toLowerCase().startsWith(`${clean}-`));
      if (prefixMatch) return prefixMatch;
    }
  }
  return byLower.get("en-in") || "en-IN";
}

function fillLanguageSelect(selectEl, languages, defaultCode) {
  if (!selectEl || !Array.isArray(languages) || languages.length === 0) return;
  const opts = languages.map((item) => {
    const opt = document.createElement("option");
    opt.value = item.code;
    opt.textContent = item.label;
    if (item.code === defaultCode) opt.selected = true;
    return opt;
  });
  selectEl.replaceChildren(...opts);
  selectEl.value = defaultCode;
}

async function loadLanguagesAndVoices() {
  try {
    const resp = await fetch("/api/languages", { signal: AbortSignal.timeout(10_000) });
    if (!resp.ok) return;
    const data = await resp.json();
    const languages = Array.isArray(data.languages) ? data.languages : [];
    const voices = Array.isArray(data.voices) ? data.voices : [];

    if (languages.length > 0) {
      const urlLang = new URL(window.location.href).searchParams.get("lang");
      const defaultCode =
        urlLang && languages.some((l) => l.code === urlLang) ? urlLang : pickDefaultLanguageCode(languages);
      fillLanguageSelect(languageSelect, languages, defaultCode);
      fillLanguageSelect(renarrateSelect, languages, defaultCode);
    }

    if (voiceSelect && voices.length > 0) {
      const voiceOpts = voices.map((v) => {
        const code = v.code || v.name;
        const opt = document.createElement("option");
        opt.value = code;
        opt.textContent = v.label || (v.style ? `${code} — ${v.style}` : code);
        if (code === "Kore") opt.selected = true;
        return opt;
      });
      voiceSelect.replaceChildren(...voiceOpts);
      if (voices.some((v) => (v.code || v.name) === "Kore")) {
        voiceSelect.value = "Kore";
      }
    }
  } catch {
    // Keep initial fallback option if offline.
  }
}

function restoreSelectOrCustom(selectEl, customEl, savedVal) {
  if (!savedVal || !selectEl) return;
  const matchesPreset = Array.from(selectEl.options).some((opt) => opt.value === savedVal);
  if (matchesPreset) {
    selectEl.value = savedVal;
    if (customEl) customEl.value = "";
  } else if (customEl) {
    customEl.value = savedVal;
  }
}

function restoreFormFromDoc(doc, urlLang) {
  if (!doc) return;
  const q = doc.question || (doc.plan && doc.plan.question);
  if (q && questionInput) {
    questionInput.value = q;
  }

  const pers = doc.personalisation || {};
  const targetLang = urlLang || pers.language || (doc.plan && doc.plan.language);
  if (targetLang) {
    if (languageSelect && Array.from(languageSelect.options).some((o) => o.value === targetLang)) {
      languageSelect.value = targetLang;
    }
    if (renarrateSelect && Array.from(renarrateSelect.options).some((o) => o.value === targetLang)) {
      renarrateSelect.value = targetLang;
    }
  }

  if (pers.voice && voiceSelect && Array.from(voiceSelect.options).some((o) => o.value === pers.voice)) {
    voiceSelect.value = pers.voice;
  }
  restoreSelectOrCustom(audienceSelect, audienceCustom, pers.audience);
  restoreSelectOrCustom(toneSelect, toneCustom, pers.tone);
}

function syncUrlState(runId, lang) {
  const url = new URL(window.location.href);
  if (runId) {
    url.searchParams.set("run", runId);
  } else {
    url.searchParams.delete("run");
  }
  if (lang) {
    url.searchParams.set("lang", lang);
  } else {
    url.searchParams.delete("lang");
  }
  window.history.replaceState(null, "", url);
}

function compactNum(val, decimals = 2) {
  return Number(val.toFixed(decimals)).toString();
}

function formatFactValue(fact) {
  if (fact && typeof fact.display_value === "string" && fact.display_value) {
    return fact.display_value;
  }
  const n = Number(fact.value);
  if (!Number.isFinite(n)) return "";
  const sign = n < 0 ? "-" : "";
  const a = Math.abs(n);
  const unit = fact.unit || "";

  if (unit === "INR") {
    if (a >= 1e7) return `${sign}₹${compactNum(a / 1e7, 2)} Cr`;
    if (a >= 1e5) return `${sign}₹${compactNum(a / 1e5, 2)} lakh`;
    return `${sign}₹${a >= 100 ? intInrFormatter.format(Math.round(a)) : inrFormatter.format(a)}`;
  }
  if (unit === "USD") {
    if (a >= 1e9) return `${sign}$${compactNum(a / 1e9, 2)}B`;
    if (a >= 1e6) return `${sign}$${compactNum(a / 1e6, 2)}M`;
    if (a >= 1e3) return `${sign}$${compactNum(a / 1e3, 2)}K`;
    return `${sign}$${compactNum(a, 2)}`;
  }
  if (unit === "%") return `${sign}${compactNum(a, 1)}%`;
  if (unit === "months" || unit === "years") return `${sign}${compactNum(a, 1)}`;
  if (a >= 1e9) return `${sign}${compactNum(a / 1e9, 2)}B`;
  if (a >= 1e6) return `${sign}${compactNum(a / 1e6, 2)}M`;
  return `${sign}${a >= 100 && Number.isInteger(a) ? intInrFormatter.format(a) : inrFormatter.format(a)}`;
}

function renderMarkdownInto(container, markdownText) {
  if (!window.marked) {
    container.replaceChildren(String(markdownText || ""));
    return;
  }
  const rawHtml = String(window.marked.parse(String(markdownText || "")));
  if ("setHTML" in Element.prototype) {
    container.setHTML(rawHtml, {
      sanitizer: { elements: ALLOWED_MD_ELEMENTS, attributes: ALLOWED_MD_ATTRS },
    });
  } else if (window.DOMPurify) {
    const fragment = window.DOMPurify.sanitize(rawHtml, {
      ALLOWED_TAGS: [...ALLOWED_MD_ELEMENTS, "#text"],
      ALLOWED_ATTR: ALLOWED_MD_ATTRS,
      ALLOW_ARIA_ATTR: false,
      ALLOW_DATA_ATTR: false,
      KEEP_CONTENT: false,
      RETURN_DOM_FRAGMENT: true,
    });
    container.replaceChildren(fragment);
  } else {
    container.replaceChildren(String(markdownText || ""));
  }
}

function appendTurn(author, thoughtText, finalText) {
  if (!thoughtText && !finalText) return;
  const card = document.createElement("article");
  card.className = "turn-card";

  const header = document.createElement("div");
  header.className = "turn-header";
  const who = document.createElement("span");
  who.textContent = author;
  const stamp = document.createElement("span");
  stamp.className = "turn-time";
  stamp.textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  header.append(who, stamp);
  card.appendChild(header);

  if (thoughtText) {
    const thoughtEl = document.createElement("div");
    thoughtEl.className = "turn-thought";
    renderMarkdownInto(thoughtEl, thoughtText);
    card.appendChild(thoughtEl);
  }

  if (finalText) {
    const bodyEl = document.createElement("div");
    bodyEl.className = "turn-body";
    renderMarkdownInto(bodyEl, finalText);
    card.appendChild(bodyEl);
  }

  liveTranscript.appendChild(card);
}

function updateStageUI(stageMap) {
  let doneCount = 0;
  let runningCount = 0;
  let failedCount = 0;
  for (const stage of STAGES) {
    const pill = document.querySelector(`.stage-pill[data-stage="${stage}"]`);
    if (!pill) continue;
    const state = stageMap[stage] || "pending";
    pill.dataset.status = state;
    if (state === "done") doneCount += 1;
    if (state === "running") runningCount += 1;
    if (state === "failed") failedCount += 1;
  }
  if (progressBar) {
    if (doneCount === 0 && runningCount > 0 && failedCount === 0) {
      progressBar.removeAttribute("value");
    } else {
      progressBar.value = doneCount / STAGES.length;
    }
  }
}

function hasRunOutputs(doc, preferredLang = null) {
  if (!doc) return false;
  const langOutputs = preferredLang && doc.language_outputs ? doc.language_outputs[preferredLang] : null;
  const active = langOutputs || doc.outputs;
  return Boolean(active && Object.keys(active).length > 0);
}

function markCompletedStages() {
  for (const s of STAGES) {
    if (liveStages[s] !== "failed") {
      liveStages[s] = "done";
    }
  }
  updateStageUI(liveStages);
}

function renderSources(sources) {
  currentSources = sources || [];
  liveSourcesEl.replaceChildren();
  drawerSourcesList.replaceChildren();

  for (const src of currentSources) {
    const chip = document.createElement("a");
    chip.className = "source-chip";
    chip.dataset.official = src.use_for_numbers ? "true" : "false";
    if (typeof src.url === "string" && /^https?:\/\//i.test(src.url)) {
      chip.href = src.url;
      chip.target = "_blank";
      chip.rel = "noopener noreferrer";
    }
    const label = document.createElement("span");
    label.textContent = src.title || src.id;
    const badge = document.createElement("span");
    badge.className = "source-badge";
    badge.textContent = src.use_for_numbers ? "Official" : "Discovery";
    chip.append(label, badge);
    liveSourcesEl.appendChild(chip);

    const item = document.createElement("div");
    item.className = "drawer-item";
    const title = document.createElement("p");
    title.className = "drawer-item-title";
    title.textContent = src.title || src.id;
    const sub = document.createElement("p");
    sub.className = "drawer-item-sub";
    sub.textContent = `${src.publisher || ""} · Licence: ${src.licence || "Public"} · ${src.use_for_numbers ? "Used for numbers" : "Discovery only"}`;
    item.append(title, sub);
    if (typeof src.url === "string" && /^https?:\/\//i.test(src.url)) {
      const link = document.createElement("a");
      link.href = src.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = src.url;
      item.appendChild(link);
    }
    drawerSourcesList.appendChild(item);
  }

  if (currentSources.length > 0 || currentFacts.length > 0) {
    openSourcesBtn.disabled = false;
  }
}

function renderFacts(facts) {
  currentFacts = facts || [];
  factsGrid.replaceChildren();
  drawerFactsList.replaceChildren();

  for (const fact of currentFacts) {
    const formatted = formatFactValue(fact);
    const sourceText = Array.isArray(fact.source_ids) ? fact.source_ids.join(", ") : "";

    const card = document.createElement("article");
    card.className = "fact-card";
    const lbl = document.createElement("p");
    lbl.className = "fact-label";
    lbl.textContent = fact.label || fact.id;
    const val = document.createElement("p");
    val.className = "fact-value";
    val.textContent = formatted;
    const meta = document.createElement("p");
    meta.className = "fact-meta";
    meta.textContent = `Sources: ${sourceText}`;
    card.append(lbl, val, meta);
    factsGrid.appendChild(card);

    const item = document.createElement("div");
    item.className = "drawer-item";
    const title = document.createElement("p");
    title.className = "drawer-item-title";
    title.textContent = `${fact.label || fact.id}: ${formatted}`;
    const method = document.createElement("p");
    method.className = "drawer-item-sub";
    method.textContent = `Method: ${fact.method || "Computed in sandbox"} · Sources: ${sourceText}`;
    item.append(title, method);
    drawerFactsList.appendChild(item);
  }

  if (currentFacts.length > 0) {
    openSourcesBtn.disabled = false;
  }
}

function withDownloadParam(url) {
  const parsed = new URL(url, window.location.origin);
  parsed.searchParams.set("download", "1");
  return `${parsed.pathname}${parsed.search}`;
}

function showOutputs(outputs) {
  if (!outputs) return;
  resultsSection.hidden = false;
  if (outputs.reel) {
    if (reelVideo.getAttribute("src") !== outputs.reel) {
      reelVideo.src = outputs.reel;
      reelVideo.load();
    }
    reelDownload.href = withDownloadParam(outputs.reel);
  }
  if (outputs.explainer) {
    if (explainerVideo.getAttribute("src") !== outputs.explainer) {
      explainerVideo.src = outputs.explainer;
      explainerVideo.load();
    }
    explainerDownload.href = withDownloadParam(outputs.explainer);
  }
  if (outputs.slides_pdf) {
    slidesPdfLink.hidden = false;
    slidesPdfDownload.hidden = false;
    slidesPdfLink.href = outputs.slides_pdf;
    slidesPdfDownload.href = withDownloadParam(outputs.slides_pdf);
  } else {
    slidesPdfLink.hidden = true;
    slidesPdfDownload.hidden = true;
  }
  if (outputs.slides_pptx) {
    slidesPptxLink.hidden = false;
    slidesPptxLink.href = withDownloadParam(outputs.slides_pptx);
  } else {
    slidesPptxLink.hidden = true;
  }
}

async function pollRunStatus(runId, preferredLang = null) {
  try {
    const resp = await fetch(`/api/runs/${encodeURIComponent(safeRunId(runId))}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    if (!resp.ok) return null;
    const data = await resp.json();
    if (data.stages && Object.keys(data.stages).length > 0) {
      liveStages = { ...liveStages, ...data.stages };
      updateStageUI(liveStages);
    }
    if (data.sources) renderSources(data.sources);
    if (data.facts) renderFacts(data.facts);
    const langOutputs = preferredLang && data.language_outputs ? data.language_outputs[preferredLang] : null;
    const activeOutputs = langOutputs || data.outputs;
    const outputsPresent = Boolean(activeOutputs && Object.keys(activeOutputs).length > 0);
    if (outputsPresent) {
      showOutputs(activeOutputs);
    }
    if ((data.stages && data.stages.render === "done") || outputsPresent) {
      markCompletedStages();
      statusText.textContent = "Complete";
    }
    return data;
  } catch {
    return null;
  }
}

function startPolling(runId) {
  stopPolling();
  pollTimer = window.setInterval(() => pollRunStatus(runId, currentLang), 3000);
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function createSession(userState) {
  const resp = await fetch(`/apps/${APP_NAME}/users/${USER_ID}/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ state: userState }),
  });
  if (!resp.ok) {
    throw new Error("Could not create workflow session.");
  }
  const session = await resp.json();
  return session.id;
}

function handleSseEvent(rawJson) {
  if (!rawJson) return;
  let evt;
  try {
    evt = JSON.parse(rawJson);
  } catch {
    return;
  }

  if (evt.error) {
    sseError = typeof evt.error === "string" ? evt.error : JSON.stringify(evt.error);
    appendTurn("error", "", sseError);
    return;
  }

  const author = evt.author || "workflow";
  if (evt.actions && evt.actions.state_delta) {
    const delta = evt.actions.state_delta;
    if (delta.sources && delta.sources.sources) {
      renderSources(delta.sources.sources);
    }
    if (Array.isArray(delta.facts)) {
      renderFacts(delta.facts);
    }
  }

  const thoughts = [];
  const finals = [];
  if (evt.content && Array.isArray(evt.content.parts)) {
    for (const part of evt.content.parts) {
      if (!part || typeof part.text !== "string" || !part.text.trim()) continue;
      if (part.thought === true) {
        thoughts.push(part.text);
      } else {
        finals.push(part.text);
      }
    }
  }

  const rawText = finals.join("").trim();
  const isMediaReady = rawText === "Media ready." || evt.output === "Media ready.";
  const isRenderReady =
    rawText.startsWith("Rendered outputs ready") ||
    (typeof evt.output === "string" && evt.output.startsWith("Rendered outputs ready"));

  if (
    (author === "planner" || author === "discover" || author === "storyboard") &&
    (finals.length > 0 || (evt.output && typeof evt.output === "object"))
  ) {
    try {
      const parsed = finals.length > 0 ? JSON.parse(finals.join("")) : evt.output;
      let summary = null;
      if (author === "planner" && Array.isArray(parsed?.metrics)) {
        summary = `**Plan** — metrics: ${parsed.metrics.join(", ")}`;
      } else if (author === "discover" && Array.isArray(parsed?.sources)) {
        summary = `**Ranked ${parsed.sources.length} datasets** — ${parsed.sources.map((s) => s.title).join("; ")}`;
      } else if (author === "storyboard" && Array.isArray(parsed?.scenes)) {
        summary = `**Storyboard** — ${parsed.scenes.length} scenes: ${parsed.title || ""}`;
      }
      if (summary) {
        finals.length = 0;
        finals.push(summary);
      }
    } catch {
      // Fall back to existing finals text without aborting the SSE stream.
    }
  }

  if (finals.length === 0) {
    if (typeof evt.output === "string" && evt.output.trim()) {
      finals.push(evt.output);
    } else if (evt.output && typeof evt.output === "object") {
      finals.push("```json\n" + JSON.stringify(evt.output, null, 2) + "\n```");
    }
  }

  appendTurn(author, thoughts.join("\n\n"), finals.join("\n\n"));

  const stageMap = {
    planner: "plan",
    discover: "discover",
    ingest: "ingest",
    analyst: "analyse",
    validate: "validate",
    storyboard: "storyboard",
    check: "storyboard",
    producer: "produce",
    render: "render",
  };

  if (isRenderReady) {
    markCompletedStages();
    statusText.textContent = "Complete";
    return;
  }

  if (isMediaReady) {
    for (const s of ["plan", "discover", "ingest", "analyse", "validate", "storyboard", "produce"]) {
      liveStages[s] = "done";
    }
    if (liveStages.render !== "done") {
      liveStages.render = "running";
      statusText.textContent = "Running: render";
    }
    updateStageUI(liveStages);
    return;
  }

  const mappedStage = stageMap[author];
  if (mappedStage && liveStages.render !== "done") {
    const idx = STAGES.indexOf(mappedStage);
    for (let i = 0; i < idx; i += 1) {
      liveStages[STAGES[i]] = "done";
    }
    const schemaAuthors = author === "planner" || author === "discover" || author === "storyboard";
    if (schemaAuthors && finals.length > 0) {
      liveStages[mappedStage] = "done";
      if (idx + 1 < STAGES.length && liveStages[STAGES[idx + 1]] !== "done") {
        liveStages[STAGES[idx + 1]] = "running";
        statusText.textContent = `Running: ${STAGES[idx + 1]}`;
      }
    } else {
      if (liveStages[mappedStage] !== "done") {
        liveStages[mappedStage] = "running";
      }
      statusText.textContent = `Running: ${author}`;
    }
    updateStageUI(liveStages);
  }
}

async function runWorkflow(question, language, voice, audience, tone) {
  runBtn.disabled = true;
  renarrateBtn.disabled = true;
  sseError = null;
  liveStages = { plan: "running" };
  statusText.textContent = "Starting workflow…";
  liveTranscript.replaceChildren();
  updateStageUI(liveStages);

  try {
    const sessionId = await createSession({
      "user:audience": audience,
      "user:tone": tone,
      "user:lang": language,
      "user:voice": voice,
    });
    currentRunId = safeRunId(sessionId);
    currentLang = null;
    renarrateSelect.value = language;
    syncUrlState(currentRunId, null);
    appendTurn("system", "", `Session started: \`${currentRunId}\``);
    startPolling(currentRunId);

    const resp = await fetch("/run_sse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        app_name: APP_NAME,
        user_id: USER_ID,
        session_id: sessionId,
        new_message: {
          role: "user",
          parts: [{ text: question }],
        },
        streaming: false,
      }),
    });

    if (resp.status === 429) {
      throw new Error("Rate limit reached. Please wait a minute and try again.");
    }
    if (!resp.ok || !resp.body) {
      throw new Error("Workflow request failed.");
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let dataLines = [];

    const flushFrame = () => {
      if (dataLines.length > 0) {
        handleSseEvent(dataLines.join("\n").trim());
        dataLines = [];
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (line === "") {
          flushFrame();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
    }

    buffer += decoder.decode();
    if (buffer.startsWith("data:")) {
      dataLines.push(buffer.slice(5).trimStart());
    }
    flushFrame();

    const finalDoc = await pollRunStatus(currentRunId);
    const done = Boolean((finalDoc && finalDoc.stages && finalDoc.stages.render === "done") || hasRunOutputs(finalDoc));
    if (done && !sseError) {
      markCompletedStages();
      statusText.textContent = "Complete";
    } else {
      statusText.textContent = "Run failed";
      for (const s of STAGES) {
        if (liveStages[s] === "running") liveStages[s] = "failed";
      }
      updateStageUI(liveStages);
    }
  } catch (err) {
    statusText.textContent = "Run failed";
    for (const s of STAGES) {
      if (liveStages[s] === "running") liveStages[s] = "failed";
    }
    updateStageUI(liveStages);
    appendTurn("error", "", err instanceof Error ? err.message : "Unexpected error.");
  } finally {
    stopPolling();
    runBtn.disabled = false;
    renarrateBtn.disabled = false;
  }
}

/* Form validation & submission */
function validateQuestionField() {
  const value = questionInput.value.trim();
  if (value.length < 12) {
    questionInput.setCustomValidity("Please enter a question (at least 12 characters).");
    questionInput.setAttribute("aria-invalid", "true");
    questionError.textContent = questionInput.validationMessage;
    return false;
  }
  questionInput.setCustomValidity("");
  questionInput.removeAttribute("aria-invalid");
  questionError.textContent = "";
  return true;
}

questionInput.addEventListener("input", () => {
  if (questionInput.getAttribute("aria-invalid") === "true") {
    validateQuestionField();
  }
});

questionInput.addEventListener("blur", () => {
  if (questionInput.value.trim().length > 0) {
    validateQuestionField();
  }
});

questionInput.addEventListener("keydown", (event) => {
  if (event.isComposing) return;
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    form.requestSubmit();
  }
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!validateQuestionField()) {
    questionInput.focus();
    return;
  }
  runWorkflow(
    questionInput.value.trim(),
    languageSelect.value,
    getSelectedVoice(),
    getSelectedAudience(),
    getSelectedTone()
  );
});

renarrateBtn.addEventListener("click", async () => {
  if (!currentRunId) return;
  const language = renarrateSelect.value;
  renarrateBtn.disabled = true;
  runBtn.disabled = true;
  statusText.textContent = "Re-narrating existing storyboard…";
  appendTurn("system", "", `Re-narrating run \`${currentRunId}\` in \`${language}\` (preserving earlier language outputs).`);
  startPolling(currentRunId);

  try {
    const resp = await fetch(`/api/runs/${encodeURIComponent(currentRunId)}/renarrate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        language,
        voice: getSelectedVoice(),
        audience: getSelectedAudience(),
        tone: getSelectedTone(),
      }),
    });
    if (resp.status === 429) {
      throw new Error("Rate limit reached. Please wait a minute and try again.");
    }
    if (!resp.ok) {
      throw new Error("Re-narration failed.");
    }
    const payload = await resp.json();
    currentLang = language;
    syncUrlState(currentRunId, currentLang);

    const out = payload.outputs || {
      reel: `/api/media/${currentRunId}/reel_9x16.mp4?lang=${encodeURIComponent(language)}`,
      explainer: `/api/media/${currentRunId}/explainer_16x9.mp4?lang=${encodeURIComponent(language)}`,
      slides_pdf: `/api/media/${currentRunId}/slides.pdf?lang=${encodeURIComponent(language)}`,
      slides_pptx: `/api/media/${currentRunId}/slides.pptx?lang=${encodeURIComponent(language)}`,
    };
    showOutputs(out);
    markCompletedStages();
    statusText.textContent = payload.cached ? `Loaded cached ${language}` : "Complete";
    appendTurn(
      "system",
      "",
      payload.cached ? `Switched to cached \`${language}\` outputs.` : `Re-narration complete in \`${language}\`.`
    );
  } catch (err) {
    statusText.textContent = "Re-narration failed";
    appendTurn("error", "", err instanceof Error ? err.message : "Re-narration error.");
  } finally {
    stopPolling();
    await pollRunStatus(currentRunId, currentLang);
    renarrateBtn.disabled = false;
    runBtn.disabled = false;
  }
});

/* Tabs (non-stacked, normal hidden / display:none) */
const tabs = Array.from(document.querySelectorAll('.tablist [role="tab"]'));
const panels = Array.from(document.querySelectorAll('.tabpanels [role="tabpanel"]'));

function selectTab(targetTab) {
  for (const tab of tabs) {
    tab.setAttribute("aria-selected", String(tab === targetTab));
  }
  for (const panel of panels) {
    const matches = panel.getAttribute("aria-labelledby") === targetTab.id;
    panel.hidden = !matches;
    if (matches) {
      panel.setAttribute("tabindex", "0");
    } else {
      panel.removeAttribute("tabindex");
    }
  }
}

for (const tab of tabs) {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (event) => {
    const idx = tabs.indexOf(tab);
    if (event.key === "ArrowRight") {
      event.preventDefault();
      const next = tabs[(idx + 1) % tabs.length];
      next.focus();
      selectTab(next);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      const prev = tabs[(idx - 1 + tabs.length) % tabs.length];
      prev.focus();
      selectTab(prev);
    }
  });
}

if (tabs.length > 0) {
  selectTab(tabs[0]);
}

/* Native <dialog> Sources drawer + light-dismiss fallback */
function openSourcesDrawer() {
  if (!sourcesDrawer.open) {
    sourcesDrawer.showModal();
  }
}

openSourcesBtn.addEventListener("click", openSourcesDrawer);
openSourcesInlineBtn.addEventListener("click", openSourcesDrawer);

sourcesDrawer.addEventListener("close", () => {
  sourcesDrawer.returnValue = "";
});

if (!("closedBy" in HTMLDialogElement.prototype)) {
  const isOutside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  sourcesDrawer.addEventListener("pointerdown", (e) => {
    pressedOutside = isOutside(e, sourcesDrawer);
  });
  sourcesDrawer.addEventListener("pointerup", (e) => {
    if (pressedOutside && isOutside(e, sourcesDrawer)) {
      sourcesDrawer.close();
    }
  });
}

/* Populate Gemini TTS languages/voices, then hydrate shareable ?run=<id>&lang=<code> URL */
(async function initApp() {
  await loadLanguagesAndVoices();

  const params = new URL(window.location.href).searchParams;
  const runParam = params.get("run");
  const langParam = params.get("lang");
  if (!runParam) return;

  currentRunId = safeRunId(runParam);
  currentLang = langParam || null;

  statusText.textContent = "Loading saved run…";
  const doc = await pollRunStatus(currentRunId, currentLang);
  if (doc) {
    restoreFormFromDoc(doc, langParam);
    const isComplete = Boolean((doc.stages && doc.stages.render === "done") || hasRunOutputs(doc, currentLang));
    const stageValues = Object.values(doc.stages || {});
    if (isComplete) {
      markCompletedStages();
      statusText.textContent = "Complete";
    } else if (stageValues.includes("running")) {
      statusText.textContent = "Run in progress…";
      startPolling(currentRunId);
    } else if (stageValues.includes("failed")) {
      statusText.textContent = "Run failed";
    } else {
      statusText.textContent = "Ready";
    }
    appendTurn("system", "", `Restored run \`${currentRunId}\` from URL.`);
  } else {
    statusText.textContent = "Ready";
  }
})();
