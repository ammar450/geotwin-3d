"use client";

import { useState } from "react";
import { number } from "@/lib/format";
import type { Series } from "@/lib/types";

const COLORS = ["#0f6b5c", "#c2560c", "#3b5fc0", "#8a3fa0", "#7a6a00"];
const W = 560;
const H = 220;
const M = { l: 52, r: 10, t: 10, b: 34 };

export function ticks(lo: number, hi: number, n = 5): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw)!;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Number(v.toPrecision(12)));
  return out;
}

/** Line, scatter and histogram plots of analysis output, with the value under the pointer. */
export function Chart({ series }: { series: Series }) {
  const [at, setAt] = useState<number | null>(null);
  const lines = series.lines ?? [];
  const hist = series.kind === "histogram" && series.edges && series.counts;
  const xs = hist ? series.edges! : lines.flatMap((l) => l.x);
  const ys = hist ? [0, ...series.counts!] : lines.flatMap((l) => l.y.filter((v): v is number => v !== null));
  if (!xs.length || !ys.length) return null;
  const min = (a: number[]) => a.reduce((p, c) => Math.min(p, c), Infinity);
  const max = (a: number[]) => a.reduce((p, c) => Math.max(p, c), -Infinity);
  const [x0, x1] = [min(xs), max(xs)];
  const lo = min(ys);
  const hi = max(ys);
  const pad = hist ? 0 : Math.max((hi - lo) * 0.08, 0.01);
  const [y0, y1] = [lo - pad, hi + (hist ? (hi || 1) * 0.05 : pad)];
  const X = (v: number) => M.l + ((v - x0) / (x1 - x0 || 1)) * (W - M.l - M.r);
  const Y = (v: number) => H - M.b - ((v - y0) / (y1 - y0 || 1)) * (H - M.t - M.b);
  const nearest = (l: { x: number[] }) => (at === null ? -1 : l.x.reduce((b, v, i) => (Math.abs(v - at) < Math.abs(l.x[b]! - at) ? i : b), 0));
  const bin = hist && at !== null ? series.edges!.findIndex((e, i) => at >= e && at < (series.edges![i + 1] ?? -Infinity)) : -1;

  return (
    <figure>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${series.y_label} against ${series.x_label}`}
        className="w-full"
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const px = ((e.clientX - r.left) / r.width) * W;
          setAt(px < M.l || px > W - M.r ? null : x0 + ((px - M.l) / (W - M.l - M.r)) * (x1 - x0));
        }}
        onMouseLeave={() => setAt(null)}
      >
        {ticks(y0, y1).map((t) => (
          <g key={t}>
            <line x1={M.l} x2={W - M.r} y1={Y(t)} y2={Y(t)} stroke="#e3e8e8" />
            <text x={M.l - 6} y={Y(t) + 4} textAnchor="end" fontSize="11" fill="#56646a">
              {number(t)}
            </text>
          </g>
        ))}
        {ticks(x0, x1, 7).map((t) => (
          <text key={t} x={X(t)} y={H - M.b + 14} textAnchor="middle" fontSize="11" fill="#56646a">
            {number(t)}
          </text>
        ))}
        <text x={(W + M.l) / 2} y={H - 4} textAnchor="middle" fontSize="11" fill="#1c2628">
          {series.x_label}
        </text>
        {hist &&
          series.counts!.map((c, i) => (
            <rect key={i} x={X(series.edges![i]!) + 0.5} width={Math.max(0.5, X(series.edges![i + 1]!) - X(series.edges![i]!) - 1)} y={Y(c)} height={Y(0) - Y(c)} fill={i === bin ? "#c2560c" : "#0f6b5c"} />
          ))}
        {lines.map((l, k) => {
          const c = COLORS[k % COLORS.length];
          if (series.kind === "scatter") {
            const step = Math.ceil(l.x.length / 4000);
            return l.x.map((x, i) => (i % step || l.y[i] == null ? null : <circle key={`${k}-${i}`} cx={X(x)} cy={Y(l.y[i]!)} r="1.1" fill={c} />));
          }
          let pen = false;
          const d = l.x
            .map((x, i) => {
              const y = l.y[i];
              if (y === null || y === undefined) {
                pen = false;
                return "";
              }
              const cmd = `${pen ? "L" : "M"}${X(x).toFixed(1)} ${Y(y).toFixed(1)}`;
              pen = true;
              return cmd;
            })
            .join("");
          return <path key={k} d={d} fill="none" stroke={c} strokeWidth="1.8" />;
        })}
        {at !== null && !hist && <line x1={X(at)} x2={X(at)} y1={M.t} y2={H - M.b} stroke="#8b949b" strokeDasharray="3 3" />}
      </svg>
      <figcaption className="flex min-h-5 flex-wrap gap-x-4 text-xs text-soft">
        <span>{series.y_label}</span>
        {hist
          ? bin >= 0 && (
              <span>
                {number(series.edges![bin]!)} to {number(series.edges![bin + 1]!)}: {number(series.counts![bin]!)}
              </span>
            )
          : lines.map((l, k) => {
              const i = nearest(l);
              return (
                <span key={k} className="inline-flex items-center gap-1">
                  <span aria-hidden className="inline-block h-0.5 w-3" style={{ background: COLORS[k % COLORS.length] }} />
                  {l.name}
                  {i >= 0 && l.y[i] != null && `: ${number(l.y[i]!)} at ${number(l.x[i]!)}`}
                </span>
              );
            })}
      </figcaption>
    </figure>
  );
}
