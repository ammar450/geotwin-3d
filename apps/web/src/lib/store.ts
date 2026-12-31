import { create } from "zustand";
import type { View } from "./camera";
import type { Quality, VizMode } from "./render";
import type { Bounds, Position3, Result } from "./types";

export type Mode = "2d" | "3d" | "split";
export type DrawKind = "distance" | "area" | "height" | "point" | "line" | "polygon";
export type Selection =
  | { type: "asset"; id: string }
  | { type: "dataset"; id: string }
  | { type: "component"; dataset: string; id: string }
  | { type: "feature"; dataset: string; id: string }
  | { type: "defect"; id: string };
export type Panel = "overview" | "view" | "layers" | "assets" | "inspect" | "analysis" | "jobs" | "assistant";

export interface Drawing {
  kind: DrawKind;
  points: Position3[];
  /** Set for shapes a form asked for. Measurements have none and stay on screen. */
  done?: (points: Position3[]) => void;
  finished: boolean;
}

interface Command {
  label: string;
  undo: () => unknown;
  redo: () => unknown;
}

export interface Clip {
  enabled: boolean;
  /** Height of a horizontal cut in metres, or null for none. */
  top: number | null;
  /** Vertical cut: direction it faces (degrees) and offset from the centre (metres). */
  azimuth: number | null;
  offset: number;
}

interface State {
  mode: Mode;
  panel: Panel;
  selection: Selection | null;
  checked: string[];
  drawing: Drawing | null;
  view: (View & { source: string }) | null;
  target: { bounds: Bounds; n: number } | null;
  cursor: Position3 | null;
  /** "auto", "natural", "none", "ion" or the id of a map from the server. */
  basemap: string;
  basemapOpacity: number;
  viz: VizMode;
  quality: Quality;
  sun: boolean;
  /** Compass direction the light comes from. */
  sunFrom: number;
  exaggeration: number;
  /** Full-screen view without tools, for showing results to others. */
  presenting: boolean;
  orbit: boolean;
  google: boolean;
  /** Metres that Google's tiles, which use ellipsoidal heights, are lowered to meet the project's heights. */
  googleDrop: number;
  terrain: "auto" | "level" | "ellipsoid" | string;
  clip: Clip;
  survey: string | null;
  compare: { before: string; after: string; position: number } | null;
  result: Result | null;
  synced: boolean;
  notice: { text: string; kind: "info" | "error"; n: number } | null;
  past: Command[];
  future: Command[];
  set: (s: Partial<State>) => void;
  select: (s: Selection | null) => void;
  draw: (kind: DrawKind, done?: Drawing["done"]) => void;
  addPoint: (p: Position3) => void;
  removePoint: () => void;
  finishDrawing: () => void;
  cancelDrawing: () => void;
  flyTo: (b: Bounds | null | undefined) => void;
  notify: (text: string, kind?: "info" | "error") => void;
  did: (c: Command) => void;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  reset: () => void;
}

const NEEDED: Record<DrawKind, number> = { point: 1, height: 2, distance: 2, line: 2, area: 3, polygon: 3 };
/** These finish by themselves once they have enough points. */
const FIXED = new Set<DrawKind>(["point", "height"]);
let counter = 0;

const initial = {
  mode: "3d" as Mode,
  panel: "layers" as Panel,
  selection: null,
  checked: [],
  drawing: null,
  view: null,
  target: null,
  cursor: null,
  basemap: "auto",
  basemapOpacity: 1,
  viz: "engineering" as VizMode,
  quality: "auto" as Quality,
  sun: false,
  sunFrom: 225,
  exaggeration: 1,
  presenting: false,
  orbit: false,
  google: false,
  googleDrop: 0,
  terrain: "auto",
  clip: { enabled: false, top: null, azimuth: null, offset: 0 },
  survey: null,
  compare: null,
  result: null,
  synced: true,
  notice: null,
  past: [],
  future: [],
};

export const useStore = create<State>()((set, get) => ({
  ...initial,
  set: (s) => set(s),
  reset: () => set(initial),
  select: (selection) => set({ selection }),
  draw: (kind, done) => {
    // Google's terms allow its tiles as a picture only, and its heights are not the project's.
    if (get().google) return get().notify("Switch off the Google view before drawing or measuring");
    set({ drawing: { kind, points: [], done, finished: false } });
  },
  addPoint: (p) => {
    const d = get().drawing;
    if (!d) return;
    // A click after a finished measurement starts the next one.
    const points = d.finished ? [p] : [...d.points, p];
    set({ drawing: { ...d, points, finished: false } });
    if (FIXED.has(d.kind) && points.length >= NEEDED[d.kind]) get().finishDrawing();
  },
  removePoint: () => {
    const d = get().drawing;
    if (d) set({ drawing: { ...d, points: d.points.slice(0, -1), finished: false } });
  },
  finishDrawing: () => {
    const d = get().drawing;
    if (!d) return;
    // A double click delivers its position twice.
    const points = d.points.filter((p, i) => i === 0 || p.some((v, k) => v !== d.points[i - 1]![k]));
    if (points.length < NEEDED[d.kind]) {
      get().notify(`Set at least ${NEEDED[d.kind]} points`);
      return;
    }
    if (d.done) {
      set({ drawing: null });
      d.done(points);
    } else set({ drawing: { ...d, points, finished: true } });
  },
  cancelDrawing: () => set({ drawing: null }),
  flyTo: (bounds) => bounds && set({ target: { bounds, n: ++counter } }),
  notify: (text, kind = "info") => set({ notice: { text, kind, n: ++counter } }),
  did: (c) => set((s) => ({ past: [...s.past.slice(-49), c], future: [] })),
  undo: async () => {
    const c = get().past.at(-1);
    if (!c) return;
    set((s) => ({ past: s.past.slice(0, -1) }));
    try {
      await c.undo();
      set((s) => ({ future: [...s.future, c] }));
      get().notify(`Undone: ${c.label}`);
    } catch (e) {
      get().notify(`Could not undo: ${(e as Error).message}`, "error");
    }
  },
  redo: async () => {
    const c = get().future.at(-1);
    if (!c) return;
    set((s) => ({ future: s.future.slice(0, -1) }));
    try {
      await c.redo();
      set((s) => ({ past: [...s.past, c] }));
      get().notify(`Redone: ${c.label}`);
    } catch (e) {
      get().notify(`Could not redo: ${(e as Error).message}`, "error");
    }
  },
}));

/** Personal display settings survive a reload. Everything else belongs to the project. */
const KEPT = ["basemap", "basemapOpacity", "quality", "sun", "sunFrom"] as const;
const KEY = "geotwin.display";

export function restoreDisplay() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}") as Record<string, unknown>;
    const ok = Object.fromEntries(KEPT.filter((k) => typeof saved[k] === typeof initial[k]).map((k) => [k, saved[k]]));
    useStore.setState(ok as Partial<State>);
  } catch {
    localStorage.removeItem(KEY);
  }
  return useStore.subscribe((s, old) => {
    if (KEPT.some((k) => s[k] !== old[k])) localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(KEPT.map((k) => [k, s[k]]))));
  });
}
