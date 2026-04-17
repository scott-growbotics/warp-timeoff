import React from "react";
import { AbsoluteFill, Sequence } from "remotion";
import { TitleCard } from "./components/TitleCard";
import { Scene } from "./components/Scene";
import { COLORS, FPS, TIMELINE } from "./constants";

export const Demo: React.FC = () => {
  let cursor = 0;
  return (
    <AbsoluteFill style={{ background: COLORS.bg }}>
      {TIMELINE.map((spec) => {
        const from = cursor;
        const dur = Math.round(spec.durationSec * FPS);
        cursor += dur;
        return (
          <Sequence key={spec.id} from={from} durationInFrames={dur} layout="none">
            {spec.id === "intro" || spec.id === "outro" ? (
              <TitleCard variant={spec.id} captions={spec.callouts.map((c) => c.text)} />
            ) : (
              <Scene spec={spec} />
            )}
          </Sequence>
        );
      })}
    </AbsoluteFill>
  );
};
