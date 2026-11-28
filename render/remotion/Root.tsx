import React from "react";
import { getAudioDurationInSeconds } from "@remotion/media-utils";
import { Audio, Composition, Series, staticFile } from "remotion";
import { Scene } from "./Scene";
import type { ManifestProps } from "./format";

const FPS = 30;
const AUDIO_TAIL_SECONDS = 0.3;

const DataReelVideo: React.FC<ManifestProps & { isVertical: boolean }> = ({
  storyboard,
  facts,
  charts = [],
  sources = [],
  scene_audio_seconds = {},
  scene_durations = {},
  available_images = [],
  available_broll = [],
  has_music = false,
  disclaimer = "Educational explainer using public data. Not investment advice. Past returns do not guarantee future returns.",
  isVertical,
}) => {
  const scenes = storyboard?.scenes || [];
  const sourceLabels = Object.fromEntries(sources.map((s) => [s.id, s.title || s.id]));
  return (
    <>
      {has_music && <Audio src={staticFile("music.mp3")} volume={0.15} />}
      <Series>
        {scenes.map((scene) => {
          const key = String(scene.id);
          const sec = scene_durations[key] ?? scene_audio_seconds[key] ?? scene.seconds ?? 5;
          const frames = Math.max(FPS * 2, Math.ceil(Number(sec) * FPS));
          return (
            <Series.Sequence key={scene.id} durationInFrames={frames}>
              <Scene
                scene={scene}
                facts={facts || []}
                charts={charts}
                sourceLabels={sourceLabels}
                availableImages={available_images}
                availableBroll={available_broll}
                disclaimer={disclaimer}
                isVertical={isVertical}
              />
            </Series.Sequence>
          );
        })}
      </Series>
    </>
  );
};

async function resolveMetadata({ props }: { props: ManifestProps }) {
  const scenes = props?.storyboard?.scenes || [];
  const known = props?.scene_audio_seconds || {};
  const sceneDurations: Record<string, number> = {};
  let totalFrames = 0;

  for (const scene of scenes) {
    const key = String(scene.id);
    let sec = Number(known[key]);
    if (!Number.isFinite(sec) || sec <= 0) {
      try {
        sec = (await getAudioDurationInSeconds(staticFile(`voice_${scene.id}.wav`))) + AUDIO_TAIL_SECONDS;
      } catch {
        sec = Number(scene.seconds) || 5;
      }
    }
    sceneDurations[key] = sec;
    totalFrames += Math.max(FPS * 2, Math.ceil(sec * FPS));
  }

  return {
    durationInFrames: Math.max(FPS * 3, totalFrames),
    props: {
      ...props,
      scene_durations: sceneDurations,
    },
  };
}

const emptyProps: ManifestProps = {
  storyboard: { title: "DataReel", hook: "", scenes: [], cta: "" },
  facts: [],
  charts: [],
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Reel"
        component={(props: ManifestProps) => <DataReelVideo {...props} isVertical={true} />}
        durationInFrames={FPS * 10}
        fps={FPS}
        width={1080}
        height={1920}
        defaultProps={emptyProps}
        calculateMetadata={resolveMetadata}
      />
      <Composition
        id="Explainer"
        component={(props: ManifestProps) => <DataReelVideo {...props} isVertical={false} />}
        durationInFrames={FPS * 10}
        fps={FPS}
        width={1920}
        height={1080}
        defaultProps={emptyProps}
        calculateMetadata={resolveMetadata}
      />
    </>
  );
};
