import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import { COLORS, FONTS, Step } from "../constants";

/** Pixel height of one output line. fontSize × lineHeight. */
export const TERM_LINE_HEIGHT = 18 * 1.55;  // 27.9px

/** Approximate width of one monospace character at fontSize 18. */
export const TERM_CHAR_WIDTH = 10.83;

/** Vertical padding inside the terminal body. */
export const TERM_BODY_PADDING_TOP = 22;

type Props = {
  steps: Step[];
  typeCps?: number;
  commandPauseSec?: number;
  outputRevealSec?: number;
  outputHoldSec?: number;
  maxVisibleLines?: number;
  title?: string;
};

/**
 * One step at a time: type the command, reveal its captured output,
 * hold, then clear for the next step. Output may contain ANSI SGR
 * sequences (the CLI's `--format pretty` mode) which are rendered as
 * real colors/weights.
 */
export const Terminal: React.FC<Props> = ({
  steps,
  typeCps = 70,
  commandPauseSec = 0.25,
  outputRevealSec = 0.55,
  outputHoldSec = 2.4,
  maxVisibleLines = 22,
  title = "warp-timeoff — zsh",
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  type Window = { step: Step; start: number; typingEnd: number; revealStart: number; revealEnd: number; end: number };
  const windows: Window[] = [];
  let cursor = 0;
  for (const step of steps) {
    const start = cursor;
    const typingEnd = start + step.cmd.length / typeCps;
    const revealStart = typingEnd + commandPauseSec;
    const revealEnd = revealStart + outputRevealSec;
    const end = revealEnd + outputHoldSec;
    windows.push({ step, start, typingEnd, revealStart, revealEnd, end });
    cursor = end;
  }

  let active: Window | null = null;
  let activeIdx = -1;
  for (let i = 0; i < windows.length; i++) {
    if (t >= windows[i].start) {
      active = windows[i];
      activeIdx = i;
    } else break;
  }
  const isLast = activeIdx === windows.length - 1;

  const content = (() => {
    if (!active) return null;
    const typed = Math.min(
      active.step.cmd.length,
      Math.max(0, Math.floor((t - active.start) * typeCps)),
    );
    const cmdText = active.step.cmd.slice(0, typed);
    const showingCursor = t < active.revealStart;

    const outputLines = active.step.out.split("\n");
    let linesToShow = 0;
    if (t >= active.revealStart) {
      const progress = Math.min(
        1,
        (t - active.revealStart) / Math.max(0.001, outputRevealSec),
      );
      linesToShow = Math.ceil(outputLines.length * progress);
    }

    const fadeOutStart = active.end - 0.2;
    const alpha = !isLast && t > fadeOutStart
      ? Math.max(0, 1 - (t - fadeOutStart) / 0.2)
      : 1;

    const idlePrompt = linesToShow >= outputLines.length && t >= active.revealEnd;
    return { cmdText, showingCursor, outputLines, linesToShow, alpha, idlePrompt };
  })();

  return (
    <div style={windowStyle}>
      <div style={titleBarStyle}>
        <div style={{ display: "flex", gap: 8 }}>
          <Dot color="#ff5f57" />
          <Dot color="#febc2e" />
          <Dot color="#28c840" />
        </div>
        <div style={titleTextStyle}>{title}</div>
        <div style={{ width: 52 }} />
      </div>

      <div style={bodyStyle}>
        {content && (
          <div style={{ opacity: content.alpha }}>
            <PromptLine text={content.cmdText} cursor={content.showingCursor} />
            {content.linesToShow > 0 && (
              <OutputBlock
                lines={content.outputLines}
                show={content.linesToShow}
                maxVisible={maxVisibleLines}
              />
            )}
            {content.idlePrompt && <IdlePrompt />}
          </div>
        )}
      </div>
    </div>
  );
};

// ── Subcomponents ──────────────────────────────────────────────────────────
const PromptLine: React.FC<{ text: string; cursor: boolean }> = ({ text, cursor }) => (
  <div style={cmdLineStyle}>
    <span style={{ color: COLORS.prompt, marginRight: 10, fontWeight: 600 }}>$</span>
    <span style={{ color: COLORS.text }}>{text}</span>
    {cursor && <Cursor />}
  </div>
);

const IdlePrompt: React.FC = () => (
  <div style={{ ...cmdLineStyle, marginTop: 10 }}>
    <span style={{ color: COLORS.prompt, marginRight: 10, fontWeight: 600 }}>$</span>
    <Cursor />
  </div>
);

const OutputBlock: React.FC<{
  lines: string[];
  show: number;
  maxVisible: number;
}> = ({ lines, show, maxVisible }) => {
  const windowSize = Math.max(1, maxVisible - 2);
  const end = Math.min(show, lines.length, windowSize);
  const visible = lines.slice(0, end);
  const hasMore = lines.length > windowSize && show >= windowSize;

  return (
    <div style={{ marginTop: 10 }}>
      {visible.map((ln, i) => (
        <div key={i} style={outLineStyle}>
          {renderAnsi(ln)}
        </div>
      ))}
      {hasMore && (
        <div style={{ ...outLineStyle, color: COLORS.subtle, fontStyle: "italic" }}>
          … {lines.length - windowSize} more line{lines.length - windowSize === 1 ? "" : "s"}
        </div>
      )}
    </div>
  );
};

const Dot: React.FC<{ color: string }> = ({ color }) => (
  <div style={{ width: 12, height: 12, borderRadius: 6, background: color }} />
);

const Cursor: React.FC = () => {
  const frame = useCurrentFrame();
  const on = Math.floor(frame / 15) % 2 === 0;
  return (
    <span
      style={{
        display: "inline-block",
        width: 9,
        height: 18,
        marginLeft: 2,
        transform: "translateY(3px)",
        background: on ? COLORS.text : "transparent",
      }}
    />
  );
};

// ── ANSI SGR → React rendering ────────────────────────────────────────────
// Light-theme palette; matches the CLI's pretty-mode output.
const ANSI: Record<number, string> = {
  30: "#171a2b",   // black
  31: "#b42318",   // red
  32: "#16803c",   // green
  33: "#b45309",   // yellow/amber
  34: "#4b5cff",   // blue  (our accent)
  35: "#6d28d9",   // magenta
  36: "#0e7490",   // cyan
  37: "#171a2b",   // white → text
  90: "#8a8fa3",   // bright black (muted)
  91: "#d04a3c",
  92: "#2d9b4f",
  93: "#c96a12",
  94: "#6b7bff",
  95: "#8b5cf6",
  96: "#0fa3a3",
  97: "#171a2b",
};

type Style = { color?: string; bold?: boolean; dim?: boolean; italic?: boolean };

const applyCode = (s: Style, n: number): Style => {
  if (n === 0) return {};
  if (n === 1) return { ...s, bold: true };
  if (n === 2) return { ...s, dim: true };
  if (n === 3) return { ...s, italic: true };
  if (n === 22) return { ...s, bold: false, dim: false };
  if (n === 23) return { ...s, italic: false };
  if (n === 39) return { ...s, color: undefined };
  if (ANSI[n]) return { ...s, color: ANSI[n] };
  return s;
};

const renderAnsi = (line: string): React.ReactNode => {
  if (!line) return " ";
  const parts: React.ReactNode[] = [];
  let style: Style = {};
  let buf = "";
  let key = 0;

  const flush = () => {
    if (!buf) return;
    parts.push(
      <span
        key={key++}
        style={{
          color: style.color ?? COLORS.text,
          fontWeight: style.bold ? 700 : 400,
          opacity: style.dim ? 0.55 : 1,
          fontStyle: style.italic ? "italic" : "normal",
        }}
      >
        {buf}
      </span>,
    );
    buf = "";
  };

  for (let i = 0; i < line.length; ) {
    const ch = line.charCodeAt(i);
    if (ch === 0x1b && line[i + 1] === "[") {
      flush();
      let j = i + 2;
      let code = "";
      while (j < line.length && line[j] !== "m") {
        code += line[j];
        j++;
      }
      for (const c of code.split(";")) {
        style = applyCode(style, parseInt(c || "0", 10));
      }
      i = j + 1;
    } else {
      buf += line[i];
      i++;
    }
  }
  flush();
  return parts.length ? parts : " ";
};

// ── Styles ─────────────────────────────────────────────────────────────────
const windowStyle: React.CSSProperties = {
  width: "100%",
  height: "100%",
  display: "flex",
  flexDirection: "column",
  background: COLORS.surface,
  borderRadius: 14,
  boxShadow:
    "0 1px 3px rgba(15,20,40,0.06), 0 20px 50px rgba(15,20,40,0.10)",
  border: `1px solid ${COLORS.border}`,
  overflow: "hidden",
  fontFamily: FONTS.mono,
};

const titleBarStyle: React.CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "space-between",
  padding: "12px 18px",
  background: COLORS.titleBar,
  borderBottom: `1px solid ${COLORS.borderSoft}`,
};

const titleTextStyle: React.CSSProperties = {
  fontFamily: FONTS.sans,
  fontSize: 14,
  color: COLORS.muted,
  letterSpacing: 0.3,
  fontWeight: 500,
};

const bodyStyle: React.CSSProperties = {
  flex: 1,
  padding: "22px 30px",
  color: COLORS.text,
  fontSize: 18,
  lineHeight: 1.55,
  overflow: "hidden",
};

// Command lines can wrap; output lines must preserve spacing for tables/boxes.
const cmdLineStyle: React.CSSProperties = {
  whiteSpace: "pre-wrap",
  overflowWrap: "break-word",
  fontFamily: FONTS.mono,
};

const outLineStyle: React.CSSProperties = {
  whiteSpace: "pre",
  fontFamily: FONTS.mono,
};
