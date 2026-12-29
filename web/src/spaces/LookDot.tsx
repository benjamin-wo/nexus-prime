import type { Look } from "./types";

import "./looks.css";
import "./lookdot.css";

/**
 * A small round dot in a look's own colour, for lists that name a space (Library's "Your spaces", the look picker).
 * The colour is the look's band 1, taken from the role tokens `looks.css` sets, so no colour is written anywhere
 * but there. It is drawn with `i` elements so a list's own rules for `span` never stretch it. The dot says nothing the words beside it do not, so it is hidden from screen readers.
 */
export function LookDot({ look }: { look: Look }) {
  return (
    <i className="look-dot" data-look={look} aria-hidden="true">
      <i className="look-dot-fill" data-band={1} />
    </i>
  );
}
