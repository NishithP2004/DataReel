import React from "react";
import * as d3 from "d3";
import { fitText } from "@remotion/layout-utils";
import { interpolate, useCurrentFrame } from "remotion";
import { formatCompactValue, type ChartSpec } from "./format";

const PALETTE = ["#4285F4", "#34A853", "#EA4335", "#FBBC04", "#9B72CB", "#24C1E0"];
const TITLE_FONT_FAMILY =
  '"Inter", "Noto Sans", "Noto Sans Devanagari", "Noto Sans Tamil", "Noto Sans Telugu", ' +
  '"Noto Sans Kannada", "Noto Sans Bengali", "Noto Sans Gujarati", "Noto Sans Malayalam", ' +
  '"Noto Sans Gurmukhi", "Noto Sans Oriya", "Noto Sans Arabic", "Noto Sans Thai", ' +
  '"Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Sans CJK KR", "DejaVu Sans", sans-serif';

function splitIntoTwoLines(text: string): [string, string] {
  const words = text.trim().split(/\s+/);
  if (words.length < 2) {
    const mid = Math.ceil(text.length / 2);
    return [text.slice(0, mid), text.slice(mid)];
  }
  const target = text.length / 2;
  let bestIdx = 1;
  let bestDiff = Infinity;
  let acc = 0;
  for (let i = 0; i < words.length - 1; i += 1) {
    acc += words[i].length + (i > 0 ? 1 : 0);
    const diff = Math.abs(acc - target);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestIdx = i + 1;
    }
  }
  return [words.slice(0, bestIdx).join(" "), words.slice(bestIdx).join(" ")];
}

function measureFittedSize(line: string, withinWidth: number, fontWeight: number): number {
  if (!line) return 999;
  try {
    return fitText({
      text: line,
      withinWidth,
      fontFamily: TITLE_FONT_FAMILY,
      fontWeight,
    }).fontSize;
  } catch {
    return (withinWidth / Math.max(1, line.length)) * 1.65;
  }
}

function layoutChartTitle(
  rawTitle: string,
  withinWidth: number,
  maxSize: number,
  singleLineMinSize: number,
  fontWeight = 700
): { lines: string[]; fontSize: number } {
  const title = (rawTitle || "").trim();
  if (!title) return { lines: [""], fontSize: maxSize };
  const singleSize = measureFittedSize(title, withinWidth, fontWeight);
  if (singleSize >= singleLineMinSize || title.length <= 24) {
    return {
      lines: [title],
      fontSize: Math.max(14, Math.min(maxSize, Math.floor(singleSize))),
    };
  }
  const [line1, line2] = splitIntoTwoLines(title);
  const twoLineSize = Math.min(
    measureFittedSize(line1, withinWidth, fontWeight),
    measureFittedSize(line2, withinWidth, fontWeight)
  );
  return {
    lines: [line1, line2].filter(Boolean),
    fontSize: Math.max(14, Math.min(maxSize, Math.floor(twoLineSize))),
  };
}

type ChartProps = {
  chart: ChartSpec;
  width: number;
  height: number;
};

function renderLegend(items: Array<{ label: string; color: string }>, w: number, baseY: number) {
  const colWidth = 185;
  const cols = Math.max(1, Math.floor(w / colWidth));
  return items.slice(0, cols * 2).map((item, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    return (
      <text
        key={`${item.label}-${idx}`}
        x={col * colWidth}
        y={baseY + row * 24}
        fontSize={18}
        fontWeight={600}
        fill={item.color}
      >
        ● {item.label.slice(0, 16)}
      </text>
    );
  });
}

export const Chart: React.FC<ChartProps> = ({ chart, width, height }) => {
  const frame = useCurrentFrame();
  const t = interpolate(frame, [0, 18], [0, 1], { extrapolateRight: "clamp" });
  const unit = chart.unit || "";

  const pad = { top: 68, right: 36, bottom: 84, left: 82 };
  const plotW = Math.max(120, width - pad.left - pad.right);
  const plotH = Math.max(120, height - pad.top - pad.bottom);

  if (chart.type === "kpi") {
    const val = Number(chart.series[0]?.values?.[0] ?? 0);
    const label = chart.series[0]?.name || chart.x[0] || "";
    const kpiTitle = layoutChartTitle(chart.title, Math.max(120, width - 64), 28, 19, 600);
    return (
      <div
        style={{
          width,
          height,
          background: "#F8F9FA",
          borderRadius: 24,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          padding: 32,
          gap: 16,
        }}
      >
        <div
          style={{
            fontSize: kpiTitle.fontSize,
            lineHeight: 1.25,
            fontWeight: 600,
            color: "#5F6368",
            textAlign: "center",
          }}
        >
          {kpiTitle.lines.map((ln, idx) => (
            <div key={idx}>{ln}</div>
          ))}
        </div>
        <div style={{ fontSize: 88, fontWeight: 700, color: "#4285F4", transform: `scale(${0.85 + 0.15 * t})` }}>
          {formatCompactValue(val * t, unit)}
        </div>
        {label && <div style={{ fontSize: 26, color: "#1F1F1F" }}>{label}</div>}
      </div>
    );
  }

  const svgTitle = layoutChartTitle(chart.title, Math.max(120, width - 64), 26, 18, 700);

  return (
    <svg width={width} height={height} style={{ background: "#F8F9FA", borderRadius: 24 }}>
      {svgTitle.lines.length <= 1 ? (
        <text x={32} y={42} fontSize={svgTitle.fontSize} fontWeight={700} fill="#1F1F1F">
          {svgTitle.lines[0]}
        </text>
      ) : (
        <text x={32} y={28} fontSize={svgTitle.fontSize} fontWeight={700} fill="#1F1F1F">
          <tspan x={32} dy={0}>
            {svgTitle.lines[0]}
          </tspan>
          <tspan x={32} dy={svgTitle.fontSize + 5}>
            {svgTitle.lines[1]}
          </tspan>
        </text>
      )}
      <g transform={`translate(${pad.left}, ${pad.top})`}>{renderBody(chart, plotW, plotH, t, unit)}</g>
    </svg>
  );
};

function renderBody(chart: ChartSpec, w: number, h: number, t: number, unit: string) {
  const series = chart.series || [];
  const xLabels = chart.x || [];

  switch (chart.type) {
    case "line":
    case "multi-line":
    case "area":
    case "slope":
    case "bump": {
      const allVals = series.flatMap((s) => s.values.map(Number)).filter(Number.isFinite);
      const xScale = d3.scalePoint<string>().domain(xLabels).range([0, w]);
      const yMin = chart.type === "bump" ? 1 : Math.min(0, ...allVals);
      const yMax = Math.max(...allVals, yMin === 0 ? 1 : 0);
      const yScale = d3
        .scaleLinear()
        .domain(chart.type === "bump" ? [yMax, yMin] : [yMin, yMax])
        .nice()
        .range([h, 0]);
      const yZero = yScale(0);

      const lineGen = d3
        .line<number>()
        .x((_, i) => xScale(xLabels[i]) ?? 0)
        .y((d) => yScale(d));
      const areaGen = d3
        .area<number>()
        .x((_, i) => xScale(xLabels[i]) ?? 0)
        .y0(chart.type === "bump" ? h : yZero)
        .y1((d) => yScale(d));

      const step = Math.max(1, Math.ceil(xLabels.length / 5));
      return (
        <>
          <line x1={0} y1={h} x2={w} y2={h} stroke="#DADCE0" strokeWidth={2} />
          <line x1={0} y1={0} x2={0} y2={h} stroke="#DADCE0" strokeWidth={2} />
          {yScale.ticks(4).map((tick) => (
            <g key={tick} transform={`translate(0, ${yScale(tick)})`}>
              <line x1={0} x2={w} stroke="#ECEFF1" strokeWidth={1} />
              <text x={-10} y={5} textAnchor="end" fontSize={18} fill="#5F6368">
                {formatCompactValue(tick, unit)}
              </text>
            </g>
          ))}
          {xLabels.map((lbl, i) =>
            i % step === 0 || i === xLabels.length - 1 ? (
              <text key={lbl + i} x={xScale(lbl) ?? 0} y={h + 26} textAnchor="middle" fontSize={18} fill="#5F6368">
                {lbl}
              </text>
            ) : null
          )}
          {series.map((s, idx) => {
            const count = Math.max(2, Math.round(s.values.length * t));
            const vis = s.values.slice(0, count).map(Number);
            const color = PALETTE[idx % PALETTE.length];
            return (
              <g key={s.name}>
                {chart.type === "area" && <path d={areaGen(vis) || ""} fill={color} fillOpacity={0.18} />}
                <path d={lineGen(vis) || ""} fill="none" stroke={color} strokeWidth={5} strokeLinecap="round" />
                {(chart.type === "slope" || chart.type === "bump") &&
                  vis.map((v, i) => (
                    <circle key={i} cx={xScale(xLabels[i]) ?? 0} cy={yScale(v)} r={7} fill={color} />
                  ))}
              </g>
            );
          })}
          {renderLegend(
            series.map((s, idx) => ({ label: s.name, color: PALETTE[idx % PALETTE.length] })),
            w,
            h + 52
          )}
        </>
      );
    }

    case "stacked-area": {
      const keys = series.map((s) => s.name);
      const rows = xLabels.map((_, i) => {
        const obj: Record<string, number> = {};
        for (const s of series) obj[s.name] = Number(s.values[i] ?? 0);
        return obj;
      });
      const stacked = d3.stack<Record<string, number>>().keys(keys)(rows);
      const maxY = d3.max(stacked, (layer) => d3.max(layer, (d) => d[1])) || 1;
      const xScale = d3.scalePoint<string>().domain(xLabels).range([0, w]);
      const yScale = d3.scaleLinear().domain([0, maxY]).nice().range([h, 0]);
      const areaGen = d3
        .area<d3.SeriesPoint<Record<string, number>>>()
        .x((_, i) => xScale(xLabels[i]) ?? 0)
        .y0((d) => yScale(d[0] * t))
        .y1((d) => yScale(d[1] * t));

      return (
        <>
          <line x1={0} y1={h} x2={w} y2={h} stroke="#DADCE0" strokeWidth={2} />
          {stacked.map((layer, idx) => (
            <path key={layer.key} d={areaGen(layer) || ""} fill={PALETTE[idx % PALETTE.length]} fillOpacity={0.75} />
          ))}
          {renderLegend(
            stacked.map((layer, idx) => ({ label: layer.key, color: PALETTE[idx % PALETTE.length] })),
            w,
            h + 48
          )}
        </>
      );
    }

    case "horizontal-bar": {
      const vals = (series[0]?.values || []).map(Number);
      const minVal = Math.min(0, ...vals);
      const maxVal = Math.max(0, ...vals, minVal === 0 ? 1 : 0);
      const yScale = d3.scaleBand<string>().domain(xLabels).range([0, h]).padding(0.28);
      const xScale = d3.scaleLinear().domain([minVal, maxVal]).nice().range([0, w - 96]);
      const xZero = xScale(0);
      return (
        <>
          <line x1={xZero} y1={0} x2={xZero} y2={h} stroke="#DADCE0" strokeWidth={2} />
          {xLabels.map((lbl, i) => {
            const v = vals[i] ?? 0;
            const targetX = xScale(v);
            const barW = Math.abs(targetX - xZero) * t;
            const barX = v >= 0 ? xZero : xZero - barW;
            const y = yScale(lbl) ?? 0;
            const bh = yScale.bandwidth();
            const color = v < 0 ? "#EA4335" : PALETTE[i % PALETTE.length];
            const labelX = v >= 0 ? barX + barW + 10 : Math.max(4, barX - 8);
            const anchor = v >= 0 ? "start" : "end";
            return (
              <g key={lbl + i}>
                <text x={-10} y={y + bh / 2 + 6} textAnchor="end" fontSize={18} fill="#1F1F1F">
                  {lbl.slice(0, 14)}
                </text>
                <rect x={barX} y={y} width={Math.max(4, barW)} height={bh} rx={8} fill={color} />
                <text x={labelX} y={y + bh / 2 + 6} textAnchor={anchor} fontSize={20} fontWeight={700} fill="#1F1F1F">
                  {formatCompactValue(v, unit)}
                </text>
              </g>
            );
          })}
        </>
      );
    }

    case "grouped-bar": {
      const allVals = series.flatMap((s) => s.values.map(Number)).filter(Number.isFinite);
      const minVal = Math.min(0, ...allVals);
      const maxVal = Math.max(0, ...allVals, minVal === 0 ? 1 : 0);
      const x0 = d3.scaleBand<string>().domain(xLabels).range([0, w]).padding(0.22);
      const x1 = d3.scaleBand<string>().domain(series.map((s) => s.name)).range([0, x0.bandwidth()]).padding(0.08);
      const yScale = d3.scaleLinear().domain([minVal, maxVal]).nice().range([h, 0]);
      const yZero = yScale(0);
      return (
        <>
          <line x1={0} y1={yZero} x2={w} y2={yZero} stroke="#DADCE0" strokeWidth={2} />
          {xLabels.map((lbl, i) => (
            <g key={lbl + i} transform={`translate(${x0(lbl) ?? 0}, 0)`}>
              {series.map((s, si) => {
                const v = Number(s.values[i] ?? 0);
                const rawH = Math.abs(yScale(v) - yZero) * t;
                const y = v >= 0 ? yZero - rawH : yZero;
                return (
                  <rect
                    key={s.name}
                    x={x1(s.name) ?? 0}
                    y={y}
                    width={x1.bandwidth()}
                    height={Math.max(2, rawH)}
                    rx={6}
                    fill={PALETTE[si % PALETTE.length]}
                  />
                );
              })}
              <text x={x0.bandwidth() / 2} y={h + 26} textAnchor="middle" fontSize={18} fill="#5F6368">
                {lbl.slice(0, 14)}
              </text>
            </g>
          ))}
          {renderLegend(
            series.map((s, si) => ({ label: s.name, color: PALETTE[si % PALETTE.length] })),
            w,
            h + 52
          )}
        </>
      );
    }

    case "stacked-bar": {
      const keys = series.map((s) => s.name);
      const rows = xLabels.map((_, i) => {
        const obj: Record<string, number> = {};
        for (const s of series) obj[s.name] = Number(s.values[i] ?? 0);
        return obj;
      });
      const stacked = d3.stack<Record<string, number>>().keys(keys)(rows);
      const maxY = d3.max(stacked, (layer) => d3.max(layer, (d) => d[1])) || 1;
      const xScale = d3.scaleBand<string>().domain(xLabels).range([0, w]).padding(0.28);
      const yScale = d3.scaleLinear().domain([0, maxY]).nice().range([h, 0]);
      return (
        <>
          <line x1={0} y1={h} x2={w} y2={h} stroke="#DADCE0" strokeWidth={2} />
          {stacked.map((layer, si) =>
            layer.map((d, i) => {
              const y0 = yScale(d[0] * t);
              const y1 = yScale(d[1] * t);
              return (
                <rect
                  key={`${layer.key}-${i}`}
                  x={xScale(xLabels[i]) ?? 0}
                  y={y1}
                  width={xScale.bandwidth()}
                  height={Math.max(1, y0 - y1)}
                  fill={PALETTE[si % PALETTE.length]}
                />
              );
            })
          )}
          {xLabels.map((lbl, i) => (
            <text
              key={lbl + i}
              x={(xScale(lbl) ?? 0) + xScale.bandwidth() / 2}
              y={h + 26}
              textAnchor="middle"
              fontSize={18}
              fill="#5F6368"
            >
              {lbl.slice(0, 14)}
            </text>
          ))}
          {renderLegend(
            stacked.map((layer, si) => ({ label: layer.key, color: PALETTE[si % PALETTE.length] })),
            w,
            h + 52
          )}
        </>
      );
    }

    case "donut": {
      const vals = (series[0]?.values || []).map((v) => Math.max(0, Number(v)));
      const radius = Math.min(w, h) * 0.4;
      const pie = d3.pie<number>().sort(null)(vals);
      const arc = d3.arc<d3.PieArcDatum<number>>().innerRadius(radius * 0.56).outerRadius(radius);
      return (
        <>
          <g transform={`translate(${w / 2}, ${h / 2 - 10})`}>
            {pie.map((slice, i) => {
              const animSlice = { ...slice, endAngle: slice.startAngle + (slice.endAngle - slice.startAngle) * t };
              return (
                <path key={i} d={arc(animSlice) || ""} fill={PALETTE[i % PALETTE.length]} stroke="#FFFFFF" strokeWidth={3} />
              );
            })}
          </g>
          {renderLegend(
            xLabels.slice(0, 6).map((lbl, i) => ({
              label: `${lbl.slice(0, 10)} (${formatCompactValue(vals[i] ?? 0, unit)})`,
              color: PALETTE[i % PALETTE.length],
            })),
            w,
            h + 36
          )}
        </>
      );
    }

    case "scatter": {
      const pts = chart.points || [];
      const xScale = d3.scaleLinear().domain(d3.extent(pts, (p) => p.x) as [number, number]).nice().range([0, w]);
      const yScale = d3.scaleLinear().domain(d3.extent(pts, (p) => p.y) as [number, number]).nice().range([h, 0]);
      return (
        <>
          <line x1={0} y1={h} x2={w} y2={h} stroke="#DADCE0" strokeWidth={2} />
          <line x1={0} y1={0} x2={0} y2={h} stroke="#DADCE0" strokeWidth={2} />
          {pts.map((p, i) => (
            <g key={i}>
              <circle cx={xScale(p.x)} cy={yScale(p.y)} r={9 * t} fill={PALETTE[i % PALETTE.length]} fillOpacity={0.85} />
              {p.label && (
                <text x={xScale(p.x) + 12} y={yScale(p.y) + 5} fontSize={16} fill="#3C4043">
                  {p.label.slice(0, 14)}
                </text>
              )}
            </g>
          ))}
        </>
      );
    }

    case "heatmap": {
      const mat = chart.matrix || [];
      const rowLabels = series.map((s) => s.name);
      const flat = mat.flat().map(Number);
      const colorScale = d3.scaleSequential(d3.interpolateBlues).domain([Math.min(...flat, 0), Math.max(...flat, 1)]);
      const xScale = d3.scaleBand<string>().domain(xLabels).range([0, w]).padding(0.06);
      const yScale = d3.scaleBand<string>().domain(rowLabels).range([0, h]).padding(0.06);
      return (
        <>
          {mat.map((row, ri) =>
            row.map((val, ci) => (
              <rect
                key={`${ri}-${ci}`}
                x={xScale(xLabels[ci]) ?? 0}
                y={yScale(rowLabels[ri]) ?? 0}
                width={xScale.bandwidth()}
                height={yScale.bandwidth()}
                rx={6}
                fill={colorScale(Number(val) * t)}
              />
            ))
          )}
        </>
      );
    }

    case "waterfall": {
      const vals = (series[0]?.values || []).map(Number);
      let running = 0;
      const steps = vals.map((v, i) => {
        const isLast = i === vals.length - 1;
        const start = isLast ? 0 : running;
        const end = isLast ? v : running + v;
        if (!isLast) running = end;
        return { label: xLabels[i] || "", start, end, v, isLast };
      });
      const allBounds = steps.flatMap((s) => [s.start, s.end]);
      const minY = Math.min(0, ...allBounds);
      const maxY = Math.max(0, ...allBounds, minY === 0 ? 1 : 0);
      const xScale = d3.scaleBand<string>().domain(xLabels).range([0, w]).padding(0.28);
      const yScale = d3.scaleLinear().domain([minY, maxY]).nice().range([h, 0]);
      const yZero = yScale(0);
      return (
        <>
          <line x1={0} y1={yZero} x2={w} y2={yZero} stroke="#DADCE0" strokeWidth={2} />
          {steps.map((s, i) => {
            const top = yScale(Math.max(s.start, s.end));
            const bot = yScale(Math.min(s.start, s.end));
            const bh = (bot - top) * t;
            const fill = s.isLast ? "#4285F4" : s.v >= 0 ? "#34A853" : "#EA4335";
            return (
              <g key={s.label + i}>
                <rect x={xScale(s.label) ?? 0} y={bot - bh} width={xScale.bandwidth()} height={Math.max(4, bh)} rx={8} fill={fill} />
                <text
                  x={(xScale(s.label) ?? 0) + xScale.bandwidth() / 2}
                  y={bot - bh - 10}
                  textAnchor="middle"
                  fontSize={20}
                  fontWeight={700}
                  fill="#1F1F1F"
                >
                  {formatCompactValue(s.v, unit)}
                </text>
                <text
                  x={(xScale(s.label) ?? 0) + xScale.bandwidth() / 2}
                  y={h + 26}
                  textAnchor="middle"
                  fontSize={18}
                  fill="#5F6368"
                >
                  {s.label.slice(0, 14)}
                </text>
              </g>
            );
          })}
        </>
      );
    }

    case "histogram":
    case "bar":
    default: {
      const vals = (chart.bins || series[0]?.values || []).map(Number);
      const labels = xLabels.length ? xLabels : vals.map((_, i) => String(i + 1));
      const minVal = Math.min(0, ...vals);
      const maxVal = Math.max(0, ...vals, minVal === 0 ? 1 : 0);
      const xScale = d3
        .scaleBand<string>()
        .domain(labels)
        .range([0, w])
        .padding(chart.type === "histogram" ? 0.08 : 0.32);
      const yScale = d3.scaleLinear().domain([minVal, maxVal]).nice().range([h, 0]);
      const yZero = yScale(0);
      return (
        <>
          <line x1={0} y1={yZero} x2={w} y2={yZero} stroke="#DADCE0" strokeWidth={2} />
          {vals.map((v, i) => {
            const rawH = Math.abs(yScale(v) - yZero) * t;
            const y = v >= 0 ? yZero - rawH : yZero;
            const x = xScale(labels[i]) ?? 0;
            const bw = xScale.bandwidth();
            const color = v < 0 ? "#EA4335" : PALETTE[i % PALETTE.length];
            const labelY = v >= 0 ? y - 10 : Math.min(h - 4, y + rawH + 22);
            return (
              <g key={labels[i] + i}>
                <rect x={x} y={y} width={bw} height={Math.max(4, rawH)} rx={8} fill={color} />
                <text x={x + bw / 2} y={labelY} textAnchor="middle" fontSize={20} fontWeight={700} fill="#1F1F1F">
                  {formatCompactValue(v, unit)}
                </text>
                <text x={x + bw / 2} y={h + 26} textAnchor="middle" fontSize={18} fill="#5F6368">
                  {labels[i].slice(0, 14)}
                </text>
              </g>
            );
          })}
        </>
      );
    }
  }
}
