import React from "react";
import {
  AbsoluteFill,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { COLORS, FONTS, SceneSpec, SCENES, Step } from "../constants";
import { CalloutOverlay } from "./CalloutOverlay";
import { DotStrip } from "./DotStrip";
import { Terminal, TERM_BODY_PADDING_TOP, TERM_LINE_HEIGHT } from "./Terminal";

type Props = { spec: SceneSpec };

export const Scene: React.FC<Props> = ({ spec }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();

  const fadeIn = interpolate(frame, [0, 10], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const fadeOut = interpolate(
    frame,
    [durationInFrames - 12, durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  const opacity = Math.min(fadeIn, fadeOut);

  const steps: Step[] =
    spec.id in SCENES ? SCENES[spec.id as keyof typeof SCENES] : [];
  const hasTerminal = steps.length > 0;

  // Terminal geometry — must match the layout below.
  const { width: canvasWidth, height: canvasHeight } = useVideoConfig();
  const terminalTop = PAD_TOP + DOT_STRIP_HEIGHT + GAP;
  const terminalHeight = canvasHeight - terminalTop - PAD_BOTTOM;
  const terminalRect = {
    top: terminalTop,
    left: PAD_SIDE,
    width: canvasWidth - 2 * PAD_SIDE,
    height: terminalHeight,
  };

  // Output area within the terminal body.
  const titleBarHeight = 37;
  const bodyPadTop = TERM_BODY_PADDING_TOP;
  const bodyPadLeft = 30;
  const cmdLineOffset = TERM_LINE_HEIGHT + 10;
  const outputTop = terminalTop + titleBarHeight + bodyPadTop + cmdLineOffset;
  const outputArea = {
    top: outputTop,
    left: PAD_SIDE + bodyPadLeft,
    width: terminalRect.width - 2 * bodyPadLeft,
    height: terminalHeight - titleBarHeight - bodyPadTop - cmdLineOffset - 40,
  };

  return (
    <AbsoluteFill style={{ background: COLORS.bg, opacity }}>
      <div style={layout}>
        {spec.index !== null && <DotStrip index={spec.index} />}

        <div style={main}>
          {hasTerminal ? (
            <Terminal steps={steps} outputHoldSec={holdFor(spec.id)} />
          ) : (
            <NoTerminalFill title={spec.title} />
          )}
        </div>
      </div>

      {hasTerminal && (
        <CalloutOverlay
          callouts={spec.callouts}
          durationFrames={durationInFrames}
          outputArea={outputArea}
          outputLines={steps.flatMap((s) => s.out.split("\n"))}
          terminalRect={terminalRect}
        />
      )}
    </AbsoluteFill>
  );
};

const holdFor = (id: SceneSpec["id"]): number => {
  if (id === "lifecycle") return 1.9;
  if (id === "edges" || id === "auditability") return 3.8;
  return 2.8;
};

const NoTerminalFill: React.FC<{ title: string }> = ({ title }) => (
  <div
    style={{
      width: "100%",
      minHeight: 560,
      borderRadius: 14,
      border: `1px dashed ${COLORS.border}`,
      background: COLORS.surface,
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      color: COLORS.muted,
      fontFamily: FONTS.sans,
      fontSize: 28,
    }}
  >
    {title}
  </div>
);

// ── Layout constants ──────────────────────────────────────────────────────
const PAD_TOP = 40;
const PAD_SIDE = 60;
const PAD_BOTTOM = 40;
const DOT_STRIP_HEIGHT = 20;
const GAP = 16;

const layout: React.CSSProperties = {
  position: "absolute",
  inset: 0,
  display: "flex",
  flexDirection: "column",
  padding: `${PAD_TOP}px ${PAD_SIDE}px ${PAD_BOTTOM}px`,
  gap: GAP,
};

const main: React.CSSProperties = {
  flex: 1,
  display: "flex",
  alignItems: "stretch",
};
