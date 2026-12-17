import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";

import { BackLink } from "../../components/BackLink";
import { Button } from "../../components/ui";
import { formatMemoryDate, noteHref, type MemoryNoteData } from "./group";

/** One subject note: its memories oldest to newest, links to related notes, and a quiet chat prefill. */
export function MemoryNote({
  note,
  onPrefillChat,
}: {
  note: MemoryNoteData;
  onPrefillChat?: (text: string) => void;
}) {
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true });
  }, [note.key]);

  return (
    <div className="mem-note">
      <BackLink to="/settings/memory">All notes</BackLink>
      <h2 ref={headingRef} tabIndex={-1} className="mem-note-title">
        {note.name}
      </h2>
      <ul className="mem-lines">
        {note.memories.map((memory) => (
          <li key={memory.id} className="mem-line">
            {memory.happened_on && <span className="mem-date">{formatMemoryDate(memory.happened_on)} · </span>}
            <span>{memory.text}</span>
          </li>
        ))}
      </ul>
      {note.linked.length > 0 && (
        <div className="mem-linked">
          <span className="caption">Linked:</span>
          <div className="mem-linked-list">
            {note.linked.map((ref) => (
              <Link key={ref.key} className="mem-linked-link" to={noteHref(ref.kind, ref.name)}>
                {ref.name}
              </Link>
            ))}
          </div>
        </div>
      )}
      {onPrefillChat && (
        <div className="mem-note-foot">
          <Button variant="text" className="mem-change" onClick={() => onPrefillChat(`About ${note.name}: `)}>
            Change something
          </Button>
        </div>
      )}
    </div>
  );
}
