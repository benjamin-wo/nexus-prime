import type { CSSProperties } from "react";

import { Icon } from "../../../components/Icon";
import { AnchorBadge } from "./AnchorBadge";
import { StageImage, type TemplateProps, anchorAnnouncement } from "./shared";

import "./templates.css";

/** 2-3 column comparison with selectable column headers and best-cell metric highlighting. */
export function SideBySideComparison({ screen, targeted, changed, onAction }: TemplateProps<"side_by_side_comparison">) {
  const { columns, metrics } = screen.payload;
  const colStyle = { "--stage-cols": Math.max(columns.length, 1) } as CSSProperties;

  return (
    <section className="stage-template stage-compare" aria-label={screen.title}>
      <div className="stage-compare-wrap">
        <div className="stage-compare-grid" style={colStyle}>
          <div className="stage-compare-headers">
            <div className="stage-compare-spacer" aria-hidden="true" />
            {columns.map((col, idx) => {
              const isTargeted = targeted.has(col.anchor_ref);
              const isChanged = changed.has(col.anchor_ref);
              const announcement = anchorAnnouncement(screen.anchors, col.anchor_ref, "area", col.title);

              return (
                <button
                  key={col.anchor_ref}
                  type="button"
                  className="stage-compare-col-btn"
                  aria-label={announcement}
                  data-anchor-ref={col.anchor_ref}
                  data-targeted={isTargeted ? "true" : undefined}
                  data-changed={isChanged ? "true" : undefined}
                  onClick={() => onAction({ action: "select_anchor", anchor: col.anchor_ref })}
                >
                  <div className="stage-compare-media">
                    <StageImage imageUrl={col.image_url} title={col.title} alt={col.title} index={idx} />
                    <AnchorBadge
                      anchor={col.anchor_ref}
                      targeted={isTargeted}
                      changed={isChanged}
                      onPhoto
                      className="stage-compare-badge"
                    />
                  </div>
                  <div className="stage-compare-col-body">
                    {col.badge && <span className="stage-compare-tag">{col.badge}</span>}
                    <span className="stage-compare-title">{col.title}</span>
                    <span className="stage-compare-subtitle">{col.subtitle}</span>
                  </div>
                </button>
              );
            })}
          </div>

          <div className="stage-compare-metrics" role="table" aria-label={`${screen.title} metrics`}>
            {metrics.map((metric) => (
              <div key={metric.label} className="stage-compare-row" role="row">
                <div className="stage-compare-metric-label" role="rowheader">
                  {metric.label}
                </div>
                {columns.map((col, colIdx) => {
                  const value = metric.values[colIdx] ?? "—";
                  const isBest = metric.best_index === colIdx;
                  return (
                    <div
                      key={col.anchor_ref}
                      role="cell"
                      className={`stage-compare-cell${isBest ? " stage-compare-best" : ""}`}
                      data-best={isBest ? "true" : undefined}
                    >
                      {isBest && <Icon name="check" size={14} className="stage-compare-best-icon" />}
                      <span>
                        {value}
                        {isBest && <span className="sr-only"> (best option)</span>}
                      </span>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
