import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";

import { Chip } from "../../components/ui";

import "./space.css";

/** What a sheet's save hands back to the page: the change to send and what to say once it is done. `key` names the
 * change (so a retry of the very same one reuses its `op_id`, and a changed one does not), and `send` makes the
 * request. */
export type SpaceRequest = {
  key: string;
  message: string;
  send: (opId: string) => Promise<import("../../api/spaces").SpaceChange>;
};

/** What the page does with a request: it resolves to null when the change was made, or to the sentence to show
 * in the sheet when it was not. `keepOpen` leaves the sheet open on success (Save and add another), instead of
 * the usual close. */
export type Submit = (request: SpaceRequest, opts?: { keepOpen?: boolean }) => Promise<string | null>;

/** A pick of one from a few, as one radio group of chips with the arrow keys. */
export function Choice<T extends string>({
  label,
  value,
  options,
  onChange,
  disabled,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  const chips = useRef<(HTMLButtonElement | null)[]>([]);
  const labelId = useId();
  function move(event: KeyboardEvent, from: number) {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const to = (from + step + options.length) % options.length;
    onChange(options[to].value);
    chips.current[to]?.focus();
  }
  return (
    <div className="field-group">
      <span className="field-legend" id={labelId}>
        {label}
      </span>
      <div className="chips" role="radiogroup" aria-labelledby={labelId}>
        {options.map((o, i) => (
          <Chip
            key={o.value}
            ref={(el) => {
              chips.current[i] = el as HTMLButtonElement | null;
            }}
            role="radio"
            aria-checked={value === o.value}
            tabIndex={value === o.value ? 0 : -1}
            disabled={disabled}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => move(e, i)}
          >
            {o.label}
          </Chip>
        ))}
      </div>
    </div>
  );
}

/** A quiet line under a field. */
export function Hint({ children }: { children: ReactNode }) {
  return <p className="caption space-hint">{children}</p>;
}

/** A failure, in words, where the person is looking. */
export function FormError({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p id={id} className="error-text" role="alert">
      {children}
    </p>
  );
}
