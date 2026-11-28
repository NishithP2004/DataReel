import React from "react";
import { fitText } from "@remotion/layout-utils";
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Chart } from "./Chart";
import { SourceChip } from "./SourceChip";
import { fillPlaceholders, type ChartSpec, type Fact, type SceneSpec } from "./format";

const FONT_STACK =
  '"Inter", "Noto Sans", "Noto Sans Devanagari", "Noto Sans Tamil", "Noto Sans Telugu", ' +
  '"Noto Sans Kannada", "Noto Sans Bengali", "Noto Sans Gujarati", "Noto Sans Malayalam", ' +
  '"Noto Sans Gurmukhi", "Noto Sans Oriya", "Noto Sans Arabic", "Noto Sans Thai", ' +
  '"Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Sans CJK KR", "DejaVu Sans", sans-serif';

type SceneProps = {
  scene: SceneSpec;
  facts: Fact[];
  charts: ChartSpec[];
  sourceLabels?: Record<string, string>;
  availableImages?: number[];
  availableBroll?: number[];
  disclaimer: string;
  isVertical: boolean;
};

function fittedFontSize(text: string, withinWidth: number, maxLines: number, minSize: number, maxSize: number): number {
  if (!text) return maxSize;
  const approxPerLine = Math.max(1, Math.ceil(text.length / maxLines));
  const sampleLine = text.slice(0, approxPerLine);
  try {
    const fitted = fitText({
      text: sampleLine,
      withinWidth,
      fontFamily: FONT_STACK,
      fontWeight: 700,
    });
    return Math.max(minSize, Math.min(maxSize, Math.floor(fitted.fontSize)));
  } catch {
    return Math.max(minSize, Math.min(maxSize, Math.floor((withinWidth / approxPerLine) * 1.6)));
  }
}

export const Scene: React.FC<SceneProps> = ({
  scene,
  facts,
  charts,
  sourceLabels,
  availableImages = [],
  availableBroll = [],
  disclaimer,
  isVertical,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();

  const opacity = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });
  const translateY = interpolate(frame, [0, 15], [20, 0], { extrapolateRight: "clamp" });

  const factsById = Object.fromEntries(facts.map((f) => [f.id, f]));
  const sourceIds: string[] = [];
  for (const fid of scene.fact_ids || []) {
    for (const sid of factsById[fid]?.source_ids || []) {
      sourceIds.push(sid);
    }
  }

  const chart = scene.chart_id ? charts.find((c) => c.id === scene.chart_id) : undefined;
  const brollId = !chart
    ? availableBroll.includes(scene.id)
      ? scene.id
      : scene.visual === "broll" && availableBroll.length > 0
        ? availableBroll[0]
        : undefined
    : undefined;
  const hasBroll = brollId !== undefined;
  const hasImage = !chart && !hasBroll && availableImages.includes(scene.id);
  const hasVisual = Boolean(chart || hasBroll || hasImage);

  const headline = fillPlaceholders(scene.on_screen_text, facts);
  const caption = fillPlaceholders(scene.narration, facts);

  // Safe areas: 9:16 (96 top / 72 bottom / 64 sides), 16:9 (64 top / 56 bottom / 96 sides)
  const padTop = isVertical ? 96 : 64;
  const padBottom = isVertical ? 72 : 56;
  const padSide = isVertical ? 64 : 96;
  const innerW = width - padSide * 2;
  const innerH = height - padTop - padBottom;

  const textColW = !isVertical && hasVisual ? Math.floor(innerW * 0.42) : innerW;
  const headlineSize = fittedFontSize(headline, textColW, 3, 28, isVertical ? 60 : 54);
  const captionSize = fittedFontSize(caption, textColW, 4, 18, hasVisual ? 30 : 36);

  const chartW = isVertical ? innerW : Math.floor(innerW * 0.54);
  const chartH = isVertical ? Math.min(620, Math.floor(innerH * 0.42)) : Math.min(560, Math.floor(innerH * 0.68));

  const clampStyle = (lines: number): React.CSSProperties => ({
    display: "-webkit-box",
    WebkitLineClamp: lines,
    WebkitBoxOrient: "vertical",
    overflow: "hidden",
  });

  const renderVisualMedia = (mediaWidth: string) => (
    <>
      {chart && <Chart chart={chart} width={chartW} height={chartH} />}
      {hasBroll && (
        <OffthreadVideo
          src={staticFile(`broll_${brollId}.mp4`)}
          muted
          style={{ width: mediaWidth, maxHeight: chartH, objectFit: "cover", borderRadius: 24 }}
        />
      )}
      {hasImage && (
        <Img
          src={staticFile(`img_${scene.id}.png`)}
          style={{ width: mediaWidth, maxHeight: chartH, objectFit: "cover", borderRadius: 24 }}
        />
      )}
    </>
  );

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#FFFFFF",
        color: "#1F1F1F",
        fontFamily: FONT_STACK,
        padding: `${padTop}px ${padSide}px ${padBottom}px`,
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          height: 14,
          background: "linear-gradient(90deg, #4285F4, #9B72CB, #D96570)",
        }}
      />

      <Audio src={staticFile(`voice_${scene.id}.wav`)} />

      <div style={{ fontSize: 26, fontWeight: 700, color: "#4285F4" }}>DataReel</div>

      {!isVertical && hasVisual ? (
        <div
          style={{
            display: "flex",
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 40,
            flex: 1,
            minHeight: 0,
          }}
        >
          <div style={{ width: chartW, display: "flex", justifyContent: "center", alignItems: "center" }}>
            {renderVisualMedia("100%")}
          </div>
          <div
            style={{
              width: textColW,
              opacity,
              transform: `translateY(${translateY}px)`,
              display: "flex",
              flexDirection: "column",
              gap: 22,
            }}
          >
            <h1 style={{ margin: 0, fontSize: headlineSize, lineHeight: 1.15, ...clampStyle(3) }}>{headline}</h1>
            <p style={{ margin: 0, fontSize: captionSize, lineHeight: 1.4, color: "#3C4043", ...clampStyle(4) }}>
              {caption}
            </p>
          </div>
        </div>
      ) : (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: 28,
            flex: 1,
            minHeight: 0,
            opacity,
            transform: `translateY(${translateY}px)`,
          }}
        >
          <h1 style={{ margin: 0, fontSize: headlineSize, lineHeight: 1.15, ...clampStyle(3) }}>{headline}</h1>
          {hasVisual && <div style={{ display: "flex", justifyContent: "center" }}>{renderVisualMedia("88%")}</div>}
          <p style={{ margin: 0, fontSize: captionSize, lineHeight: 1.4, color: "#3C4043", ...clampStyle(4) }}>
            {caption}
          </p>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <SourceChip sourceIds={sourceIds} sourceLabels={sourceLabels} />
        <div style={{ fontSize: 19, color: "#5F6368" }}>{disclaimer}</div>
      </div>
    </AbsoluteFill>
  );
};
