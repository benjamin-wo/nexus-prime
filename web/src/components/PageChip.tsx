import { Icon } from "./Icon";

/** What chat is looking at, in the app's own words, with a way to turn it off for this chat. The text is a polite
 * status, so a screen reader hears the change when it is turned off (or the page behind it moves). */
export function PageChip({ name, off, onToggle }: { name: string; off: boolean; onToggle: () => void }) {
  return (
    <div className="chat-context" role="group" aria-label="The page Prime can see">
      <span className="chat-context-text" role="status">
        {off ? (
          "Page not shared"
        ) : (
          <>
            <span aria-hidden="true">In: </span>
            <span className="sr-only">Prime can see this page: </span>
            {name}
          </>
        )}
      </span>
      <button
        type="button"
        className="chat-context-btn"
        aria-label={off ? "Share this page with Prime" : "Stop sharing this page with Prime"}
        onClick={onToggle}
      >
        {off ? "Share" : <Icon name="x" />}
      </button>
    </div>
  );
}
