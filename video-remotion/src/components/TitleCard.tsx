import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { BRAND, COLORS, FONTS } from "../constants";

type Props = { variant: "intro" | "outro"; captions: string[] };

export const TitleCard: React.FC<Props> = ({ variant, captions }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const appear = spring({ frame, fps, config: { damping: 18 } });
  const titleOpacity = interpolate(appear, [0, 1], [0, 1]);
  const titleShift = interpolate(appear, [0, 1], [16, 0]);

  const outFade = interpolate(
    frame,
    [durationInFrames - 18, durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );

  const [primary, secondary] = captions;

  return (
    <div style={{ ...wrap, opacity: outFade }}>
      <div
        style={{
          ...inner,
          opacity: titleOpacity,
          transform: `translateY(${titleShift}px)`,
        }}
      >
        {variant === "intro" ? (
          <>
            <div style={eyebrow}>{BRAND.eyebrow}</div>
            <div style={title}>{primary ?? BRAND.title}</div>
            {secondary && <div style={subtitle}>{secondary}</div>}
          </>
        ) : (
          <>
            <div style={{ ...title, fontSize: 56 }}>{primary ?? BRAND.closeL1}</div>
            {secondary && <div style={subtitle}>{secondary}</div>}
          </>
        )}
      </div>
    </div>
  );
};

const wrap: React.CSSProperties = {
  position: "absolute",
  inset: 0,
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  background:
    "radial-gradient(ellipse at 50% 35%, #ffffff 0%, #f2f3fa 60%, #eaecf5 100%)",
};

const inner: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  gap: 22,
  padding: "0 120px",
  textAlign: "center",
};

const eyebrow: React.CSSProperties = {
  fontFamily: FONTS.sans,
  fontSize: 20,
  letterSpacing: 6,
  textTransform: "uppercase",
  color: COLORS.accent,
  fontWeight: 700,
};

const title: React.CSSProperties = {
  fontFamily: FONTS.sans,
  fontSize: 88,
  fontWeight: 700,
  color: COLORS.text,
  letterSpacing: -2,
  lineHeight: 1.04,
  maxWidth: 1500,
};

const subtitle: React.CSSProperties = {
  fontFamily: FONTS.sans,
  fontSize: 30,
  color: COLORS.muted,
  maxWidth: 1200,
  lineHeight: 1.35,
  fontWeight: 400,
};
