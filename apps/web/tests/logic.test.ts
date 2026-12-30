import { describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/lib/api";
import { differs, metresPerPixel, rangeToZoom, zoomToRange } from "@/lib/camera";
import { bytes, coordinate, number, quantity } from "@/lib/format";
import { boundsOf, shownLayers } from "@/lib/geo";
import { useStore } from "@/lib/store";
import type { Dataset, Layer } from "@/lib/types";
import { uploadFile } from "@/lib/upload";
import { cloudStyle, deviationStyle, modelStyle } from "@/map/cesium";
import { decode, encode } from "@/map/shared";
import { ticks } from "@/components/Chart";

const FOV = Math.PI / 3;
const json = (body: unknown, status = 200) => new Response(body === null ? null : JSON.stringify(body), { status });

describe("camera", () => {
  it("knows the scale of web map zoom levels", () => {
    // 512 px tiles: the equator spans 512 px at zoom 0.
    expect(metresPerPixel(0, 0)).toBeCloseTo(78271.517, 2);
    expect(metresPerPixel(60, 10)).toBeCloseTo(78271.517 / 2 / 1024, 4);
  });
  it.each([[2, 0], [12, 51], [20, -70]])("converts zoom %d at latitude %d to a distance and back", (z, lat) => {
    expect(rangeToZoom(zoomToRange(z, lat, 800, FOV), lat, 800, FOV)).toBeCloseTo(z, 10);
  });
  it("ignores movements too small to see, also across north", () => {
    const v = { lon: 13, lat: 51, range: 1000, heading: 359.95, tilt: 40 };
    expect(differs(null, v)).toBe(true);
    expect(differs(v, { ...v, heading: 0.05 })).toBe(false);
    expect(differs(v, { ...v, lon: 13.00001 })).toBe(false);
    expect(differs(v, { ...v, lon: 13.001 })).toBe(true);
    expect(differs(v, { ...v, range: 1100 })).toBe(true);
  });
});

describe("format", () => {
  it("adds units from the key", () => {
    expect(quantity("net_m3", 1214.749)).toEqual({ label: "Net", text: "1,214.7 m³" });
    expect(quantity("changed_ratio", 0.0625)).toEqual({ label: "Changed", text: "6.3 %" });
    expect(quantity("slope_deg", 12)).toEqual({ label: "Slope", text: "12 °" });
    expect(quantity("compliant", false).text).toBe("No");
    expect(quantity("accuracy_m", null).text).toBe("–");
  });
  it("keeps small numbers visible", () => {
    expect(number(0.00042)).toBe("0.00042");
    expect(number(NaN)).toBe("–");
    expect(bytes(2_013_790)).toBe("2.0 MB");
    expect(coordinate(-13.5, -51)).toBe("51.000000° S, 13.500000° W");
  });
  it("chooses round axis steps", () => {
    expect(ticks(0, 10)).toEqual([0, 2, 4, 6, 8, 10]);
    expect(ticks(110.2, 110.9, 5)).toEqual([110.2, 110.4, 110.6, 110.8]);
    expect(ticks(3, 3)).toEqual([3]);
  });
});

describe("drawing", () => {
  const s = () => useStore.getState();
  it("finishes points by itself and hands them to the form that asked", () => {
    const done = vi.fn();
    s().draw("point", done);
    s().addPoint([1, 2, 3]);
    expect(done).toHaveBeenCalledWith([[1, 2, 3]]);
    expect(s().drawing).toBeNull();
  });
  it("removes the point that a double click adds twice", () => {
    s().draw("distance");
    s().addPoint([0, 0, 0]);
    s().addPoint([1, 0, 0]);
    s().addPoint([1, 0, 0]);
    s().finishDrawing();
    expect(s().drawing).toMatchObject({ finished: true, points: [[0, 0, 0], [1, 0, 0]] });
    s().addPoint([5, 5, 5]);
    expect(s().drawing).toMatchObject({ finished: false, points: [[5, 5, 5]] });
  });
  it("refuses an area of two points", () => {
    s().draw("area");
    s().addPoint([0, 0, 0]);
    s().addPoint([1, 0, 0]);
    s().finishDrawing();
    expect(s().drawing?.finished).toBe(false);
    expect(s().notice?.text).toContain("3 points");
  });
});

describe("undo", () => {
  it("goes back and forth, and drops the future after a new change", async () => {
    const s = () => useStore.getState();
    const log: string[] = [];
    const cmd = (n: string) => ({ label: n, undo: () => log.push(`-${n}`), redo: () => log.push(`+${n}`) });
    s().did(cmd("a"));
    s().did(cmd("b"));
    await s().undo();
    await s().undo();
    await s().redo();
    expect(log).toEqual(["-b", "-a", "+a"]);
    s().did(cmd("c"));
    expect(s().future).toEqual([]);
    expect(s().past.map((c) => c.label)).toEqual(["a", "c"]);
  });
  it("reports a server refusal", async () => {
    useStore.getState().did({ label: "x", undo: () => Promise.reject(new Error("changed by someone else")), redo: () => null });
    await useStore.getState().undo();
    expect(useStore.getState().notice).toMatchObject({ kind: "error", text: expect.stringContaining("changed by someone else") });
    expect(useStore.getState().future).toEqual([]);
  });
});

describe("api", () => {
  it("sends the cross-site guard and explains errors", async () => {
    const f = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(json({ detail: { message: "Import refused", errors: ["Row 2: bad"] } }, 422));
    await expect(api("/x", { json: {} })).rejects.toThrow("Import refused: Row 2: bad");
    expect((f.mock.calls[0]![1]!.headers as Record<string, string>)["X-GeoTwin"]).toBe("1");
    f.mockResolvedValueOnce(new Response("<html>502</html>", { status: 502 }));
    await expect(api("/x")).rejects.toThrow("not reachable");
    f.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(api("/x")).rejects.toMatchObject({ status: 0 });
    f.mockResolvedValueOnce(json(null, 204));
    await expect(api("/x")).resolves.toBeUndefined();
  });
});

describe("upload", () => {
  /** A server that keeps bytes, and fails as told. */
  function server(faults: (n: number) => Response | Error | null) {
    const got: number[] = [];
    let n = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const offset = new URL(String(url), "http://x").searchParams.get("offset");
      if (init?.method === "PUT") {
        const fault = faults(n++);
        if (fault instanceof Error) throw fault;
        if (fault) return fault;
        if (Number(offset) !== got.length) return json({ detail: { message: "gap", received_bytes: got.length } }, 409);
        got.push(...new Uint8Array(await (init.body as Blob).arrayBuffer()));
      }
      return json({ id: "s1", received_bytes: got.length, chunk_bytes: 4 });
    });
    return got;
  }
  const file = () => new File([new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])], "a.las", { lastModified: 1 });

  it("sends chunks in order", async () => {
    const got = server(() => null);
    const seen: number[] = [];
    expect(await uploadFile("p", file(), (f) => seen.push(f))).toBe("s1");
    expect(got).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
    expect(seen).toEqual([0.4, 0.8, 1]);
    expect(localStorage.length).toBe(0);
  });
  it("retries lost connections and server errors", async () => {
    const got = server((n) => (n === 1 ? new TypeError("offline") : n === 2 ? json({}, 503) : null));
    await uploadFile("p", file(), () => {}, undefined, 0);
    expect(got).toHaveLength(10);
  });
  it("does not repeat a request the server refuses", async () => {
    server(() => json({ detail: "too large" }, 413));
    await expect(uploadFile("p", file(), () => {}, undefined, 0)).rejects.toMatchObject({ status: 413 });
  });
  it("continues an interrupted upload from the confirmed byte", async () => {
    const got = server((n) => (n === 1 ? json({ detail: "x" }, 400) : null));
    await expect(uploadFile("p", file(), () => {}, undefined, 0)).rejects.toThrow();
    expect(got).toHaveLength(4);
    await uploadFile("p", file(), () => {}, undefined, 0);
    expect(got).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  });
});

describe("map data", () => {
  const cloud = { id: "d", kind: "pointcloud", status: "ready", survey_id: "s1", meta: { has_rgb: false, classes: { "2": 5, "6": 1 } }, render: { bounds: [13, 51, 100, 13.1, 51.1, 140] } } as unknown as Dataset;
  const layer = { id: "l", dataset_id: "d", visible: true, opacity: 1, style: {} } as unknown as Layer;

  it("shows layers of the chosen survey, and both sides of a comparison", () => {
    expect(shownLayers([layer], [cloud], null, null)).toHaveLength(1);
    expect(shownLayers([layer], [cloud], "s2", null)).toHaveLength(0);
    expect(shownLayers([{ ...layer, visible: false }], [cloud], null, null)).toHaveLength(0);
    expect(shownLayers([{ ...layer, visible: false }], [cloud], null, { before: "d", after: "e" })[0]?.side).toBe("before");
    expect(shownLayers([layer], [{ ...cloud, status: "needs_crs" }], null, null)).toHaveLength(0);
  });
  it("builds point styles for heights, classes and filters", () => {
    const by = (style: Layer["style"], opacity = 1) => cloudStyle(cloud, { ...layer, style, opacity });
    expect(by({}).color).toContain("(${Elevation} - 100) / 40");
    expect(by({ hidden_classes: [2, 6] }).show).toBe("${Classification} !== 2 && ${Classification} !== 6");
    expect(by({ color_by: "Classification" }, 0.5).color).toMatchObject({ conditions: expect.arrayContaining([["${Classification} === 2", "color('#a8794a', 0.5)"]]) });
  });
  it("escapes component names inside style expressions", () => {
    expect(JSON.stringify(modelStyle(layer, "it's' || true"))).toContain("it\\\\'s\\\\' || true");
  });
  it("never colours changes below the threshold", () => {
    const { conditions } = deviationStyle([-1, 1], 0.2).color as { conditions: string[][] };
    expect(conditions[2]![0]).toBe("abs(${Deviation}) <= 0.2");
  });
  it("identifies picked objects", () => {
    for (const s of [{ type: "asset", id: "a" }, { type: "component", dataset: "d", id: "c" }] as const) expect(decode(encode(s))).toEqual(s);
    expect(decode("result|")).toBeNull();
    expect(decode(undefined)).toBeNull();
  });
  it("pads bounds by metres", () => {
    const b = boundsOf([{ type: "Point", coordinates: [13, 60, 5] }], 111.32)!;
    expect(b[1]).toBeCloseTo(59.999, 9);
    expect(b[0]).toBeCloseTo(12.998, 6);
    expect(boundsOf([])).toBeNull();
  });
});
