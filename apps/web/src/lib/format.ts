export const words = (s: string) => s.replace(/_/g, " ");
export const title = (s: string) => {
  const w = words(s);
  return w.charAt(0).toUpperCase() + w.slice(1);
};

export function bytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) {
    n /= 1000;
    i++;
  }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
}

/** Rounds for display only. Stored results keep full precision. */
export function number(n: number, digits = 3): string {
  if (!Number.isFinite(n)) return "–";
  const a = Math.abs(n);
  const d = a >= 1000 ? Math.min(digits, 1) : a >= 1 || a === 0 ? digits : Math.min(6, digits + 2);
  return n.toLocaleString("en-GB", { maximumFractionDigits: d });
}

const UNIT_SUFFIX: [RegExp, string][] = [
  [/_m3$/, "m³"],
  [/_m2$/, "m²"],
  [/_m$/, "m"],
  [/_deg$/, "°"],
];

/** Turns `net_m3: 12.5` into a label and a value with its unit. */
export function quantity(key: string, value: unknown): { label: string; text: string } {
  const unit = UNIT_SUFFIX.find(([r]) => r.test(key));
  const label = title(unit ? key.replace(unit[0], "") : key.replace(/_ratio$/, ""));
  if (typeof value === "number") {
    if (/_ratio$|coverage$/.test(key)) return { label, text: `${number(value * 100, 1)} %` };
    return { label, text: `${number(value)}${unit ? ` ${unit[1]}` : ""}` };
  }
  if (typeof value === "boolean") return { label, text: value ? "Yes" : "No" };
  return { label, text: value === null || value === undefined ? "–" : words(String(value)) };
}

export const coordinate = (lon: number, lat: number) =>
  `${Math.abs(lat).toFixed(6)}° ${lat >= 0 ? "N" : "S"}, ${Math.abs(lon).toFixed(6)}° ${lon >= 0 ? "E" : "W"}`;

export const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "–";
export const moment = (iso: string) => new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
