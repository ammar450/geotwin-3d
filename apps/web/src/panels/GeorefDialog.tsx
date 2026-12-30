"use client";

import { useQuery } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { LocalViewer } from "@/components/LocalViewer";
import { Button, Dialog, Field, IconButton, Input, Note, Rows, Select, useAction } from "@/components/ui";
import { api } from "@/lib/api";
import { number } from "@/lib/format";
import { useProject, useRefresh } from "@/lib/queries";
import type { Dataset } from "@/lib/types";

export function CrsInput({ value, onChange, id, ...rest }: { value: string; onChange: (v: string) => void; id?: string; "aria-describedby"?: string }) {
  const [typing, setTyping] = useState(false);
  const hits = useQuery({
    queryKey: ["crs", value],
    queryFn: () => api<{ code: string; name: string; area: string | null }[]>(`/crs/search?q=${encodeURIComponent(value)}`),
    enabled: typing && value.length > 1,
    staleTime: Infinity,
  });
  return (
    <div>
      <Input id={id} {...rest} value={value} placeholder="EPSG code or name, e.g. 25833 or 25833+7837" onChange={(e) => (setTyping(true), onChange(e.target.value))} />
      {typing && !!hits.data?.length && (
        <ul className="mt-1 max-h-40 overflow-y-auto rounded border border-line bg-white" aria-label="Matching coordinate systems">
          {hits.data.map((c) => (
            <li key={c.code}>
              <button type="button" className="w-full px-2 py-1 text-left text-sm hover:bg-sunk" onClick={() => (setTyping(false), onChange(c.code))}>
                <span className="tabular-nums">{c.code}</span> {c.name} {c.area && <span className="block text-xs text-soft">{c.area}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface Fit {
  matrix: number[][];
  rmse_m: number;
  max_m: number;
  residuals_m: number[];
  scale: number;
  warnings: string[];
}
type Pair = { source: string[]; target: string[] };
const nums = (a: string[]) => a.map((v) => (v.trim() === "" ? NaN : Number(v)));
const complete = (p: Pair) => [...nums(p.source), ...nums(p.target)].every(Number.isFinite);

export function GeorefDialog({ dataset, onClose }: { dataset: Dataset; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const [tab, setTab] = useState<"crs" | "place" | "points">("crs");
  const [crs, setCrs] = useState(dataset.crs?.epsg ? String(dataset.crs.epsg) : "");
  const [datum, setDatum] = useState(dataset.vertical_datum);
  const [offset, setOffset] = useState(String(dataset.vertical_offset_m));
  const [place, setPlace] = useState({ x: "0", y: "0", z: "0", rx: "0", ry: "0", rz: "0", s: "1" });
  const [pairs, setPairs] = useState<Pair[]>([]);
  const [scaled, setScaled] = useState(true);
  const [fit, setFit] = useState<Fit | null>(null);
  const { busy, note, run } = useAction();
  const base = `/projects/${project.id}`;
  const local = dataset.kind === "pointcloud" || dataset.kind === "mesh";
  const bounds = dataset.meta.bounds as number[] | null | undefined;

  const save = (extra: Record<string, unknown>) =>
    run(async () => {
      const changedCrs = crs && crs !== String(dataset.crs?.epsg ?? "");
      await api(`${base}/datasets/${dataset.id}/georeference`, {
        json: { ...(changedCrs ? { crs } : {}), vertical_datum: datum || "unknown", vertical_offset_m: Number(offset) || 0, ...extra },
      });
      await refresh("datasets", "jobs", "layers", "features");
      onClose();
    }, "Placement saved. The dataset is being rebuilt.");

  const apply = () => {
    if (tab === "place") return applyPlace();
    if (tab === "crs") return save({ method: "crs_only" });
    return fit ? save({ transform: fit.matrix, method: "control_points", quality: { ...fit, matrix: undefined } }) : undefined;
  };
  const applyPlace = () =>
    run(async () => {
      const n = (k: keyof typeof place) => Number(place[k]);
      const pivot = bounds ? [(bounds[0]! + bounds[3]!) / 2, (bounds[1]! + bounds[4]!) / 2, bounds[2]!] : [0, 0, 0];
      const { matrix } = await api<{ matrix: number[][] }>(`${base}/georeference/compose`, {
        json: { translation: [n("x"), n("y"), n("z")], rotation_deg: [n("rx"), n("ry"), n("rz")], scale: n("s"), pivot },
      });
      await api(`${base}/datasets/${dataset.id}/georeference`, {
        json: { ...(crs && crs !== String(dataset.crs?.epsg ?? "") ? { crs } : {}), vertical_datum: datum || "unknown", vertical_offset_m: Number(offset) || 0, transform: matrix, method: "manual" },
      });
      await refresh("datasets", "jobs", "layers");
      onClose();
    }, "Placement saved. The dataset is being rebuilt.");
  const solve = () =>
    run(async () => {
      setFit(await api<Fit>(`${base}/georeference/solve`, { json: { points: pairs.filter(complete).map((p) => ({ source: nums(p.source), target: nums(p.target) })), with_scale: scaled } }));
    });
  const edit = (i: number, side: keyof Pair, k: number, v: string) => {
    setFit(null);
    setPairs(pairs.map((p, j) => (j === i ? { ...p, [side]: p[side].map((o, m) => (m === k ? v : o)) } : p)));
  };

  return (
    <Dialog title={`Georeference ${dataset.name}`} open onClose={onClose} wide>
      <div className="grid gap-4 md:grid-cols-[18rem_1fr]">
        <div className="space-y-3">
          <Field label="Coordinate system" hint={dataset.meta.crs_suggestion ?? "Ask whoever delivered the data. A wrong choice moves it without any error message."}>
            <CrsInput value={crs} onChange={setCrs} />
          </Field>
          <Field label="Vertical datum" hint="Name of the height reference. Leave 'unknown' if it was not delivered.">
            <Input value={datum} onChange={(e) => setDatum(e.target.value)} />
          </Field>
          <Field label="Height correction (m)" hint="Added to every height.">
            <Input type="number" step="any" value={offset} onChange={(e) => setOffset(e.target.value)} />
          </Field>
          {bounds && (
            <Rows
              rows={[
                ["File X", `${number(bounds[0]!)} to ${number(bounds[3]!)}`],
                ["File Y", `${number(bounds[1]!)} to ${number(bounds[4]!)}`],
                ["File Z", `${number(bounds[2]!)} to ${number(bounds[5]!)}`],
              ]}
            />
          )}
        </div>
        <div className="space-y-3">
          <div role="tablist" aria-label="Method" className="flex gap-1 border-b border-line">
            {(
              [
                ["crs", "Coordinates are correct"],
                ["place", "Move and rotate"],
                ["points", "Control points"],
              ] as const
            ).map(([k, l]) => (
              <button key={k} type="button" role="tab" aria-selected={tab === k} disabled={k !== "crs" && !local} onClick={() => setTab(k)} className={`-mb-px border-b-2 px-3 py-1.5 text-sm disabled:opacity-40 ${tab === k ? "border-brand font-medium" : "border-transparent text-soft"}`}>
                {l}
              </button>
            ))}
          </div>
          {tab === "crs" && (
            <>
              <p className="text-sm text-soft">The file already uses map coordinates. Only the coordinate system is recorded{dataset.transform ? "; the existing transformation stays in place" : ""}.</p>
              {dataset.transform && <Button onClick={() => void save({ clear_transform: true, method: "manual" })}>Remove the existing transformation</Button>}
            </>
          )}
          {tab === "place" && (
            <>
              <p className="text-sm text-soft">Rotation and scale act around the centre of the data. This replaces any earlier transformation.</p>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    ["x", "Move east (m)"],
                    ["y", "Move north (m)"],
                    ["z", "Move up (m)"],
                    ["rx", "Rotate X (°)"],
                    ["ry", "Rotate Y (°)"],
                    ["rz", "Rotate Z (°)"],
                    ["s", "Scale"],
                  ] as const
                ).map(([k, l]) => (
                  <Field key={k} label={l}>
                    <Input type="number" step="any" value={place[k]} onChange={(e) => setPlace({ ...place, [k]: e.target.value })} />
                  </Field>
                ))}
              </div>
            </>
          )}
          {tab === "points" && (
            <>
              <p className="text-sm text-soft">Click a recognisable point, then type its surveyed coordinates in the chosen system. Three points are the minimum; four or more reveal mistakes.</p>
              <LocalViewer dataset={dataset} marks={pairs.map((p) => nums(p.source)).filter((p) => p.every(Number.isFinite))} onPick={(p) => (setFit(null), setPairs((l) => [...l, { source: p.map((v) => v.toFixed(3)), target: ["", "", ""] }]))} />
              {pairs.map((p, i) => (
                <div key={i} className="flex items-center gap-1">
                  <span className="w-5 text-xs text-soft">{i + 1}</span>
                  {(["source", "target"] as const).map((side) =>
                    p[side].map((v, k) => (
                      <Input key={side + k} aria-label={`Point ${i + 1} ${side === "source" ? "file" : "surveyed"} ${"XYZ"[k]}`} placeholder={side === "target" ? ["East", "North", "Height"][k] : ""} className={side === "source" ? "bg-sunk" : ""} value={v} onChange={(e) => edit(i, side, k, e.target.value)} />
                    )),
                  )}
                  <span className="w-20 text-right text-xs tabular-nums">{fit?.residuals_m?.[i] !== undefined && `±${number(fit.residuals_m[i]!)} m`}</span>
                  <IconButton label={`Remove point ${i + 1}`} onClick={() => (setFit(null), setPairs(pairs.filter((_, j) => j !== i)))}>
                    <Trash2 size={14} />
                  </IconButton>
                </div>
              ))}
              <div className="flex flex-wrap items-end gap-2">
                <Button onClick={() => setPairs([...pairs, { source: ["", "", ""], target: ["", "", ""] }])}>Add row</Button>
                <Select aria-label="Scale handling" className="!w-auto" value={scaled ? "1" : "0"} onChange={(e) => (setFit(null), setScaled(e.target.value === "1"))}>
                  <option value="1">Fit scale as well</option>
                  <option value="0">Keep scale at 1</option>
                </Select>
                <Button disabled={busy || pairs.filter(complete).length < 3} onClick={() => void solve()}>
                  Calculate fit
                </Button>
              </div>
              {fit && (
                <Note kind={fit.max_m > 0.1 ? "warn" : "info"}>
                  Root mean square error {number(fit.rmse_m)} m, largest {number(fit.max_m)} m, scale {number(fit.scale, 6)}. {fit.warnings.join(" ")}
                </Note>
              )}
            </>
          )}
          {note}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>Cancel</Button>
            <Button variant="primary" disabled={busy || (!crs && !dataset.crs) || (tab === "points" && !fit)} onClick={() => void apply()}>
              Apply
            </Button>
          </div>
        </div>
      </div>
    </Dialog>
  );
}
