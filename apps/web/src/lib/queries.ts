"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { FeatureCollection } from "geojson";
import { createContext, useCallback, useContext } from "react";
import { api } from "./api";
import type { MapConfig } from "./render";
import type { Asset, AssetType, Dataset, Defect, Inspection, Job, Layer, Me, Person, Project, ResultBrief, Survey, Task, Template, Tool } from "./types";

export const ProjectContext = createContext<Project | null>(null);
export function useProject(): Project {
  const p = useContext(ProjectContext);
  if (!p) throw new Error("useProject needs a ProjectContext");
  return p;
}

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me"), retry: false, staleTime: 60_000 });

/** GET below the current project. All project data shares the key prefix ["p", id]. */
export function useP<T>(path: string, options: { enabled?: boolean; refetchInterval?: number | false } = {}) {
  const { id } = useProject();
  const [head = ""] = path.split(/[/?]/);
  return useQuery({ queryKey: ["p", id, head, path], queryFn: ({ signal }) => api<T>(`/projects/${id}/${path}`, { signal }), ...options });
}

export function useRefresh() {
  const { id } = useProject();
  const client = useQueryClient();
  return useCallback((...heads: string[]) => Promise.all(heads.map((h) => client.invalidateQueries({ queryKey: ["p", id, h] }))), [client, id]);
}

export const useMapConfig = () => useP<MapConfig>("basemaps");
export function useDatasets() {
  const { id } = useProject();
  return useQuery({
    queryKey: ["p", id, "datasets", "datasets"],
    queryFn: ({ signal }) => api<Dataset[]>(`/projects/${id}/datasets`, { signal }),
    // The list and the jobs are read separately, so the end of an import could be missed in between.
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === "pending" || d.status === "processing") ? 5000 : false),
  });
}
export const useLayers = () => useP<Layer[]>("layers");
export const useSurveys = () => useP<Survey[]>("surveys");
export const useTypes = () => useP<AssetType[]>("asset-types");
export const useTemplates = () => useP<Template[]>("inspection-templates");
export const usePeople = () => useP<Person[]>("people");
export const useAssetMap = () => useP<FeatureCollection>("assets.geojson");
export const useAsset = (id: string | null) => useP<Asset>(`assets/${id}`, { enabled: !!id });
export const useInspections = (asset?: string) => useP<Inspection[]>(`inspections${asset ? `?asset_id=${asset}` : ""}`);
export const useDefects = (asset?: string) => useP<Defect[]>(`defects${asset ? `?asset_id=${asset}` : ""}`);
export const useTasks = (asset?: string) => useP<Task[]>(`tasks${asset ? `?asset_id=${asset}` : ""}`);
export const useTools = () => useP<Tool[]>("analysis/tools");
export const useResults = () => useP<ResultBrief[]>("results");

export function useJobs() {
  const { id } = useProject();
  return useQuery({
    queryKey: ["p", id, "jobs", "jobs"],
    queryFn: () => api<Job[]>(`/projects/${id}/jobs`),
    // Poll quickly only while something is running.
    refetchInterval: (q) => (q.state.data?.some((j) => j.status === "queued" || j.status === "running") ? 1500 : 15_000),
  });
}
