import { useId, useState } from "react";
import type { ReactNode } from "react";

import type { BlockProps, NotesData } from "../types";
import "./notes.css";

/**
 * Notes (ADR 0009, plan step 1.7): free text, newest first, and the block a note-only space falls back to.
 *
 * Each note is a card cut like a sticky note: a punched tab at the top, one corner rounded further, and the
 * look's three marks taken in turn. The newest is set larger. Past `visible` notes a "See all" button opens the
 * rest in place. A tap on a note hands `open_item` up through `onAction`; without `onAction` the notes are plain
 * text. Line breaks in a note are kept.
 */

type Note = NotesData["notes"][number];

function NoteBody({ note }: { note: Note }): ReactNode {
  return (
    <>
      {note.dateText && <span className="blk-notes-date">{note.dateText}</span>}
      <span className="blk-notes-text">{note.text}</span>
    </>
  );
}

export function Notes({ heading, data, onAction }: BlockProps<"notes">) {
  const [open, setOpen] = useState(false);
  const moreId = useId();
  const notes = data.notes;
  const visible = Math.max(1, Math.floor(Number.isFinite(data.visible) ? data.visible : notes.length));
  const extra = notes.length - visible;

  if (notes.length === 0) {
    return (
      <div className="blk-notes blk-notes-empty">
        <svg viewBox="0 0 24 24" width="28" height="28" aria-hidden="true" focusable="false" className="blk-notes-glyph">
          <path d="M6 3.5h8.5L19 8v12.5H6zM9 12.5h7M9 16.5h7" />
        </svg>
        <p>No notes yet.</p>
      </div>
    );
  }

  const shown = open || extra <= 0 ? notes : notes.slice(0, visible);
  return (
    <div className="blk-notes">
      <ul className="blk-notes-cards" id={moreId} aria-label={heading || undefined}>
        {shown.map((note, i) => (
          <li className="blk-notes-card" key={note.itemId} data-mark={(i % 3) + 1} data-first={i === 0}>
            {onAction ? (
              <button type="button" className="blk-notes-body blk-notes-open" onClick={() => onAction({ name: "open_item", itemId: note.itemId })}>
                <NoteBody note={note} />
              </button>
            ) : (
              <div className="blk-notes-body">
                <NoteBody note={note} />
              </div>
            )}
          </li>
        ))}
      </ul>
      {extra > 0 && (
        <button type="button" className="blk-notes-more" aria-expanded={open} aria-controls={moreId} onClick={() => setOpen((v) => !v)}>
          {open ? "Show fewer" : `See all ${notes.length}`}
        </button>
      )}
    </div>
  );
}
