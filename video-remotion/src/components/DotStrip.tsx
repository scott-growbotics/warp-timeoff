import React from "react";
import { COLORS, TIMELINE } from "../constants";

type Props = { index: number };

/**
 * Six small dots showing section progress. Past = white filled,
 * active = orange filled with glow, future = dim hollow ring.
 */
export const DotStrip: React.FC<Props> = ({ index }) => {
  const total = TIMELINE.filter((s) => s.index !== null).length;

  return (
    <div style={strip}>
      {Array.from({ length: total }).map((_, i) => {
        const isPast = i < index - 1;
        const isActive = i === index - 1;
        return (
          <div
            key={i}
            style={{
              width: DOT_SIZE,
              height: DOT_SIZE,
              borderRadius: DOT_SIZE / 2,
              background: isActive
                ? COLORS.accent
                : isPast
                  ? COLORS.text
                  : "transparent",
              border: !isPast && !isActive
                ? `1px solid ${COLORS.muted}`
                : "none",
              opacity: !isPast && !isActive ? 0.3 : 1,
              boxShadow: isActive
                ? `0 0 8px ${COLORS.accentSoft}`
                : "none",
            }}
          />
        );
      })}
    </div>
  );
};

const DOT_SIZE = 8;

const strip: React.CSSProperties = {
  display: "flex",
  gap: 16,
  justifyContent: "center",
};
