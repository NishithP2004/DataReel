import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const manifestPath = process.argv[2];

if (!manifestPath) {
  console.error("Usage: node marp/build.js <manifest.json>");
  process.exit(1);
}

const workDir = path.dirname(path.resolve(manifestPath));
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
const facts = manifest.facts || [];
const factsById = Object.fromEntries(facts.map((f) => [f.id, f]));
const charts = manifest.charts || [];
const chartsById = Object.fromEntries(charts.map((c) => [c.id, c]));
const storyboard = manifest.storyboard || { title: "DataReel", hook: "", scenes: [], cta: "" };
const sources = manifest.sources || [];
const sourceLabels = Object.fromEntries(sources.map((s) => [s.id, s.title || s.id]));
const disclaimer =
  manifest.disclaimer ||
  "Educational explainer using public data. Not investment advice. Past returns do not guarantee future returns.";

const PALETTE = ["#4285F4", "#34A853", "#EA4335", "#FBBC04", "#9B72CB", "#24C1E0"];
const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
const intInrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

function compactNum(val, decimals = 2) {
  return Number(val.toFixed(decimals)).toString();
}

function formatCompact(val, unit = "") {
  const n = Number(val);
  if (!Number.isFinite(n)) return "";
  const sign = n < 0 ? "-" : "";
  const a = Math.abs(n);

  if (unit === "INR") {
    if (a >= 1e7) return `${sign}₹${compactNum(a / 1e7, 2)} Cr`;
    if (a >= 1e5) return `${sign}₹${compactNum(a / 1e5, 2)} lakh`;
    return `${sign}₹${a >= 100 ? intInrFmt.format(Math.round(a)) : inrFmt.format(a)}`;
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
  return `${sign}${a >= 100 && Number.isInteger(a) ? intInrFmt.format(a) : inrFmt.format(a)}`;
}

function formatValue(fact) {
  if (fact.display_value) return String(fact.display_value);
  return formatCompact(fact.value, fact.unit || "");
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function escapeTableCell(str) {
  return escapeHtml(str).replaceAll("|", "\\|").replace(/\r?\n/g, " ");
}

function fill(text) {
  let out = String(text || "");
  for (const f of facts) {
    out = out.replaceAll(`{${f.id}}`, formatValue(f));
  }
  return out;
}

function writeChartSvg(chart) {
  const safeId = String(chart.id || "chart").replace(/[^a-zA-Z0-9_-]/g, "_");
  const svgFile = path.join(workDir, `slide_chart_${safeId}.svg`);
  const width = 760;
  const height = 300;
  const pad = { top: 48, right: 28, bottom: 48, left: 64 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const unit = chart.unit || "";
  const xLabels = chart.x || [];
  const series = chart.series || [];

  let body = "";
  if (chart.type === "kpi") {
    const val = Number(series[0]?.values?.[0] ?? 0);
    const sub = escapeHtml(series[0]?.name || xLabels[0] || "");
    body = `
      <text x="${width / 2}" y="${height / 2 + 10}" text-anchor="middle" font-size="56" font-weight="700" fill="#4285F4">${escapeHtml(formatCompact(val, unit))}</text>
      <text x="${width / 2}" y="${height / 2 + 52}" text-anchor="middle" font-size="20" fill="#3C4043">${sub}</text>
    `;
  } else if (["line", "multi-line", "area", "slope", "bump"].includes(chart.type)) {
    const allVals = series.flatMap((s) => (s.values || []).map(Number)).filter(Number.isFinite);
    const minV = Math.min(0, ...allVals);
    const maxV = Math.max(1, ...allVals);
    const span = maxV - minV || 1;
    const yOf = (v) => pad.top + plotH - ((v - minV) / span) * plotH;
    const xOf = (i, len) => pad.left + (len > 1 ? (i / (len - 1)) * plotW : plotW / 2);

    body += `<line x1="${pad.left}" y1="${yOf(0)}" x2="${pad.left + plotW}" y2="${yOf(0)}" stroke="#DADCE0" stroke-width="2"/>`;
    series.forEach((s, si) => {
      const vals = (s.values || []).map(Number).filter(Number.isFinite);
      if (vals.length < 2) return;
      const pts = vals.map((v, i) => `${xOf(i, vals.length).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
      const color = PALETTE[si % PALETTE.length];
      body += `<polyline fill="none" stroke="${color}" stroke-width="4" stroke-linecap="round" points="${pts}"/>`;
    });
    const step = Math.max(1, Math.ceil(xLabels.length / 5));
    xLabels.forEach((lbl, i) => {
      if (i % step === 0 || i === xLabels.length - 1) {
        body += `<text x="${xOf(i, xLabels.length).toFixed(1)}" y="${height - 16}" text-anchor="middle" font-size="13" fill="#5F6368">${escapeHtml(String(lbl).slice(0, 12))}</text>`;
      }
    });
  } else {
    const vals = (chart.bins || series[0]?.values || []).map(Number).filter(Number.isFinite);
    const labels = xLabels.length ? xLabels : vals.map((_, i) => String(i + 1));
    const minV = Math.min(0, ...vals);
    const maxV = Math.max(0, ...vals, minV === 0 ? 1 : 0);
    const span = maxV - minV || 1;
    const yOf = (v) => pad.top + plotH - ((v - minV) / span) * plotH;
    const yZero = yOf(0);
    const count = Math.max(1, vals.length);
    const slotW = plotW / count;
    const barW = Math.max(8, slotW * 0.64);

    body += `<line x1="${pad.left}" y1="${yZero.toFixed(1)}" x2="${pad.left + plotW}" y2="${yZero.toFixed(1)}" stroke="#DADCE0" stroke-width="2"/>`;
    vals.slice(0, 12).forEach((v, i) => {
      const x = pad.left + i * slotW + (slotW - barW) / 2;
      const yVal = yOf(v);
      const top = Math.min(yZero, yVal);
      const bh = Math.max(3, Math.abs(yZero - yVal));
      const color = v < 0 ? "#EA4335" : PALETTE[i % PALETTE.length];
      body += `<rect x="${x.toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="6" fill="${color}"/>`;
      body += `<text x="${(x + barW / 2).toFixed(1)}" y="${(v >= 0 ? top - 6 : top + bh + 16).toFixed(1)}" text-anchor="middle" font-size="13" font-weight="700" fill="#1F1F1F">${escapeHtml(formatCompact(v, unit))}</text>`;
      body += `<text x="${(x + barW / 2).toFixed(1)}" y="${height - 16}" text-anchor="middle" font-size="12" fill="#5F6368">${escapeHtml(String(labels[i] || "").slice(0, 12))}</text>`;
    });
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
    <rect width="${width}" height="${height}" rx="18" fill="#F8F9FA"/>
    <text x="24" y="32" font-family="Inter, Noto Sans, DejaVu Sans, sans-serif" font-size="18" font-weight="700" fill="#1F1F1F">${escapeHtml(String(chart.title || "").slice(0, 68))}</text>
    <g font-family="Inter, Noto Sans, DejaVu Sans, sans-serif">${body}</g>
  </svg>`;

  fs.writeFileSync(svgFile, svg, "utf-8");
  return path.basename(svgFile);
}

const tmpl = fs.readFileSync(path.join(__dirname, "deck.md.tmpl"), "utf-8");
const slides = [
  tmpl
    .replace("{{TITLE}}", escapeHtml(fill(storyboard.title)))
    .replace("{{HOOK}}", escapeHtml(fill(storyboard.hook)))
    .replace("{{DISCLAIMER}}", escapeHtml(disclaimer)),
];

for (const scene of storyboard.scenes || []) {
  const srcIds = [];
  for (const fid of scene.fact_ids || []) {
    for (const s of factsById[fid]?.source_ids || []) {
      if (!srcIds.includes(s)) srcIds.push(s);
    }
  }
  const srcDisplay = srcIds.map((id) => sourceLabels[id] || id).join(", ");
  const sourceBadge = srcDisplay
    ? `<span class="source-chip">Source: ${escapeHtml(srcDisplay)}</span>`
    : "";

  let visualLine = "";
  const chartSpec = scene.chart_id ? chartsById[scene.chart_id] : null;
  const imgFile = `img_${scene.id}.png`;
  if (chartSpec) {
    const svgRel = writeChartSvg(chartSpec);
    visualLine = `![w:680](${svgRel})`;
  } else if (fs.existsSync(path.join(workDir, imgFile))) {
    visualLine = `![w:460](${imgFile})`;
  }

  slides.push(
    [
      `## ${escapeHtml(fill(scene.on_screen_text))}`,
      "",
      escapeHtml(fill(scene.narration)),
      ...(visualLine ? ["", visualLine] : []),
      "",
      sourceBadge,
      "",
      `<footer>${escapeHtml(disclaimer)}</footer>`,
    ].join("\n")
  );
}

const factRows = facts
  .map(
    (f) =>
      `| ${escapeTableCell(f.label)} | **${escapeTableCell(formatValue(f))}** | ${escapeTableCell((f.source_ids || []).join(", "))} |`
  )
  .join("\n");

slides.push(
  [
    "## Verified Facts & Sources",
    "",
    "| Metric | Value | Sources |",
    "|---|---|---|",
    factRows,
    "",
    ...sources.map(
      (s) => `- **${escapeHtml(s.title)}** (${escapeHtml(s.publisher)}) — ${escapeHtml(s.licence)}`
    ),
    "",
    `<footer>${escapeHtml(disclaimer)}</footer>`,
  ].join("\n")
);

process.stdout.write(slides.join("\n\n---\n\n") + "\n");
