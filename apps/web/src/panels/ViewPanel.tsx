"use client";

import { Camera, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button, Check, Field, IconButton, Input, Note, Section, Select, useAction } from "@/components/ui";
import { api, errorText } from "@/lib/api";
import { useDatasets, useMapConfig, useProject, useRefresh } from "@/lib/queries";
import { available, type Basemap, type MapConfig, type Quality, VIZ, type VizMode, vizOf } from "@/lib/render";
import { useStore } from "@/lib/store";
import { can, type Dataset } from "@/lib/types";

const GROUPS: [Basemap["group"], string][] = [
  ["street", "Street maps"],
  ["aerial", "Aerial photos"],
  ["satellite", "Satellite"],
];

/** Changes what is shown. A mode with its own kind of base map also chooses one. */
export function chooseViz(id: VizMode, config: MapConfig | undefined) {
  const v = vizOf(id);
  const group = v.basemap?.find((g) => config?.basemaps.some((b) => b.group === g));
  const current = config?.basemaps.find((b) => b.id === useStore.getState().basemap);
  const first = config?.basemaps.find((b) => b.group === group);
  const basemap = id === "street" ? (current?.group === "street" ? current.id : "auto") : group && first && current?.group !== group ? first.id : undefined;
  useStore.setState({ viz: id, sun: !!v.sun, ...(basemap ? { basemap } : {}) });
}

export function VizSelect({ className }: { className?: string }) {
  const datasets = useDatasets().data ?? [];
  const config = useMapConfig().data;
  const viz = useStore((s) => s.viz);
  return (
    <Select aria-label="Show" className={className} value={viz} onChange={(e) => chooseViz(e.target.value as VizMode, config)}>
      {VIZ.map((v) => (
        <option key={v.id} value={v.id} disabled={!available(v, datasets)}>
          {v.label}
          {!available(v, datasets) && ` (${v.missing!.charAt(0).toLowerCase()}${v.missing!.slice(1)})`}
        </option>
      ))}
    </Select>
  );
}

export function BasemapSelect({ className }: { className?: string }) {
  const { basemap, set } = useStore();
  const config = useMapConfig().data;
  const list = config?.basemaps ?? [];
  const known = ["auto", "natural", "none", "ion", ...list.map((b) => b.id)].includes(basemap);
  return (
    <Select aria-label="Base map" className={className} value={known ? basemap : "natural"} onChange={(e) => set({ basemap: e.target.value })}>
      <option value="auto">Automatic, works offline</option>
      {GROUPS.map(([g, label]) => {
        const items = list.filter((b) => b.group === g);
        return (
          items.length > 0 && (
            <optgroup key={g} label={label}>
              {items.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </optgroup>
          )
        );
      })}
      <optgroup label="Other">
        <option value="natural">World overview (offline)</option>
        {config?.ion_token && <option value="ion">Cesium ion imagery, 3D only</option>}
        <option value="none">None</option>
      </optgroup>
    </Select>
  );
}

export const creditsOf = (shown: Dataset[], basemap: Basemap | null | undefined) => [...new Set([...shown.map((d) => d.attribution), basemap?.attribution ?? ""].filter(Boolean))];

export function PictureButton({ label = "Save picture" }: { label?: string }) {
  const project = useProject();
  const datasets = useDatasets().data ?? [];
  const config = useMapConfig().data;
  const { mode, google } = useStore();
  const [busy, setBusy] = useState(false);
  const save = async (scale: number) => {
    setBusy(true);
    try {
      const { takePicture } = await import("@/map/CesiumView");
      const base = config?.basemaps.find((b) => b.id === useStore.getState().basemap) ?? config?.basemaps.find((b) => b.kind === "pmtiles");
      const blob = await takePicture(scale, creditsOf(datasets.filter((d) => d.status === "ready"), base));
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${project.name.replace(/[^\w-]+/g, "-")}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
    } catch (e) {
      useStore.getState().notify(`The picture could not be saved: ${errorText(e)}`, "error");
    }
    setBusy(false);
  };
  return (
    <Button disabled={busy || mode === "2d" || google} title={google ? "Google's terms do not allow saving its view" : mode === "2d" ? "Open the 3D view first" : undefined} onClick={() => void save(3)}>
      <Camera size={14} /> {busy ? "Saving…" : label}
    </Button>
  );
}

export function ViewPanel() {
  const project = useProject();
  const config = useMapConfig();
  const datasets = useDatasets().data ?? [];
  const s = useStore();
  const [adding, setAdding] = useState(false);
  const editor = can(project.role, "editor");
  const own = config.data?.basemaps.filter((b) => b.own) ?? [];
  const mesh = datasets.find((d) => d.meta.textured);
  const refresh = useRefresh();
  const { note, run } = useAction();
  return (
    <>
      <Section title="Show">
        <div className="space-y-3">
          <VizSelect />
          {s.viz === "engineering" ? (
            <p className="text-xs text-soft">Shows every layer that is switched on, with assets and defects. Use this view to select and measure.</p>
          ) : (
            <p className="text-xs text-soft">Shows only the layers of this kind. Your layer switches stay as they are. Assets and defects are hidden.</p>
          )}
          {s.viz === "city" && <p className="text-xs text-soft">These models have no photo textures of their own. Colours come from the file, from asset conditions, or from an aerial photo laid over the roofs.</p>}
          {s.viz === "mesh" && mesh?.meta.texel_m && <p className="text-xs text-soft">Texture detail of {mesh.name}: about {(mesh.meta.texel_m * 100).toFixed(1)} cm per pixel.</p>}
          <Button variant="primary" disabled={s.mode === "2d"} onClick={() => present(true)}>
            Presentation view
          </Button>
        </div>
      </Section>
      <Section title="Base map">
        <div className="space-y-3">
          {config.isError && <Note kind="error">{errorText(config.error)}</Note>}
          <BasemapSelect />
          <Field label={`Opacity: ${Math.round(s.basemapOpacity * 100)} %`}>
            <input type="range" className="w-full accent-brand" min={0.1} max={1} step={0.05} defaultValue={s.basemapOpacity} onPointerUp={(e) => s.set({ basemapOpacity: Number(e.currentTarget.value) })} onKeyUp={(e) => s.set({ basemapOpacity: Number(e.currentTarget.value) })} />
          </Field>
          {own.length > 0 && editor && (
            <ul aria-label="Map services of this project" className="text-sm">
              {own.map((b) => (
                <li key={b.id} className="flex items-center justify-between gap-2">
                  <span className="truncate">{b.name}</span>
                  <IconButton
                    label={`Remove ${b.name}`}
                    onClick={() =>
                      void run(async () => {
                        await api(`/projects/${project.id}/basemaps/${encodeURIComponent(b.name)}`, { method: "DELETE" });
                        if (s.basemap === b.id) s.set({ basemap: "auto" });
                        await refresh("basemaps");
                      })
                    }
                  >
                    <Trash2 size={14} />
                  </IconButton>
                </li>
              ))}
            </ul>
          )}
          {note}
          {editor && !adding && <Button onClick={() => setAdding(true)}>Add map service</Button>}
          {adding && <ServiceForm hosts={config.data?.hosts ?? []} onClose={() => setAdding(false)} />}
        </div>
      </Section>
      <Section title="3D graphics">
        <div className="space-y-3">
          <Field label="Quality" hint="Finer settings load more of the data. They cannot add detail the data does not have.">
            <Select value={s.quality} onChange={(e) => s.set({ quality: e.target.value as Quality })}>
              <option value="auto">Automatic</option>
              <option value="performance">Performance</option>
              <option value="balanced">Balanced</option>
              <option value="ultra">Ultra, for strong graphics cards</option>
            </Select>
          </Field>
          <Check label={s.quality === "ultra" ? "Sunlight and shadows" : "Sunlight"} checked={s.sun} onChange={(e) => s.set({ sun: e.target.checked })} />
          {s.sun && (
            <Field label={`Light from: ${s.sunFrom}°`}>
              <input type="range" className="w-full accent-brand" min={0} max={355} step={5} value={s.sunFrom} onChange={(e) => s.set({ sunFrom: Number(e.target.value) })} />
            </Field>
          )}
          <Field label={`Height scale: ${s.exaggeration} ×`} hint={s.exaggeration > 1 ? "For display only. Coordinates and measurements keep true heights." : undefined}>
            <input type="range" className="w-full accent-brand" min={1} max={5} step={0.5} value={s.exaggeration} onChange={(e) => s.set({ exaggeration: Number(e.target.value), ...(Number(e.target.value) > 1 ? { drawing: null } : {}) })} />
          </Field>
          <PictureButton />
        </div>
      </Section>
      <Section title="Google Photorealistic 3D">
        {config.data?.google_key ? (
          <div className="space-y-3">
            <Check label="Show Google 3D tiles" checked={s.google} onChange={(e) => s.set({ google: e.target.checked, drawing: null })} />
            <Note>Only a picture for context. Google bills by use. Measuring, analysis and saved pictures are off while it is shown.</Note>
            {s.google && (
              <Field label="Lower the tiles by (m)" hint="Google uses heights above the ellipsoid. Enter the geoid height of the place, so they meet your project's heights.">
                <Input type="number" step="any" defaultValue={s.googleDrop} onBlur={(e) => s.set({ googleDrop: Number(e.target.value) || 0 })} />
              </Field>
            )}
          </div>
        ) : (
          <p className="text-xs text-soft">Off. It needs a paid key, which the operator sets as GEOTWIN_GOOGLE_MAPS_KEY.</p>
        )}
      </Section>
    </>
  );
}

export function present(on: boolean) {
  useStore.setState({ presenting: on, orbit: false, ...(on ? { drawing: null, selection: null } : {}) });
  if (on) void document.documentElement.requestFullscreen?.().catch(() => undefined);
  else if (document.fullscreenElement) void document.exitFullscreen();
}

function ServiceForm({ hosts, onClose }: { hosts: string[]; onClose: () => void }) {
  const project = useProject();
  const refresh = useRefresh();
  const { busy, note, run } = useAction();
  const [f, setF] = useState({ name: "", type: "wms", url: "", layer: "", group: "aerial", attribution: "", max_zoom: "19", format: "image/jpeg", matrix_set: "GoogleMapsCompatible" });
  const text = (k: keyof typeof f, label: string, extra: { hint?: string; placeholder?: string; type?: string; required?: boolean } = {}) => (
    <Field label={label} hint={extra.hint}>
      <Input required={extra.required ?? true} type={extra.type ?? "text"} placeholder={extra.placeholder} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
    </Field>
  );
  const tiles = f.type === "xyz" || f.type === "tms";
  return (
    <form
      className="space-y-3 rounded border border-line p-3"
      onSubmit={(e) => {
        e.preventDefault();
        void run(async () => {
          const made = await api<Basemap>(`/projects/${project.id}/basemaps`, { json: { ...f, max_zoom: Number(f.max_zoom) } });
          await refresh("basemaps");
          useStore.setState({ basemap: made.id });
          onClose();
        });
      }}
    >
      {text("name", "Name")}
      <Field label="Type">
        <Select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>
          <option value="wms">WMS</option>
          <option value="wmts">WMTS</option>
          <option value="xyz">XYZ tiles</option>
          <option value="tms">TMS tiles</option>
        </Select>
      </Field>
      {text("url", "Address", { placeholder: tiles ? "https://…/{z}/{x}/{y}.png" : "https://…", hint: `Allowed hosts: ${hosts.join(", ")}` })}
      {!tiles && text("layer", "Layer")}
      {f.type === "wmts" && text("matrix_set", "Tile matrix set", { hint: "It must use Web Mercator." })}
      {!tiles && (
        <Field label="Image format">
          <Select value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })}>
            <option value="image/jpeg">JPEG</option>
            <option value="image/png">PNG</option>
          </Select>
        </Field>
      )}
      <Field label="Kind">
        <Select value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })}>
          <option value="aerial">Aerial photo</option>
          <option value="satellite">Satellite</option>
          <option value="street">Street map</option>
        </Select>
      </Field>
      {text("max_zoom", "Deepest zoom level", { type: "number", hint: "19 is about 20 cm per pixel in central Europe." })}
      {text("attribution", "Attribution", { hint: "Shown on the map and in pictures." })}
      {note}
      <div className="flex gap-2">
        <Button variant="primary" type="submit" disabled={busy}>
          Add
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}
