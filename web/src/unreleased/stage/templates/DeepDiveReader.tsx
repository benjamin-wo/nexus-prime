import { useEffect, useId, useRef, useState } from "react";

import { Icon } from "../../../components/Icon";
import { Button } from "../../../components/ui/Button";
import { reducedMotion } from "../../../motion";
import type { ReaderSection } from "../types";
import { AnchorBadge } from "./AnchorBadge";
import { StageImage, type TemplateProps, anchorAnnouncement } from "./shared";

import "./templates.css";

type ReaderBodyBlock =
  | { kind: "p"; text: string }
  | { kind: "ul"; items: string[] };

/** Split plain-text reader bodies into paragraphs (blank-line separated) and bullet lists (`- ` lines). */
export function parseReaderBody(body: string): ReaderBodyBlock[] {
  const blocks: ReaderBodyBlock[] = [];
  let paraLines: string[] = [];
  let listItems: string[] = [];

  const flushPara = () => {
    if (paraLines.length > 0) {
      blocks.push({ kind: "p", text: paraLines.join(" ") });
      paraLines = [];
    }
  };

  const flushList = () => {
    if (listItems.length > 0) {
      blocks.push({ kind: "ul", items: listItems });
      listItems = [];
    }
  };

  for (const rawLine of body.replace(/\r\n?/g, "\n").split("\n")) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }
    if (trimmed.startsWith("- ")) {
      flushPara();
      const item = trimmed.slice(2).trim();
      if (item) listItems.push(item);
      continue;
    }
    flushList();
    paraLines.push(trimmed);
  }

  flushPara();
  flushList();
  return blocks;
}

function initialOpenMap(sections: readonly ReaderSection[], targeted: ReadonlySet<string>): Record<string, boolean> {
  const next: Record<string, boolean> = {};
  for (const s of sections) {
    next[s.anchor_ref] = s.default_open || targeted.has(s.anchor_ref);
  }
  return next;
}

/** Editorial deep-dive reader with collapsible anchored sections and optional pin toggle. */
export function DeepDiveReader({ screen, targeted, changed, onAction }: TemplateProps<"deep_dive_reader">) {
  const { subtitle, image_url, source_label, sections, pin_label, pinned } = screen.payload;
  const baseId = useId();
  const [screenKey, setScreenKey] = useState(screen.screen_id);
  const [openMap, setOpenMap] = useState<Record<string, boolean>>(() => initialOpenMap(sections, targeted));
  const sectionRefs = useRef<Map<string, HTMLElement>>(new Map());

  // Reset open state when switching to a different screen.
  if (screen.screen_id !== screenKey) {
    setScreenKey(screen.screen_id);
    setOpenMap(initialOpenMap(sections, targeted));
  }

  // Auto-open any newly targeted section synchronously on render.
  const targetedClosed = sections.filter((s) => targeted.has(s.anchor_ref) && !openMap[s.anchor_ref]);
  if (targetedClosed.length > 0) {
    setOpenMap((prev) => {
      const next = { ...prev };
      for (const s of targetedClosed) next[s.anchor_ref] = true;
      return next;
    });
  }

  // Scroll the first targeted section into view when `targeted` includes a section anchor.
  const firstTargetedRef = sections.find((s) => targeted.has(s.anchor_ref))?.anchor_ref ?? null;
  useEffect(() => {
    if (!firstTargetedRef) return;
    const el = sectionRefs.current.get(firstTargetedRef);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "nearest" });
    }
  }, [firstTargetedRef]);

  function toggleSection(ref: string) {
    setOpenMap((prev) => ({ ...prev, [ref]: !prev[ref] }));
  }

  return (
    <section className="stage-template stage-reader" aria-label={screen.title}>
      <header className="stage-reader-hero">
        <div className="stage-reader-media">
          <StageImage imageUrl={image_url} title={screen.title} alt={screen.title} />
        </div>
        <div className="stage-reader-head">
          {source_label && <span className="stage-reader-source">{source_label}</span>}
          {subtitle && <p className="stage-reader-subtitle">{subtitle}</p>}
          {pin_label && (
            <div className="stage-reader-actions">
              <Button
                variant={pinned ? "primary" : "secondary"}
                size="sm"
                aria-pressed={pinned}
                aria-label={pinned ? `Unpin: ${pin_label}` : pin_label}
                onClick={() => onAction({ action: pinned ? "unpin" : "pin", anchor: null })}
              >
                {pinned && <Icon name="check" size={16} />}
                <span>{pinned ? `Pinned · ${pin_label}` : pin_label}</span>
              </Button>
            </div>
          )}
        </div>
      </header>

      <div className="stage-reader-sections">
        {sections.map((section, idx) => {
          const isOpen = openMap[section.anchor_ref] ?? section.default_open;
          const isTargeted = targeted.has(section.anchor_ref);
          const isChanged = changed.has(section.anchor_ref);
          const panelId = `${baseId}-panel-${idx}`;
          const announcement = anchorAnnouncement(screen.anchors, section.anchor_ref, "section", section.heading);

          return (
            <article
              key={section.anchor_ref}
              ref={(node) => {
                if (node) sectionRefs.current.set(section.anchor_ref, node);
                else sectionRefs.current.delete(section.anchor_ref);
              }}
              className="stage-reader-section"
              data-anchor-ref={section.anchor_ref}
              data-targeted={isTargeted ? "true" : undefined}
              data-changed={isChanged ? "true" : undefined}
            >
              <button
                type="button"
                className="stage-reader-toggle"
                aria-expanded={isOpen}
                aria-controls={panelId}
                aria-label={announcement}
                onClick={() => toggleSection(section.anchor_ref)}
              >
                <AnchorBadge anchor={section.anchor_ref} targeted={isTargeted} changed={isChanged} />
                <span className="stage-reader-toggle-text">
                  <span className="stage-reader-heading">{section.heading}</span>
                  {section.summary && <span className="stage-reader-summary">{section.summary}</span>}
                </span>
                <Icon name="chevronDown" size={18} className="stage-reader-chevron" />
              </button>

              {isOpen && (
                <div id={panelId} className="stage-reader-body">
                  {parseReaderBody(section.body).map((block, bIdx) =>
                    block.kind === "ul" ? (
                      <ul key={bIdx} className="stage-reader-list">
                        {block.items.map((item, iIdx) => (
                          <li key={iIdx}>{item}</li>
                        ))}
                      </ul>
                    ) : (
                      <p key={bIdx}>{block.text}</p>
                    ),
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
