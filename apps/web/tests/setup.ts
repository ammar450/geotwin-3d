import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { useStore } from "@/lib/store";

afterEach(() => {
  cleanup();
  localStorage.clear();
  useStore.getState().reset();
});
