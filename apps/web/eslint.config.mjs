import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // Cesium and MapLibre objects are updated in place; that is their API.
    files: ["src/map/**"],
    rules: { "react-hooks/immutability": "off" },
  },
  globalIgnores([".next/**", "public/**", "next-env.d.ts", "playwright-report/**", "test-results/**"]),
]);
