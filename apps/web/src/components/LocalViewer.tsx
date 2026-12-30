"use client";

import { useEffect, useRef, useState } from "react";
import type { Dataset } from "@/lib/types";
import { useProject } from "@/lib/queries";

/**
 * Three.js view of a dataset in its own file coordinates, for data that has no place on Earth yet.
 * Clicking reports the exact source coordinate for use as a control point.
 */
export function LocalViewer({ dataset, marks, onPick }: { dataset: Dataset; marks: number[][]; onPick: (p: [number, number, number]) => void }) {
  const project = useProject();
  const host = useRef<HTMLDivElement>(null);
  const pick = useRef(onPick);
  const setMarks = useRef<((m: number[][]) => void) | null>(null);
  const [state, setState] = useState("Loading preview…");
  const file = `/api/projects/${project.id}/datasets/${dataset.id}/v${dataset.version}/files/${dataset.kind === "pointcloud" ? "preview.bin" : "model.glb"}`;

  const bounds = dataset.meta.bounds ? JSON.stringify(dataset.meta.bounds) : null;
  const modelOrigin = dataset.meta.origin ? JSON.stringify(dataset.meta.origin) : null;

  useEffect(() => {
    pick.current = onPick;
  });
  useEffect(() => setMarks.current?.(marks), [marks]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let stop = () => {};
    let gone = false;
    void (async () => {
      const THREE = await import("three");
      const { OrbitControls } = await import("three/addons/controls/OrbitControls.js");
      const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");
      const response = await fetch(file);
      if (!response.ok) throw new Error("no preview");
      const data = await response.arrayBuffer();
      const scene = new THREE.Scene();
      scene.background = new THREE.Color("#263236");
      scene.add(new THREE.HemisphereLight(0xffffff, 0x556066, 2.5));
      let object: InstanceType<typeof THREE.Object3D>;
      // Files store positions relative to an origin, because GPUs only have 32-bit floats.
      const origin = new THREE.Vector3();
      if (dataset.kind === "pointcloud") {
        const n = Math.floor(data.byteLength / 15);
        const xyz = new Float32Array(data, 0, n * 3);
        const g = new THREE.BufferGeometry();
        g.setAttribute("position", new THREE.BufferAttribute(xyz, 3));
        g.setAttribute("color", new THREE.BufferAttribute(new Uint8Array(data, n * 12, n * 3), 3, true));
        object = new THREE.Points(g, new THREE.PointsMaterial({ size: 2, sizeAttenuation: false, vertexColors: true }));
        // The preview is stored relative to the centre of the file's bounds.
        const b = bounds ? (JSON.parse(bounds) as number[]) : null;
        if (b) origin.set((b[0]! + b[3]!) / 2, (b[1]! + b[4]!) / 2, (b[2]! + b[5]!) / 2);
      } else {
        object = (await new GLTFLoader().parseAsync(data, "")).scene;
        // glTF is Y-up; the source files and the platform are Z-up.
        object.rotation.x = Math.PI / 2;
        if (modelOrigin) origin.fromArray(JSON.parse(modelOrigin) as number[]);
      }
      if (gone) return;
      scene.add(object);
      const box = new THREE.Box3().setFromObject(object);
      const size = box.getSize(new THREE.Vector3()).length() || 1;
      const centre = box.getCenter(new THREE.Vector3());
      const camera = new THREE.PerspectiveCamera(50, 1, size / 1000, size * 20);
      camera.up.set(0, 0, 1);
      camera.position.copy(centre).add(new THREE.Vector3(-0.5, -0.8, 0.6).multiplyScalar(size));
      const renderer = new THREE.WebGLRenderer({ antialias: true });
      el.append(renderer.domElement);
      const draw = () => renderer.render(scene, camera);
      const controls = new OrbitControls(camera, renderer.domElement);
      controls.target.copy(centre);
      controls.addEventListener("change", draw);
      const resize = new ResizeObserver(() => {
        renderer.setSize(el.clientWidth, el.clientHeight);
        camera.aspect = el.clientWidth / Math.max(1, el.clientHeight);
        camera.updateProjectionMatrix();
        draw();
      });
      resize.observe(el);
      controls.update();
      const pins = new THREE.Group();
      scene.add(pins);
      const showMarks = (list: number[][]) => {
        pins.clear();
        for (const m of list) {
          const s = new THREE.Mesh(new THREE.SphereGeometry(size / 150), new THREE.MeshBasicMaterial({ color: "#ffd23f" }));
          s.position.set(m[0]!, m[1]!, m[2]!).sub(origin);
          pins.add(s);
        }
        draw();
      };
      setMarks.current = showMarks;
      let down = [0, 0];
      const press = (e: PointerEvent) => (down = [e.clientX, e.clientY]);
      const release = (e: PointerEvent) => {
        if (Math.hypot(e.clientX - down[0]!, e.clientY - down[1]!) > 4) return;
        const r = renderer.domElement.getBoundingClientRect();
        const ray = new THREE.Raycaster();
        ray.params.Points.threshold = size / 400;
        ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
        const hits = ray.intersectObject(object, true);
        const hit = hits.sort((a, b) => (a.distanceToRay ?? 0) - (b.distanceToRay ?? 0) || a.distance - b.distance)[0];
        if (!hit) return;
        let p = hit.point.clone();
        // Use the measured point itself rather than the place where the ray passes it.
        if (hit.index !== undefined && object instanceof THREE.Points) p = new THREE.Vector3().fromBufferAttribute(object.geometry.getAttribute("position"), hit.index);
        p.add(origin);
        pick.current([p.x, p.y, p.z]);
      };
      renderer.domElement.addEventListener("pointerdown", press);
      renderer.domElement.addEventListener("pointerup", release);
      setState("");
      showMarks([]);
      stop = () => {
        resize.disconnect();
        controls.dispose();
        renderer.dispose();
        renderer.domElement.remove();
      };
    })().catch(() => !gone && setState("No preview is available for this file. Coordinates can still be typed in."));
    return () => {
      gone = true;
      setMarks.current = null;
      stop();
    };
  }, [file, dataset.kind, bounds, modelOrigin]);

  return (
    <div className="relative h-80 overflow-hidden rounded border border-line bg-[#263236]">
      <div ref={host} className="absolute inset-0 cursor-crosshair" data-testid="local-viewer" />
      {state && <p className="absolute inset-0 grid place-items-center p-4 text-center text-sm text-white/85">{state}</p>}
    </div>
  );
}
