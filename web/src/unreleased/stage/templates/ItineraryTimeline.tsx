import {
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  closestCenter,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { useLayoutEffect, useRef, useState } from "react";

import { Icon, type IconName } from "../../../components/Icon";
import { Button } from "../../../components/ui/Button";
import { reducedMotion } from "../../../motion";
import type { FeasibilityIssue, ItinerarySlot, SlotKind, VoiceAnchor } from "../types";
import { AnchorBadge } from "./AnchorBadge";
import { type StageAction, type TemplateProps, anchorAnnouncement, formatDuration } from "./shared";

import "./templates.css";

const KIND_META: Record<SlotKind, { label: string; icon: IconName }> = {
  sight: { label: "Sight", icon: "place" },
  meal: { label: "Meal", icon: "food" },
  cafe: { label: "Cafe", icon: "sun" },
  reset: { label: "Reset", icon: "clock" },
  walk: { label: "Walk", icon: "walk" },
  shopping: { label: "Shopping", icon: "suitcase" },
  stay: { label: "Stay", icon: "stay" },
  flight: { label: "Flight", icon: "flight" },
  train: { label: "Train", icon: "train" },
};

const TRANSIT_META: Record<NonNullable<ItinerarySlot["transit_mode"]>, { label: string; icon: IconName }> = {
  walk: { label: "walk", icon: "walk" },
  transit: { label: "transit", icon: "transit" },
  drive: { label: "drive", icon: "car" },
};

function LockIcon() {
  return (
    <svg
      width={14}
      height={14}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="5" y="11" width="14" height="10" rx="2" />
      <path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </svg>
  );
}

interface SlotCardProps {
  slot: ItinerarySlot;
  dayKey: string;
  anchors: readonly VoiceAnchor[];
  issues: readonly FeasibilityIssue[];
  targeted: boolean;
  changed: boolean;
  registerEl: (slotId: string, node: HTMLElement | null) => void;
  onAction: (action: StageAction) => void;
}

function TimelineSlotItem({
  slot,
  dayKey,
  anchors,
  issues,
  targeted,
  changed,
  registerEl,
  onAction,
}: SlotCardProps) {
  const drag = useDraggable({ id: slot.slot_id, data: { slot } });
  const drop = useDroppable({ id: slot.slot_id, data: { slot } });

  const setCardRef = (node: HTMLElement | null) => {
    drag.setNodeRef(node);
    drop.setNodeRef(node);
    registerEl(slot.slot_id, node);
  };

  const kind = KIND_META[slot.kind];
  const announcement = anchorAnnouncement(anchors, slot.anchor_ref, "slot", slot.title);
  const isOver = drop.isOver && !drag.isDragging;

  const cardClass = [
    "stage-slot-card",
    drag.isDragging && "stage-slot-dragging",
    isOver && "stage-slot-over",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div
      ref={setCardRef}
      className={cardClass}
      data-slot-id={slot.slot_id}
      data-anchor-ref={slot.anchor_ref}
      data-targeted={targeted ? "true" : undefined}
      data-changed={changed ? "true" : undefined}
    >
      <button
        type="button"
        ref={drag.setActivatorNodeRef}
        className="stage-slot-grip"
        aria-label={`Reorder ${slot.title}`}
        {...drag.attributes}
        {...drag.listeners}
      >
        <span aria-hidden="true">⠿</span>
      </button>

      <div className="stage-slot-main">
        <button
          type="button"
          className="stage-slot-select"
          aria-label={announcement}
          onClick={() => onAction({ action: "select_anchor", anchor: slot.anchor_ref })}
        >
          <div className="stage-slot-top">
            <AnchorBadge anchor={slot.anchor_ref} targeted={targeted} changed={changed} />
            <span className="stage-slot-time">{slot.start}</span>
            <span className="stage-slot-duration">{formatDuration(slot.duration_min)}</span>
            <span className="stage-slot-kind">
              <Icon name={kind.icon} size={14} />
              <span>{kind.label}</span>
            </span>
            {slot.fixed_start && (
              <span className="stage-slot-lock" title="Fixed start time" data-fixed="true">
                <LockIcon />
                <span className="sr-only">Fixed start time</span>
              </span>
            )}
          </div>

          <div className="stage-slot-title-row">
            <span className="stage-slot-title">{slot.title}</span>
          </div>

          {(slot.opening || slot.rain_swap) && (
            <div className="stage-slot-meta">
              {slot.opening && <span className="stage-slot-opening">Hours {slot.opening}</span>}
              {slot.rain_swap && (
                <span className="stage-rain-tag">
                  <Icon name="rain" size={14} />
                  <span>Rain swap: {slot.rain_swap}</span>
                </span>
              )}
            </div>
          )}
        </button>

        {issues.map((issue) => (
          <div
            key={`${issue.kind}-${issue.message}`}
            className="stage-issue-pill"
            role="status"
            data-issue-kind={issue.kind}
          >
            <span className="stage-issue-text">
              <Icon name="warning" size={16} />
              <span>{issue.message}</span>
            </span>
            {issue.suggested_start && (
              <Button
                variant="secondary"
                size="sm"
                aria-label={`Shift to ${issue.suggested_start} for ${slot.title}`}
                onClick={() =>
                  onAction({
                    action: "apply_fix",
                    payload: { day_key: dayKey, slot_id: slot.slot_id },
                  })
                }
              >
                Shift to {issue.suggested_start}
              </Button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/** Day-tabbed vertical itinerary timeline with drag reorder, feasibility fixes, and FLIP motion. */
export function ItineraryTimeline({ screen, targeted, changed, onAction }: TemplateProps<"itinerary_timeline">) {
  const { days, active_day, issues } = screen.payload;
  const activeDay = days.find((d) => d.key === active_day) ?? days[0];
  const [draggingId, setDraggingId] = useState<string | null>(null);

  const slotElsRef = useRef<Map<string, HTMLElement>>(new Map());
  const prevRectsRef = useRef<Map<string, DOMRect>>(new Map());
  const prevDayKeyRef = useRef<string | null>(activeDay?.key ?? null);

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 5 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 180, tolerance: 8 } }),
    useSensor(KeyboardSensor),
  );

  const registerEl = (slotId: string, node: HTMLElement | null) => {
    if (node) slotElsRef.current.set(slotId, node);
    else slotElsRef.current.delete(slotId);
  };

  const slotOrderKey = activeDay ? activeDay.slots.map((s) => `${s.slot_id}:${s.start}`).join("|") : "";
  const changedKey = [...changed].sort().join(",");

  // FLIP animation for slots whose anchor is in `changed`.
  useLayoutEffect(() => {
    if (!activeDay) return;

    const currentRects = new Map<string, DOMRect>();
    for (const slot of activeDay.slots) {
      const el = slotElsRef.current.get(slot.slot_id);
      if (el) currentRects.set(slot.slot_id, el.getBoundingClientRect());
    }

    const sameDay = prevDayKeyRef.current === activeDay.key;
    const frames: number[] = [];
    const timers: number[] = [];

    if (sameDay && !reducedMotion() && prevRectsRef.current.size > 0) {
      for (const slot of activeDay.slots) {
        if (!changed.has(slot.anchor_ref)) continue;
        const el = slotElsRef.current.get(slot.slot_id);
        const prev = prevRectsRef.current.get(slot.slot_id);
        const curr = currentRects.get(slot.slot_id);
        if (!el || !prev || !curr) continue;

        const dx = prev.left - curr.left;
        const dy = prev.top - curr.top;
        if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) continue;

        el.style.transition = "none";
        el.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
        void el.offsetHeight;

        const frame = requestAnimationFrame(() => {
          el.style.transition = "transform var(--t-emphasis)";
          el.style.transform = "";
          const timer = window.setTimeout(() => {
            el.style.transition = "";
          }, 320);
          timers.push(timer);
        });
        frames.push(frame);
      }
    }

    prevRectsRef.current = currentRects;
    prevDayKeyRef.current = activeDay.key;

    return () => {
      for (const f of frames) cancelAnimationFrame(f);
      for (const t of timers) window.clearTimeout(t);
    };
  }, [activeDay, slotOrderKey, changedKey, changed]);

  function handleDragStart(event: DragStartEvent) {
    setDraggingId(String(event.active.id));
  }

  function handleDragEnd(event: DragEndEvent) {
    setDraggingId(null);
    if (!activeDay) return;
    const { active, over } = event;
    if (!over || active.id === over.id) return;

    const overIndex = activeDay.slots.findIndex((s) => s.slot_id === String(over.id));
    if (overIndex < 0) return;

    onAction({
      action: "reorder_slot",
      payload: {
        day_key: activeDay.key,
        slot_id: String(active.id),
        new_index: overIndex,
      },
    });
  }

  if (!activeDay) {
    return (
      <section className="stage-template stage-timeline" aria-label={screen.title}>
        <p className="muted">No days planned yet.</p>
      </section>
    );
  }

  const dayIssues = issues.filter((issue) => issue.day_key === activeDay.key);
  const draggingSlot = draggingId ? activeDay.slots.find((s) => s.slot_id === draggingId) : undefined;

  return (
    <section className="stage-template stage-timeline" aria-label={screen.title}>
      <div className="stage-day-tabs" role="tablist" aria-label="Itinerary days">
        {days.map((day) => {
          const isSelected = day.key === activeDay.key;
          return (
            <button
              key={day.key}
              type="button"
              role="tab"
              aria-selected={isSelected}
              aria-label={day.date ? `${day.label}, ${day.date}` : day.label}
              className="stage-day-tab"
              onClick={() => onAction({ action: "switch_tab", payload: { day_key: day.key } })}
            >
              {day.label}
            </button>
          );
        })}
      </div>

      <div role="tabpanel" aria-label={activeDay.label}>
        <div className="stage-day-header">
          <h3 className="stage-day-title">{activeDay.label}</h3>
          {activeDay.date && <span className="stage-day-date">{activeDay.date}</span>}
        </div>

        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDragCancel={() => setDraggingId(null)}
        >
          <ol className="stage-timeline-list">
            {activeDay.slots.map((slot, idx) => {
              const slotIssues = dayIssues.filter((i) => i.slot_id === slot.slot_id);
              const showTransit = slot.transit_to_next_min != null && idx < activeDay.slots.length - 1;
              const transitMeta = slot.transit_mode ? TRANSIT_META[slot.transit_mode] : null;

              return (
                <li key={slot.slot_id} className="stage-slot-wrap">
                  <TimelineSlotItem
                    slot={slot}
                    dayKey={activeDay.key}
                    anchors={screen.anchors}
                    issues={slotIssues}
                    targeted={targeted.has(slot.anchor_ref)}
                    changed={changed.has(slot.anchor_ref)}
                    registerEl={registerEl}
                    onAction={onAction}
                  />
                  {showTransit && (
                    <div className="stage-transit-row">
                      <span className="stage-transit-line" aria-hidden="true" />
                      <span className="stage-transit-pill">
                        {transitMeta && <Icon name={transitMeta.icon} size={14} />}
                        <span>
                          {slot.transit_to_next_min} min {transitMeta ? transitMeta.label : "travel"}
                        </span>
                      </span>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>

          <DragOverlay dropAnimation={null}>
            {draggingSlot && (
              <div className="stage-drag-preview">
                <AnchorBadge anchor={draggingSlot.anchor_ref} />
                <span>{draggingSlot.title}</span>
              </div>
            )}
          </DragOverlay>
        </DndContext>
      </div>
    </section>
  );
}
