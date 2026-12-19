import type { CSSProperties, ReactNode } from "react";

import "./skeleton.css";

/**
 * A skeleton (DESIGN.md §5 States): a quiet placeholder the size of what is loading, so nothing moves when it
 * arrives. `width` and `height` are CSS lengths (`height` defaults to one line of the text around it). Wrap a group
 * in `<Loading>` so a screen reader hears "Loading…" once; the blocks themselves are hidden from it.
 */
export function Skeleton({
  width,
  height,
  block,
  round,
  className,
  style,
}: {
  width?: string | number;
  height?: string | number;
  /** Fill its own line (display: block) instead of sitting inline in text. */
  block?: boolean;
  round?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  const size = { "--sk-w": typeof width === "number" ? `${width}px` : width, "--sk-h": typeof height === "number" ? `${height}px` : height } as CSSProperties;
  const cls = ["skeleton", block && "is-block", round && "is-round", className].filter(Boolean).join(" ");
  return <span className={cls} style={{ ...size, ...style }} aria-hidden="true" />;
}

/** A group of skeletons announced once as "Loading…". */
export function Loading({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div role="status" aria-busy="true" className={className}>
      <span className="sr-only">Loading…</span>
      {children}
    </div>
  );
}

/** Rows as tall as real ones (a title and a sub-line left, a figure right), `rows` of them. */
export function SkeletonRows({ rows = 3 }: { rows?: number }) {
  return (
    <Loading>
      <ul className="skeleton-rows" aria-hidden="true">
        {Array.from({ length: rows }, (_, i) => (
          <li key={i}>
            <span className="skeleton-text">
              <Skeleton block width={i % 2 ? "46%" : "58%"} height={16} />
              <Skeleton block width="32%" height={12} />
            </span>
            <Skeleton width={72} height={16} />
          </li>
        ))}
      </ul>
    </Loading>
  );
}

/** "Where it went": the share bar and four category rows, as tall as the real ones. */
export function SkeletonSplit() {
  return (
    <Loading>
      <div className="split" aria-hidden="true">
        <Skeleton block height={14} round />
        <div className="skeleton-split-rows">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="skeleton-split-row">
              <Skeleton width={10} height={10} />
              <Skeleton block width={i % 2 ? "40%" : "52%"} height={16} />
              <Skeleton width={72} height={16} />
            </div>
          ))}
        </div>
      </div>
    </Loading>
  );
}

/** "Spending by month": the plot (the chart's own height) with its month labels and one legend line. */
export function SkeletonChart() {
  return (
    <Loading>
      <div className="month-chart" aria-hidden="true">
        <div className="skeleton-plot">
          {[48, 62, 40, 78, 55, 34].map((h, i) => (
            <Skeleton key={i} block height={`${h}%`} />
          ))}
        </div>
        <Skeleton block height={13} />
        <Skeleton block width="60%" height={13} />
      </div>
    </Loading>
  );
}
