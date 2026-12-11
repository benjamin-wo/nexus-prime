import { AnchorBadge } from "./AnchorBadge";
import { StageImage, type TemplateProps, anchorAnnouncement } from "./shared";

import "./templates.css";

/** Responsive 2x2 / 3x2 photo grid of areas with spoken anchor badges. */
export function VisualMoodboard({ screen, targeted, changed, onAction }: TemplateProps<"visual_moodboard">) {
  const { layout, items } = screen.payload;

  return (
    <section className="stage-template stage-moodboard" aria-label={screen.title}>
      <div className="stage-moodboard-grid" data-layout={layout}>
        {items.map((item, idx) => {
          const isTargeted = targeted.has(item.anchor_ref);
          const isChanged = changed.has(item.anchor_ref);
          const announcement = anchorAnnouncement(screen.anchors, item.anchor_ref, "area", item.title);

          return (
            <button
              key={item.anchor_ref}
              type="button"
              className="stage-moodboard-tile"
              aria-label={announcement}
              data-anchor-ref={item.anchor_ref}
              data-targeted={isTargeted ? "true" : undefined}
              data-changed={isChanged ? "true" : undefined}
              onClick={() => onAction({ action: "select_anchor", anchor: item.anchor_ref })}
            >
              <div className="stage-moodboard-media">
                <StageImage imageUrl={item.image_url} title={item.title} alt={item.title} index={idx} />
                <AnchorBadge
                  anchor={item.anchor_ref}
                  targeted={isTargeted}
                  changed={isChanged}
                  onPhoto
                  className="stage-moodboard-badge"
                />
              </div>
              <div className="stage-moodboard-caption">
                <span className="stage-moodboard-title">{item.title}</span>
                <span className="stage-moodboard-subtitle">{item.subtitle}</span>
                {item.attribution && <span className="stage-moodboard-attrib">{item.attribution}</span>}
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
