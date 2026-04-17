import React from "react";
import { Composition } from "remotion";
import { Demo } from "./Composition";
import { FPS, HEIGHT, TOTAL_DURATION_FRAMES, WIDTH } from "./constants";

export const Root: React.FC = () => (
  <>
    <Composition
      id="Demo"
      component={Demo}
      durationInFrames={TOTAL_DURATION_FRAMES}
      fps={FPS}
      width={WIDTH}
      height={HEIGHT}
    />
  </>
);
