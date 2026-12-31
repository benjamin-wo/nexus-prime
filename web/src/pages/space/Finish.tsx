import { useId } from "react";

import type { SpaceFinish } from "../../api/spaces";
import { Button } from "../../components/ui";
import type { Look } from "../../spaces/types";

/**
 * How a space has ended, drawn in its hero (ADR 0009, DESIGN.md "Spaces"). The server decides which it is and what it
 * says (`finish`, from `domain/space_progress.py`); this only draws it and hands what the person taps up.
 *
 * - reached: "Target reached, 5 days early" under a strip of the look (a chequered flag for track, bunting for party), with
 *   "Set a new target" and "Archive";
 * - passed: a plain heading, one line of facts the space holds and, until a note was written after the date, the
 *   question "How did it go?", which opens the add-note form, with "Archive".
 *
 * Nothing here archives by itself, and an archived space is not given one (the server sends none).
 */
export function Finish({
  finish,
  look,
  disabled,
  onNewTarget,
  onAsk,
  onArchive,
}: {
  finish: SpaceFinish;
  look: Look;
  disabled?: boolean;
  onNewTarget: (measureId: string) => void;
  onAsk: () => void;
  onArchive: () => void;
}) {
  const heading = useId();
  const reached = finish.state === "reached";
  return (
    <section className="space-finish" data-state={finish.state} aria-labelledby={heading}>
      {reached && <Art look={look} />}
      <h2 className="space-finish-title" id={heading}>
        {finish.title}
      </h2>
      {finish.recap && <p className="space-finish-recap">{finish.recap}</p>}
      <div className="space-finish-actions">
        {reached && finish.measure_id && (
          <Button variant="primary" disabled={disabled} onClick={() => onNewTarget(finish.measure_id!)}>
            Set a new target
          </Button>
        )}
        {!reached && finish.ask && (
          <Button variant="primary" disabled={disabled} onClick={onAsk}>
            How did it go?
          </Button>
        )}
        <Button variant="text" disabled={disabled} onClick={onArchive}>
          Archive
        </Button>
      </div>
    </section>
  );
}

/** The strip over a finished space's title: decoration only, in the look's own role tokens. */
function Art({ look }: { look: Look }) {
  const id = `finish-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  if (look === "party") {
    // Bunting: a swag of string with three flags hung from it, repeated across.
    return (
      <svg className="space-finish-art" data-art="bunting" aria-hidden="true" focusable="false" width="100%" height="44">
        <defs>
          <pattern id={id} width="120" height="44" patternUnits="userSpaceOnUse">
            <path className="fin-line" d="M0 2 Q60 12 120 2" />
            <path className="fin-1" d="M20 5.4 L40 5.4 L30 27Z" />
            <path className="fin-2" d="M50 7 L70 7 L60 28Z" />
            <path className="fin-3" d="M80 5.4 L100 5.4 L90 27Z" />
          </pattern>
        </defs>
        <rect width="100%" height="44" fill={`url(#${id})`} />
      </svg>
    );
  }
  // A chequered flag: two rows of squares in the look's ink and gold.
  return (
    <svg className="space-finish-art" data-art="chequer" aria-hidden="true" focusable="false" width="100%" height="44">
      <defs>
        <pattern id={id} width="44" height="44" patternUnits="userSpaceOnUse">
          <rect className="fin-ink" x="0" y="0" width="22" height="22" />
          <rect className="fin-1" x="22" y="0" width="22" height="22" />
          <rect className="fin-1" x="0" y="22" width="22" height="22" />
          <rect className="fin-ink" x="22" y="22" width="22" height="22" />
        </pattern>
      </defs>
      <rect width="100%" height="44" fill={`url(#${id})`} />
    </svg>
  );
}
