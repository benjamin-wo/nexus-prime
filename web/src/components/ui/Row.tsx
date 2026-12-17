import { Children, cloneElement, type HTMLAttributes, isValidElement, type MouseEventHandler, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { useSettling } from "../../motion";

import "./row.css";

/**
 * Rows (DESIGN.md §5 Rows): a title and a muted sub-line on the left, a figure or a plain word right-aligned on the
 * right (tabular), and maybe a few small actions. At least 56px tall; rows in a `RowList` are divided by a
 * `--border-card` hairline, the last without one. No icon tile, no card, no badge.
 *
 * With `to` (a route), `href` (a plain link) or `onClick` the title, sub-line and trailing figure are one link or
 * button, so the whole row is pressable; `actions` stay outside it, as their own buttons.
 *
 * A row whose React `key` first shows up after the list's first render (Prime or the entry sheet just
 * added it) settles in: it drops in with a little give and a brief green tint (DESIGN.md §6). Rows with
 * no explicit `key` can't be told apart, so they never do; `settle={false}` keeps a list still (rows
 * that appear because the person opened "See all").
 */
export function RowList({
  className,
  children,
  settle = true,
  ...rest
}: HTMLAttributes<HTMLUListElement> & { settle?: boolean }) {
  const keys = rowKeys(children);
  const settling = useSettling(keys, settle);
  return (
    <ul className={className ? `row-list ${className}` : "row-list"} {...rest}>
      {Children.toArray(children).map((child) =>
        isValidElement<RowProps>(child) && child.type === Row && child.key !== null && settling.has(child.key)
          ? cloneElement(child, { settle: true })
          : child,
      )}
    </ul>
  );
}

/** The explicit keys of the `Row`s in `children`, as `Children.toArray` writes them (".$id": a key the
 * author gave carries a "$"; an index React made up doesn't, and says nothing about which row is which). */
function rowKeys(children: ReactNode): string[] {
  return Children.toArray(children).flatMap((child) =>
    isValidElement(child) && child.type === Row && child.key?.includes("$") ? [child.key] : [],
  );
}

export interface RowProps {
  /** A short column that leads the row inside its link (Today's "Tomorrow", "In 3 days"): the row's "when". */
  lead?: ReactNode;
  title: ReactNode;
  /** One muted line under the title. */
  sub?: ReactNode;
  /** A figure or a plain word at the right, tabular. */
  trailing?: ReactNode;
  /** Small buttons at the end of the row, outside the row's own link. */
  actions?: ReactNode;
  /** A route: the row is a router link. */
  to?: string;
  /** A plain link (e.g. one that leaves the app). */
  href?: string;
  /** The row is a button. */
  onClick?: MouseEventHandler<HTMLButtonElement>;
  /** The accessible name of the row's link or button, when its text read in order isn't it. */
  label?: string;
  /** On the `li`. */
  className?: string;
  /** More under the row, still inside it (a confirm view, a form): the whole width of the row. */
  children?: ReactNode;
  /** Set by `RowList` for a row added after the list first showed: it settles in. */
  settle?: boolean;
}

export function Row({ lead, title, sub, trailing, actions, to, href, onClick, label, className, children, settle }: RowProps) {
  const body = (
    <>
      {lead != null && lead !== false && <span className="row-lead">{lead}</span>}
      <span className="row-text">
        <span className="row-title">{title}</span>
        {sub != null && sub !== false && <span className="row-sub">{sub}</span>}
      </span>
      {trailing != null && trailing !== false && <span className="row-trailing">{trailing}</span>}
    </>
  );
  let line: ReactNode;
  if (to !== undefined) {
    line = (
      <Link className="row-line row-press" to={to} aria-label={label}>
        {body}
      </Link>
    );
  } else if (href !== undefined) {
    line = (
      <a className="row-line row-press" href={href} aria-label={label}>
        {body}
      </a>
    );
  } else if (onClick) {
    line = (
      <button type="button" className="row-line row-press" onClick={onClick} aria-label={label}>
        {body}
      </button>
    );
  } else {
    line = <div className="row-line">{body}</div>;
  }
  return (
    <li className={["row-item", settle && "row-settle", className].filter(Boolean).join(" ")}>
      {line}
      {actions != null && actions !== false && <span className="row-actions-end">{actions}</span>}
      {children != null && children !== false && <div className="row-more">{children}</div>}
    </li>
  );
}
