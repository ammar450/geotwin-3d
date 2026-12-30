"use client";

import { useQueries } from "@tanstack/react-query";
import type { FeatureCollection } from "geojson";
import { useMemo } from "react";
import { api } from "@/lib/api";
import { shownLayers } from "@/lib/geo";
import { useAssetMap, useDatasets, useDefects, useLayers, useProject } from "@/lib/queries";
import { type Selection, useStore } from "@/lib/store";

/** Data both views draw. */
export function useMapData() {
  const project = useProject();
  const datasets = useDatasets().data;
  const layers = useLayers().data;
  const assets = useAssetMap().data;
  const defects = useDefects().data;
  const survey = useStore((s) => s.survey);
  const before = useStore((s) => s.compare?.before);
  const after = useStore((s) => s.compare?.after);
  // A coloured change result replaces the point clouds it was made from.
  const covered = useStore((s) => !!s.result?.artifacts.tileset);
  const shown = useMemo(
    () => shownLayers(layers ?? [], datasets ?? [], survey, before && after ? { before, after } : null).filter((s) => !(covered && s.dataset.kind === "pointcloud")),
    [layers, datasets, survey, before, after, covered],
  );
  return { project, base: `/api/projects/${project.id}`, datasets, shown, assets, defects };
}

/** Vector features as GeoJSON for the 3D view (the 2D view streams vector tiles). */
export function useFeatureCollections(ids: string[]) {
  const project = useProject();
  return useQueries({
    queries: ids.map((id) => ({
      queryKey: ["p", project.id, "features", id],
      queryFn: () => api<FeatureCollection & { total: number }>(`/projects/${project.id}/datasets/${id}/features?limit=5000`),
      staleTime: Infinity,
    })),
    combine: (r) => r.map((x) => x.data ?? null),
  });
}

/** Map objects carry `type|...ids`, which survives every library's picking result. */
export const encode = (s: Selection) => ("dataset" in s ? `${s.type}|${s.dataset}|${s.id}` : `${s.type}|${s.id}`);
export function decode(value: unknown): Selection | null {
  if (typeof value !== "string") return null;
  const [type, a, b] = value.split("|");
  if (!a) return null;
  if (type === "asset" || type === "defect" || type === "dataset") return { type, id: a };
  if ((type === "feature" || type === "component") && b) return { type, dataset: a, id: b };
  return null;
}

export const ROLE_LOOK: Record<string, { color: string; size?: number; width?: number; fill?: number }> = {
  hit: { color: "#00b3a4", size: 12 },
  buffer: { color: "#00b3a4", fill: 0.12, width: 2 },
  area: { color: "#e07b00", fill: 0.1 },
  profile: { color: "#e07b00", width: 4 },
  section: { color: "#e07b00", width: 4 },
  axis: { color: "#1f6fd1", width: 4 },
  shortest: { color: "#c0302b", width: 4 },
  violation: { color: "#c0302b", size: 6 },
  closest: { color: "#ffd23f", size: 13 },
  link: { color: "#1f6fd1", width: 3 },
};
