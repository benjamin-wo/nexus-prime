import type React from "react";

import type { TemplateId } from "../types";
import { AnchorBadge } from "./AnchorBadge";
import { DeepDiveReader } from "./DeepDiveReader";
import { ItineraryTimeline } from "./ItineraryTimeline";
import { SideBySideComparison } from "./SideBySideComparison";
import { VisualMoodboard } from "./VisualMoodboard";
import type { StageAction, TemplateProps } from "./shared";

export type { AnchorBadgeProps, AnchorState } from "./AnchorBadge";
export type { StageAction, TemplateProps };

export const TEMPLATES: { [K in TemplateId]: React.ComponentType<TemplateProps<K>> } = {
  visual_moodboard: VisualMoodboard,
  side_by_side_comparison: SideBySideComparison,
  deep_dive_reader: DeepDiveReader,
  itinerary_timeline: ItineraryTimeline,
};

export { AnchorBadge, DeepDiveReader, ItineraryTimeline, SideBySideComparison, VisualMoodboard };
