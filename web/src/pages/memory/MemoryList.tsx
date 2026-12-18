import { useId } from "react";

import type { Memory } from "../../api";
import { Icon } from "../../components/Icon";
import { Button, Row, RowList } from "../../components/ui";
import {
  formatMemoryDate,
  noteCountLabel,
  noteHref,
  searchMemories,
  type GroupedMemories,
  type MemoryNoteData,
  type MonthGroup,
} from "./group";

const GROUP_LIMIT = 8;

function PlainMemoryLine({ memory }: { memory: Memory }) {
  return (
    <li className="mem-line">
      {memory.happened_on && <span className="mem-date">{formatMemoryDate(memory.happened_on)} · </span>}
      <span>{memory.text}</span>
    </li>
  );
}

function SubjectGroup({
  id,
  title,
  notes,
  expanded,
  onToggleExpand,
}: {
  id: string;
  title: string;
  notes: readonly MemoryNoteData[];
  expanded: boolean;
  onToggleExpand: () => void;
}) {
  if (notes.length === 0) return null;
  const shown = expanded ? notes : notes.slice(0, GROUP_LIMIT);
  const more = notes.length > GROUP_LIMIT;
  return (
    <section className="mem-group" aria-labelledby={id}>
      <h3 id={id} className="mem-group-title">
        {title}
      </h3>
      <RowList settle={false}>
        {shown.map((note) => (
          <Row
            key={note.key}
            title={note.name}
            trailing={noteCountLabel(note.memories.length)}
            to={noteHref(note.kind, note.name)}
          />
        ))}
      </RowList>
      {more && (
        <Button variant="text" className="mem-show-all" aria-expanded={expanded} onClick={onToggleExpand}>
          {expanded ? "Show fewer" : `Show all ${notes.length}`}
        </Button>
      )}
    </section>
  );
}

function MonthFold({
  group,
  open,
  onToggle,
}: {
  group: MonthGroup;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="mem-month">
      <button type="button" className="mem-month-toggle" aria-expanded={open} onClick={onToggle}>
        <span>
          {group.label} · {group.memories.length}
        </span>
        <Icon name={open ? "chevronDown" : "chevron"} size={16} />
      </button>
      {open && (
        <ul className="mem-lines">
          {group.memories.map((m) => (
            <PlainMemoryLine key={m.id} memory={m} />
          ))}
        </ul>
      )}
    </div>
  );
}

export function MemoryList({
  items,
  grouped,
  query,
  onQueryChange,
  expandedGroups,
  onToggleGroup,
  openMonths,
  onToggleMonth,
  onPrefillChat,
}: {
  items: readonly Memory[];
  grouped: GroupedMemories;
  query: string;
  onQueryChange: (next: string) => void;
  expandedGroups: Readonly<Record<string, boolean>>;
  onToggleGroup: (key: string) => void;
  openMonths: Readonly<Record<string, boolean>>;
  onToggleMonth: (month: string, defaultOpen: boolean) => void;
  onPrefillChat?: (text: string) => void;
}) {
  const searchId = useId();
  const searching = query.trim().length > 0;
  const matches = searching ? searchMemories(items, query) : [];

  const aboutYouExpanded = Boolean(expandedGroups.aboutYou);
  const aboutYouShown = aboutYouExpanded ? grouped.aboutYou : grouped.aboutYou.slice(0, GROUP_LIMIT);

  const monthsExpanded = Boolean(expandedGroups.whatHappened);
  const monthsShown = monthsExpanded ? grouped.whatHappened : grouped.whatHappened.slice(0, GROUP_LIMIT);

  return (
    <div className="mem-view">
      <div className="mem-search-wrap">
        <label className="sr-only" htmlFor={searchId}>
          Search what Nexus remembers
        </label>
        <input
          id={searchId}
          type="search"
          className="input mem-search"
          placeholder="Search what Nexus remembers"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
        />
      </div>

      {searching ? (
        matches.length === 0 ? (
          <p className="state">Nothing matches</p>
        ) : (
          <ul className="mem-lines">
            {matches.map((m) => (
              <PlainMemoryLine key={m.id} memory={m} />
            ))}
          </ul>
        )
      ) : (
        <div className="mem-groups">
          <SubjectGroup
            id="mem-people"
            title="People"
            notes={grouped.people}
            expanded={Boolean(expandedGroups.people)}
            onToggleExpand={() => onToggleGroup("people")}
          />
          <SubjectGroup
            id="mem-places"
            title="Places and trips"
            notes={grouped.placesAndTrips}
            expanded={Boolean(expandedGroups.placesAndTrips)}
            onToggleExpand={() => onToggleGroup("placesAndTrips")}
          />
          <SubjectGroup
            id="mem-habits"
            title="Habits"
            notes={grouped.habits}
            expanded={Boolean(expandedGroups.habits)}
            onToggleExpand={() => onToggleGroup("habits")}
          />

          {grouped.aboutYou.length > 0 && (
            <section className="mem-group" aria-labelledby="mem-about-you">
              <div className="mem-group-head">
                <h3 id="mem-about-you" className="mem-group-title">
                  About you
                </h3>
                {onPrefillChat && (
                  <Button variant="text" className="mem-change" onClick={() => onPrefillChat("About me: ")}>
                    Change something
                  </Button>
                )}
              </div>
              <ul className="mem-lines">
                {aboutYouShown.map((m) => (
                  <PlainMemoryLine key={m.id} memory={m} />
                ))}
              </ul>
              {grouped.aboutYou.length > GROUP_LIMIT && (
                <Button
                  variant="text"
                  className="mem-show-all"
                  aria-expanded={aboutYouExpanded}
                  onClick={() => onToggleGroup("aboutYou")}
                >
                  {aboutYouExpanded ? "Show fewer" : `Show all ${grouped.aboutYou.length}`}
                </Button>
              )}
            </section>
          )}

          {grouped.whatHappened.length > 0 && (
            <section className="mem-group" aria-labelledby="mem-what-happened">
              <h3 id="mem-what-happened" className="mem-group-title">
                What happened
              </h3>
              <div className="mem-months">
                {monthsShown.map((group, index) => {
                  const defaultOpen = index === 0;
                  const open = openMonths[group.month] ?? defaultOpen;
                  return (
                    <MonthFold
                      key={group.month}
                      group={group}
                      open={open}
                      onToggle={() => onToggleMonth(group.month, defaultOpen)}
                    />
                  );
                })}
              </div>
              {grouped.whatHappened.length > GROUP_LIMIT && (
                <Button
                  variant="text"
                  className="mem-show-all"
                  aria-expanded={monthsExpanded}
                  onClick={() => onToggleGroup("whatHappened")}
                >
                  {monthsExpanded ? "Show fewer" : `Show all ${grouped.whatHappened.length}`}
                </Button>
              )}
            </section>
          )}
        </div>
      )}
    </div>
  );
}
