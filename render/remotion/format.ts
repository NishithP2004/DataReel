export type Fact = {
  id: string;
  label: string;
  value: number;
  unit: string;
  source_ids: string[];
  method?: string;
  display_value?: string;
};

export type ChartType =
  | "line"
  | "multi-line"
  | "area"
  | "stacked-area"
  | "bar"
  | "grouped-bar"
  | "stacked-bar"
  | "horizontal-bar"
  | "donut"
  | "scatter"
  | "histogram"
  | "heatmap"
  | "waterfall"
  | "slope"
  | "bump"
  | "kpi";

export type ChartSeries = {
  name: string;
  values: number[];
};

export type ChartSpec = {
  id: string;
  type: ChartType;
  title: string;
  x: string[];
  series: ChartSeries[];
  source_ids: string[];
  points?: { x: number; y: number; label?: string }[];
  bins?: number[];
  matrix?: number[][];
  locations?: { id: string; name: string; value: number }[];
  unit?: string;
};

export type SceneSpec = {
  id: number;
  narration: string;
  on_screen_text: string;
  visual: string;
  chart_id?: string | null;
  image_prompt?: string | null;
  fact_ids: string[];
  seconds: number;
};

export type ManifestProps = {
  run_id?: string;
  plan?: { language?: string; question?: string };
  storyboard: {
    title: string;
    hook: string;
    scenes: SceneSpec[];
    cta: string;
  };
  facts: Fact[];
  charts?: ChartSpec[];
  sources?: Array<{ id: string; title: string; publisher: string; licence: string }>;
  scene_audio_seconds?: Record<string, number>;
  scene_durations?: Record<string, number>;
  available_images?: number[];
  available_broll?: number[];
  has_music?: boolean;
  disclaimer?: string;
};

const inrFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1 });
const intInrFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

function compactNum(val: number, decimals = 2): string {
  return Number(val.toFixed(decimals)).toString();
}

export function formatCompactValue(value: number, unit = ""): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "";
  const sign = n < 0 ? "-" : "";
  const a = Math.abs(n);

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

export function formatFactValue(fact: Fact): string {
  if (fact.display_value) return fact.display_value;
  return formatCompactValue(fact.value, fact.unit || "");
}

export function fillPlaceholders(text: string, facts: Fact[]): string {
  let result = text || "";
  for (const fact of facts) {
    result = result.split(`{${fact.id}}`).join(formatFactValue(fact));
  }
  return result;
}
