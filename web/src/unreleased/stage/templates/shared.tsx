import { useEffect, useState } from "react";

import type { ActionKind, StageScreen, TemplateId, VoiceAnchor } from "../types";

export interface StageAction {
  action: ActionKind;
  anchor?: string | null;
  payload?: Record<string, unknown>;
}

export interface TemplateProps<T extends TemplateId> {
  screen: StageScreen<T>;
  targeted: ReadonlySet<string>; // anchor refs to pulse now ("#1")
  changed: ReadonlySet<string>; // anchor refs changed by the last patch (glow / animate)
  onAction: (action: StageAction) => void;
}

const ENTITY_WORD: Record<VoiceAnchor["entity_type"], string> = {
  area: "Area",
  place: "Place",
  slot: "Slot",
  section: "Section",
  day: "Day",
};

/** Spoken accessible name for an anchored item, e.g. "Area 2, Okazaki". */
export function anchorAnnouncement(
  anchors: readonly VoiceAnchor[],
  ref: string,
  fallbackType: VoiceAnchor["entity_type"],
  fallbackLabel?: string,
): string {
  const found = anchors.find((a) => a.ref === ref);
  const typeWord = ENTITY_WORD[found?.entity_type ?? fallbackType];
  const num = ref.replace(/^#/, "");
  const label = found?.label ?? fallbackLabel;
  return label ? `${typeWord} ${num}, ${label}` : `${typeWord} ${num}`;
}

/** Up to two uppercase initials for an earth-hue fallback tile. */
export function titleInitials(title: string): string {
  const words = title.trim().split(/[\s-]+/).filter(Boolean);
  if (words.length >= 2) {
    return `${Array.from(words[0])[0] ?? ""}${Array.from(words[1])[0] ?? ""}`.toUpperCase();
  }
  const chars = Array.from(words[0] ?? "");
  return chars.slice(0, 2).join("").toUpperCase() || "?";
}

const EARTH_TONES = ["slate", "ochre", "plum"] as const;
export type EarthTone = (typeof EARTH_TONES)[number];

/** Deterministic earth-hue pick (DESIGN.md §2) for image fallbacks. */
export function earthToneFor(seed: string, index = 0): EarthTone {
  let hash = index;
  for (let i = 0; i < seed.length; i++) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return EARTH_TONES[hash % EARTH_TONES.length];
}

/** Human-readable duration: "45 min", "1 h", "1 h 30 min". */
export function formatDuration(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (!h) return `${m} min`;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** Photo with graceful earth-hue initials fallback when imageUrl is null or fails to load. */
export function StageImage({
  imageUrl,
  title,
  alt = "",
  index = 0,
  className = "",
}: {
  imageUrl: string | null;
  title: string;
  alt?: string;
  index?: number;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [imageUrl]);

  if (!imageUrl || failed) {
    const tone = earthToneFor(title, index);
    return (
      <div
        className={`stage-img-fallback stage-earth-${tone}${className ? ` ${className}` : ""}`}
        aria-hidden="true"
        data-fallback="true"
      >
        <span className="stage-img-initials">{titleInitials(title)}</span>
      </div>
    );
  }

  return (
    <img
      src={imageUrl}
      alt={alt}
      loading="lazy"
      className={`stage-img${className ? ` ${className}` : ""}`}
      onError={() => setFailed(true)}
    />
  );
}
