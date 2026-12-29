import { Link, useLocation } from "react-router-dom";

import { useSpaces } from "../api/spaces";
import { LookDot } from "../spaces/LookDot";
import { Icon } from "./Icon";

/** The person's own spaces (ADR 0009): a dot in the look's colour, the title and the goal. Mounted only when the
 * feature is on for them, so a member without it asks the server for nothing. Nothing shows while it loads or if it
 * fails; with no spaces yet it says how to get one. */
export function YourSpaces({ words, close }: { words: string[]; close: () => void }) {
  const { pathname } = useLocation();
  const list = useSpaces(true);
  if (list.data === undefined) return null;
  const found = list.data.filter((s) => words.every((w) => `${s.title} ${s.goal_text ?? ""}`.toLowerCase().includes(w)));
  if (words.length > 0 && found.length === 0) return null;
  return (
    <section className="library-group" aria-labelledby="library-spaces">
      <h3 id="library-spaces">Your spaces</h3>
      {list.data.length === 0 ? (
        <p className="library-quiet">No spaces yet. Ask Prime to make one.</p>
      ) : (
        <nav aria-label="Your spaces">
          {found.map((s) => {
            const to = `/spaces/${s.id}`;
            const line = s.status === "archived" ? ["Archived", s.goal_text].filter(Boolean).join(" · ") : s.goal_text;
            return (
              <Link key={s.id} to={to} onClick={close} aria-current={pathname === to ? "page" : undefined}>
                <LookDot look={s.look} />
                <span>
                  <strong>{s.title}</strong>
                  {line && <small>{line}</small>}
                </span>
                <Icon name="chevron" size={16} />
              </Link>
            );
          })}
        </nav>
      )}
    </section>
  );
}
