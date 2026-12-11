import { useEffect, useState } from "react";

import "./templates.css";

export type AnchorState = "normal" | "targeted" | "changed";

export interface AnchorBadgeProps {
  /** Spoken handle, e.g. "#2" */
  anchor: string;
  /** Currently targeted by look-and-talk (`stage.target`) */
  targeted?: boolean;
  /** Recently modified by `stage.patch` (2-second accent glow then settles) */
  changed?: boolean;
  /** Visual styling when placed on top of a photo */
  onPhoto?: boolean;
  /** Optional accessible name when used standalone; omit when inside a labelled control */
  label?: string;
  className?: string;
}

const CHANGED_SETTLE_MS = 2000;

/** High-contrast numbered spoken handle ("#2") for look-and-talk. */
export function AnchorBadge({
  anchor,
  targeted = false,
  changed = false,
  onPhoto = false,
  label,
  className,
}: AnchorBadgeProps) {
  const [prevChanged, setPrevChanged] = useState(changed);
  const [glowing, setGlowing] = useState(changed);

  // Sync on the same render frame when `changed` toggles, StrictMode-safe.
  if (changed !== prevChanged) {
    setPrevChanged(changed);
    setGlowing(changed);
  }

  useEffect(() => {
    if (!glowing) return;
    const timer = window.setTimeout(() => setGlowing(false), CHANGED_SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [glowing]);

  const state: AnchorState = targeted ? "targeted" : glowing ? "changed" : "normal";

  const classes = [
    "stage-anchor",
    onPhoto && "stage-anchor-photo",
    state === "targeted" && "stage-anchor-targeted",
    state === "changed" && "stage-anchor-changed",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <span
      className={classes}
      data-anchor={anchor}
      data-state={state}
      data-targeted={targeted ? "true" : undefined}
      data-changed={glowing ? "true" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {anchor}
    </span>
  );
}
