import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { Callout, COLORS, FONTS } from "../constants";
import { TERM_CHAR_WIDTH, TERM_LINE_HEIGHT } from "./Terminal";

type Props = {
  callouts: Callout[];
  durationFrames: number;
  leadInFrames?: number;
  outputArea: { top: number; left: number; width: number; height: number };
  outputLines: string[];
  terminalRect: { top: number; left: number; width: number; height: number };
};

/**
 * Per callout:
 *   - Content-width border rectangle around highlighted output lines
 *   - Four dim rects washing out everything outside the highlight
 *   - Straight vertical connector line from the highlight box to a caption pill
 *   - Caption pill sitting below (or above) the highlight
 *
 * For highlight: null callouts, just the pill centered below the terminal.
 */
export const CalloutOverlay: React.FC<Props> = ({
  callouts,
  durationFrames,
  leadInFrames = 20,
  outputArea,
  outputLines,
  terminalRect,
}) => {
  const frame = useCurrentFrame();

  if (callouts.length === 0) return null;

  const usable = Math.max(1, durationFrames - leadInFrames);
  const perCallout = usable / callouts.length;
  const t = Math.max(0, frame - leadInFrames);
  const idx = Math.min(Math.floor(t / perCallout), callouts.length - 1);
  const intoCallout = t - idx * perCallout;

  const callout = callouts[idx];
  // Default to highlighting first 1-2 lines if not specified
  const effectiveHl = callout.highlight ?? [
    1,
    Math.min(2, Math.max(1, outputLines.length)),
  ];

  // ── Animation ────────────────────────────────────────────────────
  const FADE = 8;
  const isLast = idx === callouts.length - 1;

  const fadeIn = interpolate(intoCallout, [0, FADE], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const fadeOut = isLast
    ? 1
    : interpolate(
        intoCallout,
        [perCallout - FADE - 6, perCallout - 6],
        [1, 0],
        { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
      );
  const alpha = Math.min(fadeIn, fadeOut);

  // ── Highlight geometry ───────────────────────────────────────────
  const [boxTop, boxLeft, boxWidth, boxHeight, boxCenterX, boxCenterY] =
    (() => {
      const [fromLine, toLine] = effectiveHl;
      const hlTop = outputArea.top + (fromLine - 1) * TERM_LINE_HEIGHT;
      const hlBottom = outputArea.top + toLine * TERM_LINE_HEIGHT;
      const hlHeight = hlBottom - hlTop;
      const hlLines = outputLines.slice(fromLine - 1, toLine);
      const maxChars = Math.max(...hlLines.map((l) => stripAnsi(l).length), 1);
      const contentWidth = maxChars * TERM_CHAR_WIDTH + HL_PAD * 2;
      const bTop = hlTop - HL_PAD;
      const bLeft = outputArea.left - HL_PAD;
      return [
        bTop,
        bLeft,
        contentWidth,
        hlHeight + HL_PAD * 2,
        bLeft + contentWidth / 2,
        hlTop + hlHeight / 2,
      ];
    })();

  // Pill placement: right-aligned, below or above highlight
  const outputCenterY = outputArea.top + outputArea.height / 2;
  const pillBelow = boxCenterY < outputCenterY * 1.05;
  const CONNECTOR_LEN = 32;
  const pillLeft = outputArea.left + outputArea.width - PILL_MAX_WIDTH - HL_PAD;
  const pillCenterX = pillLeft + PILL_MAX_WIDTH / 2;
  const pillY = pillBelow
    ? boxTop + boxHeight + CONNECTOR_LEN
    : boxTop - CONNECTOR_LEN - PILL_HEIGHT;

  // Connector: L-shaped elbow from highlight center to right-aligned pill
  const lineY1 = pillBelow ? boxTop + boxHeight : boxTop;
  const lineY2 = pillBelow ? pillY : pillY + PILL_HEIGHT;
  const horizLen = Math.abs(pillCenterX - boxCenterX);
  const vertLen = Math.abs(lineY2 - lineY1);
  const lineLen = horizLen + vertLen;
  const connectorPath = `M ${boxCenterX} ${lineY1} H ${pillCenterX} V ${lineY2}`;

  return (
    <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
      {/* Highlight border rectangle */}
      <div
        style={{
          position: "absolute",
          top: boxTop,
          left: boxLeft,
          width: boxWidth,
          height: boxHeight,
          border: `2px solid ${COLORS.accent}`,
          borderRadius: 6,
          opacity: alpha,
        }}
      />

      {/* Dim rects around highlight */}
      <div
        style={dim(
          outputArea.top,
          outputArea.left,
          outputArea.width,
          Math.max(0, boxTop - outputArea.top),
          alpha,
        )}
      />
      <div
        style={dim(
          boxTop + boxHeight,
          outputArea.left,
          outputArea.width,
          Math.max(
            0,
            outputArea.top + outputArea.height - boxTop - boxHeight,
          ),
          alpha,
        )}
      />
      <div
        style={dim(
          boxTop,
          outputArea.left,
          Math.max(0, boxLeft - outputArea.left),
          boxHeight,
          alpha,
        )}
      />
      <div
        style={dim(
          boxTop,
          boxLeft + boxWidth,
          Math.max(
            0,
            outputArea.left + outputArea.width - boxLeft - boxWidth,
          ),
          boxHeight,
          alpha,
        )}
      />

      {/* Connector line + dot */}
      <svg
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          overflow: "visible",
        }}
      >
        <path
          d={connectorPath}
          stroke={COLORS.accent}
          strokeWidth={1.5}
          fill="none"
          strokeDasharray={lineLen}
          strokeDashoffset={lineLen * (1 - alpha)}
          strokeLinecap="round"
          opacity={alpha}
        />
        <circle
          cx={boxCenterX}
          cy={lineY1}
          r={3}
          fill={COLORS.accent}
          opacity={alpha}
        />
      </svg>

      {/* Caption pill */}
      <div
        style={{
          ...pillStyle,
          position: "absolute",
          top: pillY,
          left: pillLeft,
          width: PILL_MAX_WIDTH,
          opacity: alpha,
        }}
      >
        {callout.text}
      </div>
    </div>
  );
};

// ── Helpers ──────────────────────────────────────────────────────────────────

const stripAnsi = (s: string): string => s.replace(/\x1b\[[0-9;]*m/g, "");

const dim = (
  top: number,
  left: number,
  width: number,
  height: number,
  alpha: number,
): React.CSSProperties => ({
  position: "absolute",
  top,
  left,
  width,
  height,
  background: `rgba(255,255,255,${0.78 * alpha})`,
});

// ── Constants ────────────────────────────────────────────────────────────────
const HL_PAD = 6;
const PILL_HEIGHT = 80;
const PILL_MAX_WIDTH = 560;

const pillStyle: React.CSSProperties = {
  background: "#ffffff",
  border: `1.5px solid ${COLORS.border}`,
  borderRadius: 14,
  padding: "18px 28px",
  color: COLORS.text,
  fontSize: 22,
  fontWeight: 600,
  fontFamily: FONTS.sans,
  lineHeight: 1.35,
  textAlign: "center",
  textWrap: "balance" as React.CSSProperties["textWrap"],
  boxShadow: "0 4px 24px rgba(15,20,40,0.09), 0 1px 4px rgba(15,20,40,0.06)",
};
