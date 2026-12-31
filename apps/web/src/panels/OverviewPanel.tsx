"use client";

import type { ReactNode } from "react";
import { ConditionLabel, Empty, Note, Section } from "@/components/ui";
import { errorText } from "@/lib/api";
import { day, title } from "@/lib/format";
import { useP } from "@/lib/queries";
import { type Selection, useStore } from "@/lib/store";
import { CONDITIONS, SEVERITIES } from "@/lib/types";

interface Item {
  id?: string;
  asset_id: string;
  asset_name: string;
  title?: string;
  severity?: string;
  due_on?: string;
}
export interface Overview {
  conditions: Record<string, number>;
  defects: Record<string, number>;
  tasks: Record<string, number>;
  overdue_inspections: number;
  overdue_tasks: number;
  next: { inspections: Item[]; tasks: Item[]; defects: Item[] };
}

/** One bar per value. The number always stands beside it, so colour carries no meaning alone. */
function Bars({ rows }: { rows: [string, ReactNode, number][] }) {
  const top = Math.max(1, ...rows.map((r) => r[2]));
  return (
    <ul className="space-y-1.5 text-sm">
      {rows.map(([key, label, n]) => (
        <li key={key} className="grid grid-cols-[6rem_1fr_2.5rem] items-center gap-2">
          <span className="truncate">{label}</span>
          <span aria-hidden className="h-2 rounded-sm bg-sunk">
            <span className="block h-2 rounded-sm bg-brand" style={{ width: `${(n / top) * 100}%` }} />
          </span>
          <span className="text-right tabular-nums">{n}</span>
        </li>
      ))}
    </ul>
  );
}

function Urgent({ name, total, items, note, pick }: { name: string; total: number; items: Item[]; note: (i: Item) => string; pick: (i: Item) => Selection }) {
  if (!total) return null;
  return (
    <Section title={`${name} (${total})`}>
      <ul className="-mx-3">
        {items.map((i) => (
          <li key={i.id ?? `${i.asset_id}${i.title ?? ""}`}>
            <button type="button" className="block w-full px-3 py-1.5 text-left hover:bg-sunk" onClick={() => useStore.getState().select(pick(i))}>
              <span className="block truncate text-sm font-medium">{i.title ?? i.asset_name}</span>
              <span className="block truncate text-xs text-soft">{[i.title ? i.asset_name : "", note(i)].filter(Boolean).join(" · ")}</span>
            </button>
          </li>
        ))}
      </ul>
      {total > items.length && <p className="mt-1 text-xs text-soft">The first {items.length} are shown.</p>}
    </Section>
  );
}

export function OverviewPanel() {
  const { data: o, error } = useP<Overview>("overview");
  if (error) return <Note kind="error">{errorText(error)}</Note>;
  if (!o) return <Empty>Loading…</Empty>;
  const sum = (x: Record<string, number>) => Object.values(x).reduce((a, b) => a + b, 0);
  const assets = sum(o.conditions);
  const defects = sum(o.defects);
  const severe = (o.defects.high ?? 0) + (o.defects.critical ?? 0);
  const asset = (i: Item): Selection => ({ type: "asset", id: i.asset_id });
  if (!assets) return <Empty>No assets yet. Condition, defects and overdue work appear here once you add some.</Empty>;
  return (
    <>
      <Section title={`Condition of ${assets} ${assets === 1 ? "asset" : "assets"}`}>
        <Bars rows={CONDITIONS.filter((c) => o.conditions[c]).map((c) => [c, <ConditionLabel key={c} value={c} />, o.conditions[c]!])} />
      </Section>
      <Section title={`Open defects (${defects})`}>
        {defects ? <Bars rows={[...SEVERITIES].reverse().filter((s) => o.defects[s]).map((s) => [s, title(s), o.defects[s]!])} /> : <p className="text-sm text-soft">None.</p>}
      </Section>
      <Urgent name="High and critical defects" total={severe} items={o.next.defects} note={(i) => title(i.severity ?? "")} pick={(i) => ({ type: "defect", id: i.id! })} />
      <Urgent name="Overdue tasks" total={o.overdue_tasks} items={o.next.tasks} note={(i) => `due ${day(i.due_on)}`} pick={asset} />
      <Urgent name="Overdue inspections" total={o.overdue_inspections} items={o.next.inspections} note={(i) => `due ${day(i.due_on)}`} pick={asset} />
      {!severe && !o.overdue_tasks && !o.overdue_inspections && <Note>Nothing is overdue, and no high or critical defect is open.</Note>}
    </>
  );
}
