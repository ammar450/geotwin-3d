// Writes the offline 2D base map from Natural Earth country shapes (public domain).
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { feature } from "topojson-client";

const topology = JSON.parse(readFileSync("node_modules/world-atlas/countries-50m.json", "utf8"));
const land = feature(topology, topology.objects.countries);
for (const f of land.features) f.properties = {};
mkdirSync("public/basemap", { recursive: true });
writeFileSync("public/basemap/land.json", JSON.stringify(land, (_, v) => (typeof v === "number" ? Number(v.toFixed(4)) : v)));
