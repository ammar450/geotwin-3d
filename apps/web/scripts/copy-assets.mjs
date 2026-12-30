// Copies the parts of Cesium that are loaded at runtime, and MapLibre's worker, into public/.
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const version = (name) => JSON.parse(readFileSync(join(root, "node_modules", name, "package.json"), "utf8")).version;
const out = join(root, "public", "cesium");
const stamp = join(out, ".version");
const want = `${version("cesium")} ${version("maplibre-gl")}`;

if (!existsSync(stamp) || readFileSync(stamp, "utf8") !== want) {
  mkdirSync(out, { recursive: true });
  const build = join(root, "node_modules", "cesium", "Build", "Cesium");
  for (const part of ["Cesium.js", "Workers", "ThirdParty", "Assets", "Widgets"])
    cpSync(join(build, part), join(out, part), { recursive: true });
  cpSync(join(root, "node_modules", "cesium", "LICENSE.md"), join(out, "LICENSE.md"));
  const ml = join(out, "maplibre");
  mkdirSync(ml, { recursive: true });
  for (const f of ["maplibre-gl.mjs", "maplibre-gl-shared.mjs", "maplibre-gl-worker.mjs"])
    cpSync(join(root, "node_modules", "maplibre-gl", "dist", f), join(ml, f));
  writeFileSync(stamp, want);
  console.log(`Copied map assets (${want})`);
}
