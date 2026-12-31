"use client";

import { useEffect, useRef } from "react";
import { Button, Empty, Note, Section, useAction } from "@/components/ui";
import { api } from "@/lib/api";
import { moment, title } from "@/lib/format";
import { useDatasets, useJobs, useProject, useRefresh } from "@/lib/queries";
import { useStore } from "@/lib/store";
import { can, type Job } from "@/lib/types";

/** Refreshes data once when a job ends. Mounted for the whole session, not only with the panel. */
export function useJobWatcher() {
  const jobs = useJobs().data;
  const refresh = useRefresh();
  // Jobs whose end is known. A short job can end before it was ever seen running.
  const settled = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!jobs) return;
    const over = jobs.filter((j) => j.status !== "queued" && j.status !== "running");
    const before = settled.current;
    settled.current = new Set(over.map((j) => j.id));
    if (!before) return;
    const ended = over.filter((j) => !before.has(j.id));
    if (!ended.length) return;
    void refresh("datasets", "layers", "results", "assets.geojson", "features");
    for (const j of ended) if (j.status === "failed") useStore.getState().notify(`${title(j.kind)} failed: ${j.error ?? "unknown error"}`, "error");
  }, [jobs, refresh]);
}

export function JobsPanel() {
  const project = useProject();
  const refresh = useRefresh();
  const jobs = useJobs();
  const datasets = useDatasets().data ?? [];
  const { busy, note, run } = useAction();
  const act = (j: Job, what: "cancel" | "retry") =>
    run(async () => {
      await api(`/projects/${project.id}/jobs/${j.id}/${what}`, { method: "POST" });
      await refresh("jobs", "datasets");
    });
  return (
    <Section title="Processing">
      {note}
      {jobs.isSuccess && !jobs.data.length && <Empty>Nothing has been processed yet.</Empty>}
      <ul className="-mx-3 divide-y divide-line">
        {jobs.data?.map((j) => {
          const live = j.status === "queued" || j.status === "running";
          return (
            <li key={j.id} className="space-y-1 px-3 py-2 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate font-medium">
                  {title(j.kind)}
                  {j.dataset_id && ` – ${datasets.find((d) => d.id === j.dataset_id)?.name ?? "deleted dataset"}`}
                </span>
                {can(project.role, "editor") && live && (
                  <Button disabled={busy} onClick={() => void act(j, "cancel")}>
                    Cancel
                  </Button>
                )}
                {can(project.role, "editor") && (j.status === "failed" || j.status === "cancelled") && (
                  <Button disabled={busy} onClick={() => void act(j, "retry")}>
                    Retry
                  </Button>
                )}
              </div>
              {live && <progress className="h-1.5 w-full accent-brand" max={1} value={j.status === "queued" ? undefined : j.progress} aria-label={`Progress of ${j.kind}`} />}
              <p className="text-xs text-soft">
                {title(j.status)}
                {live && j.message ? `: ${j.message}` : ""} · {moment(j.created_at)}
              </p>
              {j.error && <Note kind="error">{j.error}</Note>}
            </li>
          );
        })}
      </ul>
    </Section>
  );
}
