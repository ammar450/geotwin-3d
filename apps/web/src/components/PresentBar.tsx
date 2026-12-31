"use client";

import { X } from "lucide-react";
import { useEffect } from "react";
import { useStore } from "@/lib/store";
import { PictureButton, present, VideoButton, VizSelect } from "@/panels/ViewPanel";
import { Button, IconButton } from "./ui";

/** The only controls of the presentation view. */
export function PresentBar() {
  const orbit = useStore((s) => s.orbit);
  useEffect(() => {
    const left = () => !document.fullscreenElement && useStore.getState().presenting && present(false);
    document.addEventListener("fullscreenchange", left);
    return () => document.removeEventListener("fullscreenchange", left);
  }, []);
  return (
    <div role="toolbar" aria-label="Presentation" className="absolute left-1/2 top-3 z-20 flex -translate-x-1/2 items-center gap-2 rounded-md border border-line bg-white/90 p-2 shadow-md">
      <VizSelect className="!w-60" />
      <Button aria-pressed={orbit} variant={orbit ? "primary" : "plain"} onClick={() => useStore.setState({ orbit: !orbit })}>
        Fly around
      </Button>
      <PictureButton />
      <VideoButton />
      <IconButton label="Leave presentation view" onClick={() => present(false)}>
        <X size={16} />
      </IconButton>
    </div>
  );
}
