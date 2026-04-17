import scenesData from "./scenes.json";

export const FPS = 30;
export const WIDTH = 1400;
export const HEIGHT = 720;

export type Step = { cmd: string; out: string };
export type SceneKey =
  | "policies"
  | "groupings"
  | "accrual"
  | "lifecycle"
  | "edges"
  | "auditability";

type ScenesFile = { scenes: Record<SceneKey, Step[]> };

export const SCENES = (scenesData as ScenesFile).scenes;

export const COLORS = {
  // Page + surfaces
  bg: "#f7f7fb",
  surface: "#ffffff",
  panel: "#ffffff",
  titleBar: "#eceef4",
  border: "#dbdde6",
  borderSoft: "#e8eaf0",

  // Text
  text: "#171a2b",
  muted: "#5b6076",
  subtle: "#8a8fa3",

  // Accents
  accent: "#4b5cff",
  accentSoft: "#e7ebff",
  prompt: "#4b5cff",

  // JSON syntax
  key: "#6d28d9",
  string: "#16803c",
  number: "#b45309",
  literal: "#be185d",

  // States
  good: "#16803c",
  warn: "#b45309",
  bad: "#b42318",
} as const;

export const FONTS = {
  mono: '"SF Mono", "JetBrains Mono", "Menlo", "Consolas", monospace',
  sans: '"Inter", "SF Pro Display", -apple-system, system-ui, sans-serif',
} as const;

export const BRAND = {
  title: "Employee Time Off Tracking",
  eyebrow: "Product take-home · Warp",
  tagline: "Any policy, any accrual rule, any team.",
  closeL1:
    "JSON everywhere — ready to plug into Employee, Company, and Payroll.",
  closeL2: "Full design in the README. Thanks for watching.",
} as const;

export type Callout = {
  text: string;
  highlight: [number, number] | null;
};

// ── Scene timeline ─────────────────────────────────────────────────────────
export type SceneSpec = {
  id: SceneKey | "intro" | "outro";
  index: number | null; // 1..6 for numbered sections, null for bookends
  title: string; // section chip label
  callouts: Callout[];
  durationSec: number;
};

export const TIMELINE: SceneSpec[] = [
  {
    id: "intro",
    index: null,
    title: "",
    durationSec: 5,
    callouts: [
      { text: BRAND.title, highlight: null },
      { text: BRAND.tagline, highlight: null },
    ],
  },
  {
    id: "policies",
    index: 1,
    title: "Acme sets up their rules",
    durationSec: 15,
    callouts: [
      {
        text: "Acme sets up their time-off rules.",
        highlight: [1, 3],
      },
      {
        text: "Vacation by the month, sick by the hour, wellness with no limit.",
        highlight: [4, 6],
      },
      {
        text: "Three policies, one system.",
        highlight: [4, 6],
      },
    ],
  },
  {
    id: "groupings",
    index: 2,
    title: "Policies get assigned to people",
    durationSec: 14,
    callouts: [
      {
        text: "Each policy gets assigned to the right people.",
        highlight: [1, 3],
      },
      {
        text: "Alice is full-time. Bob works 6-hour days. Cleo joined mid-year.",
        highlight: [4, 8],
      },
      {
        text: "Any grouping — full-time, part-time, contractors, whatever Acme needs.",
        highlight: [4, 8],
      },
    ],
  },
  {
    id: "accrual",
    index: 3,
    title: "Balances build automatically",
    durationSec: 18,
    callouts: [
      {
        text: "Balances build up automatically as time passes.",
        highlight: [1, 3],
      },
      {
        text: "Vacation adds up each month. Sick time lands after every payroll run.",
        highlight: [4, 7],
      },
      {
        text: "Cleo joined in July — she gets a partial year's worth, no extra config.",
        highlight: [6, 6],
      },
    ],
  },
  {
    id: "lifecycle",
    index: 4,
    title: "Alice uses her balance",
    durationSec: 30,
    callouts: [
      {
        text: "Alice has 15 days left and wants a week off in December.",
        highlight: [4, 7],
      },
      {
        text: "She picks her dates — holidays are already excluded.",
        highlight: [4, 7],
      },
      {
        text: "Her balance goes on hold while her manager decides.",
        highlight: [7, 9],
      },
      {
        text: "Approved: the days come off. Denied: they come back.",
        highlight: [4, 7],
      },
    ],
  },
  {
    id: "edges",
    index: 5,
    title: "Real-world cases handled",
    durationSec: 22,
    callouts: [
      {
        text: "Bob requests 3 days — the system knows he works 6-hour days, not 8.",
        highlight: [5, 5],
      },
      {
        text: "Some policies let you go a little negative. Others let unused days roll over.",
        highlight: [4, 7],
      },
      {
        text: "After 3 years, Alice earns more days per year — the policy handles that too.",
        highlight: [4, 7],
      },
    ],
  },
  {
    id: "auditability",
    index: 6,
    title: "When things change",
    durationSec: 18,
    callouts: [
      {
        text: "Acme bumps the vacation rate. Requests already in flight aren't touched.",
        highlight: [4, 7],
      },
      {
        text: "Every version of every policy stays on the record.",
        highlight: [4, 7],
      },
      {
        text: "Every request, approval, and change — fully traceable.",
        highlight: [4, 7],
      },
      {
        text: "The running balance is always calculated fresh, never just stored.",
        highlight: [7, 7],
      },
    ],
  },
  {
    id: "outro",
    index: null,
    title: "",
    durationSec: 8,
    callouts: [
      { text: BRAND.closeL1, highlight: null },
      { text: BRAND.closeL2, highlight: null },
    ],
  },
];

export const TOTAL_DURATION_SEC = TIMELINE.reduce(
  (a, s) => a + s.durationSec,
  0,
);
export const TOTAL_DURATION_FRAMES = Math.round(TOTAL_DURATION_SEC * FPS);
