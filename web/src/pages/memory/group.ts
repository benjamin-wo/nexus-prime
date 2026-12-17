import type { Memory, MemorySubject, MemorySubjectKind } from "../../api";

export const VALID_KINDS: ReadonlySet<MemorySubjectKind> = new Set(["person", "place", "trip", "habit"]);

export interface NoteRef {
  key: string;
  kind: MemorySubjectKind;
  name: string;
}

export interface MemoryNoteData extends NoteRef {
  /** Memories about this subject, oldest first (newest last). */
  memories: Memory[];
  /** Other subjects sharing at least one memory with this note. */
  linked: NoteRef[];
  latestUpdatedAt: string;
}

export interface MonthGroup {
  /** YYYY-MM */
  month: string;
  /** e.g. "October 2026" */
  label: string;
  /** Memories in this month, newest first. */
  memories: Memory[];
}

export interface GroupedMemories {
  people: MemoryNoteData[];
  placesAndTrips: MemoryNoteData[];
  habits: MemoryNoteData[];
  /** Facts and preferences with no subjects (including unsorted ones), newest first. */
  aboutYou: Memory[];
  /** Dated memories (and any undated subjectless episodes), grouped by month, newest first. */
  whatHappened: MonthGroup[];
  notesByKey: Map<string, MemoryNoteData>;
}

const DAY_FMT = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const MONTH_FMT = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

export function noteKey(kind: MemorySubjectKind, name: string): string {
  return `${kind}:${name.trim().toLowerCase()}`;
}

export function noteHref(kind: MemorySubjectKind, name: string): string {
  return `/settings/memory?note=${kind}:${encodeURIComponent(name)}`;
}

export function parseNoteParam(raw: string | null): { kind: MemorySubjectKind; name: string } | null {
  if (!raw) return null;
  const colon = raw.indexOf(":");
  if (colon <= 0) return null;
  const kind = raw.slice(0, colon) as MemorySubjectKind;
  const name = raw.slice(colon + 1).trim();
  if (!VALID_KINDS.has(kind) || !name) return null;
  return { kind, name };
}

export function formatMemoryDate(iso: string): string {
  const parts = iso.split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return iso;
  return DAY_FMT.format(new Date(Date.UTC(parts[0], parts[1] - 1, parts[2])));
}

export function formatMonthHeading(ym: string): string {
  const parts = ym.split("-").map(Number);
  if (parts.length !== 2 || parts.some(Number.isNaN)) return ym;
  return MONTH_FMT.format(new Date(Date.UTC(parts[0], parts[1] - 1, 1)));
}

function validSubjects(memory: Memory): MemorySubject[] {
  if (!Array.isArray(memory.subjects)) return [];
  return memory.subjects.filter(
    (s): s is MemorySubject =>
      Boolean(s) && typeof s.name === "string" && s.name.trim().length > 0 && VALID_KINDS.has(s.kind),
  );
}

function sortTimestamp(m: Memory): string {
  return m.happened_on ? `${m.happened_on}T00:00:00Z` : m.updated_at;
}

function compareNotes(a: MemoryNoteData, b: MemoryNoteData): number {
  if (b.memories.length !== a.memories.length) return b.memories.length - a.memories.length;
  if (b.latestUpdatedAt !== a.latestUpdatedAt) return b.latestUpdatedAt.localeCompare(a.latestUpdatedAt);
  return a.name.localeCompare(b.name);
}

export function groupMemories(items: readonly Memory[]): GroupedMemories {
  const noteBuckets = new Map<string, { kind: MemorySubjectKind; name: string; memories: Memory[]; latestUpdatedAt: string }>();
  const aboutYou: Memory[] = [];
  const monthBuckets = new Map<string, Memory[]>();

  for (const memory of items) {
    const subjects = validSubjects(memory);
    const seenOnMemory = new Set<string>();
    for (const subject of subjects) {
      const key = noteKey(subject.kind, subject.name);
      if (seenOnMemory.has(key)) continue;
      seenOnMemory.add(key);
      let bucket = noteBuckets.get(key);
      if (!bucket) {
        bucket = { kind: subject.kind, name: subject.name.trim(), memories: [], latestUpdatedAt: memory.updated_at };
        noteBuckets.set(key, bucket);
      }
      bucket.memories.push(memory);
      if (memory.updated_at > bucket.latestUpdatedAt) bucket.latestUpdatedAt = memory.updated_at;
    }

    if (memory.happened_on) {
      const ym = memory.happened_on.slice(0, 7);
      const list = monthBuckets.get(ym) ?? [];
      list.push(memory);
      monthBuckets.set(ym, list);
    } else if (memory.kind === "episode") {
      // Undated episodes still belong in "What happened" if they have no subjects (and stay reachable).
      if (subjects.length === 0) {
        const ym = memory.updated_at.slice(0, 7);
        const list = monthBuckets.get(ym) ?? [];
        list.push(memory);
        monthBuckets.set(ym, list);
      }
    } else if (subjects.length === 0) {
      aboutYou.push(memory);
    }
  }

  const notesByKey = new Map<string, MemoryNoteData>();
  const people: MemoryNoteData[] = [];
  const placesAndTrips: MemoryNoteData[] = [];
  const habits: MemoryNoteData[] = [];

  for (const [key, bucket] of noteBuckets) {
    const sortedMemories = [...bucket.memories].sort((a, b) => sortTimestamp(a).localeCompare(sortTimestamp(b)));
    const sharedCounts = new Map<string, { ref: NoteRef; count: number }>();
    for (const memory of sortedMemories) {
      const seenHere = new Set<string>();
      for (const subject of validSubjects(memory)) {
        const otherKey = noteKey(subject.kind, subject.name);
        if (otherKey === key || seenHere.has(otherKey)) continue;
        seenHere.add(otherKey);
        const other = noteBuckets.get(otherKey);
        if (!other) continue;
        const existing = sharedCounts.get(otherKey);
        if (existing) existing.count += 1;
        else sharedCounts.set(otherKey, { ref: { key: otherKey, kind: other.kind, name: other.name }, count: 1 });
      }
    }
    const linked = [...sharedCounts.values()]
      .sort((a, b) => (b.count !== a.count ? b.count - a.count : a.ref.name.localeCompare(b.ref.name)))
      .map((entry) => entry.ref);

    const note: MemoryNoteData = {
      key,
      kind: bucket.kind,
      name: bucket.name,
      memories: sortedMemories,
      linked,
      latestUpdatedAt: bucket.latestUpdatedAt,
    };
    notesByKey.set(key, note);
    if (note.kind === "person") people.push(note);
    else if (note.kind === "place" || note.kind === "trip") placesAndTrips.push(note);
    else habits.push(note);
  }

  people.sort(compareNotes);
  placesAndTrips.sort(compareNotes);
  habits.sort(compareNotes);
  aboutYou.sort((a, b) => b.updated_at.localeCompare(a.updated_at));

  const whatHappened: MonthGroup[] = [...monthBuckets.entries()]
    .sort(([a], [b]) => b.localeCompare(a))
    .map(([month, memories]) => ({
      month,
      label: formatMonthHeading(month),
      memories: [...memories].sort((a, b) => sortTimestamp(b).localeCompare(sortTimestamp(a))),
    }));

  return { people, placesAndTrips, habits, aboutYou, whatHappened, notesByKey };
}

export function searchMemories(items: readonly Memory[], query: string): Memory[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];
  return items.filter((memory) => {
    if (memory.text.toLowerCase().includes(needle)) return true;
    return validSubjects(memory).some((s) => s.name.toLowerCase().includes(needle));
  });
}

export function noteCountLabel(count: number): string {
  return `${count} ${count === 1 ? "note" : "notes"}`;
}
