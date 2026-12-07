import { useQuery } from "@tanstack/react-query";
import { type CSSProperties, Fragment, useState } from "react";
import { Link } from "react-router-dom";

import { api, type Booking, type LinkedPlace, type Me, type Trip, type TripDetail, type TripPhoto, type TripStop } from "../api";
import { Icon } from "../components/Icon";
import { formatShortDate } from "../format";
import { hasRoute, RouteDrawing } from "./RouteDrawing";
import { stopColor } from "./stopColor";
import { PlaceLine } from "./TripPlaces";

import "./travel.css";

export const day = (iso: string) => formatShortDate(iso, "UTC");

/** Today in the browser's own time zone, as YYYY-MM-DD. */
export const todayIso = () => new Date().toLocaleDateString("en-CA");

/** The cover behind a trip's header: its photo. With none, the block keeps its plain raised colour. */
export function coverStyle(trip: Pick<Trip, "photo">): CSSProperties | undefined {
  return trip.photo ? { backgroundImage: `url("${trip.photo.url}")` } : undefined;
}

/** How many stops a no-photo cover draws before it says "+N". */
export const ROUTE_MAX = 4;

/** The stops a no-photo cover draws, in itinerary order: the first `max` with a name, each with
 * its place in the full order (so its colour matches the stops row), and how many more there are. */
export function routeStops(stops: Pick<TripStop, "name">[] | null | undefined, max = ROUTE_MAX): { shown: { name: string; index: number }[]; more: number } {
  const named = (stops ?? []).map((s, index) => ({ name: s.name.trim(), index })).filter((s) => s.name !== "");
  return { shown: named.slice(0, max), more: Math.max(0, named.length - max) };
}

/** What stands in for a trip's photo when it has none: the destination's name, large and quiet,
 * with the stops under it in order, each a dot in its stop colour and a small name, joined by a
 * hairline. One stop is one dot; no stops is the name alone. Drawn from the stop names only, for the
 * trips whose stops have no places yet (with two or more places it is RouteDrawing instead), so it is
 * decoration: the card or header's own text names the trip.
 * `name={false}` (the trip page, whose title sits right under it) draws the route alone, and
 * with no stops nothing but the quiet surface. */
export function NoPhotoCover({ destination, stops, name = true, className = "" }: { destination: string; stops?: TripStop[] | null; name?: boolean; className?: string }) {
  const { shown, more } = routeStops(stops);
  return (
    <span className={`trip-cover ${className}`.trim()} aria-hidden="true">
      {name && <span className="trip-cover-name">{destination}</span>}
      {shown.length > 0 && (
        <span className="trip-cover-route">
          {shown.map((s, i) => (
            <Fragment key={s.index}>
              {i > 0 && <span className="trip-cover-link" />}
              <span className="trip-cover-stop">
                <span className="trip-cover-dot" style={{ background: stopColor(s.index) }} />
                <span className="trip-cover-label">{s.name}</span>
              </span>
            </Fragment>
          ))}
          {more > 0 && <span className="trip-cover-more">+{more}</span>}
        </span>
      )}
    </span>
  );
}

/** The small tile for a trip with no photo: the destination's first letter. */
export const tripInitial = (destination: string): string => Array.from(destination.trim())[0]?.toUpperCase() ?? "";

/** The photo's credit, as its licence asks: the author, the licence, a link to the photo.
 * A small info button on the cover shows it and hides it again. */
export function PhotoCredit({ photo }: { photo: TripPhoto }) {
  const [open, setOpen] = useState(false);
  const text = photo.spot ? `${photo.spot}. ${photo.credit}` : photo.credit;
  return (
    <div className="photo-credit-wrap">
      {open &&
        (photo.page ? (
          <a className="photo-credit" href={photo.page} target="_blank" rel="noopener noreferrer">
            {text}
          </a>
        ) : (
          <span className="photo-credit">{text}</span>
        ))}
      <button type="button" className="photo-credit-button" aria-label="Photo credit" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="info" size={18} />
      </button>
    </div>
  );
}

const initials = (name: string) =>
  name
    .split(/\s+/)
    .map((w) => w[0] ?? "")
    .join("")
    .slice(0, 2)
    .toUpperCase();

/** Companions as overlapping initials, like a collaborator stack. */
export function Companions({ names }: { names: string[] }) {
  if (names.length === 0) return null;
  const shown = names.slice(0, 3);
  return (
    <span className="avatars" aria-label={`With ${names.join(", ")}`} title={names.join(", ")}>
      {shown.map((n, i) => (
        <span key={`${n}-${i}`} className="avatar" aria-hidden="true">
          {initials(n)}
        </span>
      ))}
      {names.length > shown.length && (
        <span className="avatar more" aria-hidden="true">
          +{names.length - shown.length}
        </span>
      )}
    </span>
  );
}

/** "In 35 days", "Day 3 of 10", "Ended 4 Jan". */
export function tripWhen(trip: Pick<Trip, "status" | "day_number" | "days" | "end" | "days_until">): string {
  if (trip.status === "ongoing") return trip.day_number ? `Day ${trip.day_number} of ${trip.days}` : "On now";
  if (trip.status === "finished") return `Ended ${day(trip.end)}`;
  if (trip.days_until === 1) return "Tomorrow";
  return `In ${trip.days_until} days`;
}


/** "2 Jan to 5 Jan". */
export const tripDates = (trip: Pick<Trip, "start" | "end">): string => `${day(trip.start)} to ${day(trip.end)}`;

/** A trip on Travel's home: its photo, then where, when and who on white. The destination is
 * the link and stretches over the whole card. */
export function TripCard({ trip }: { trip: Trip }) {
  const nights = trip.days - 1;
  return (
    <li className="trip-card">
      {trip.photo ? (
        <span className="trip-card-photo" style={coverStyle(trip)} aria-hidden="true" />
      ) : hasRoute(trip.stops) ? (
        // No photo, but two stops with a place: the route drawn on the real map, in the photo's box.
        <RouteDrawing className="trip-card-drawing" stops={trip.stops} />
      ) : (trip.stops?.filter((st) => st.name.trim()).length ?? 0) > 1 ? (
        // Stops without places yet: the route as a slim strip; the title below already names the trip, and a
        // trip of one place (or none) gets no cover at all rather than an empty box.
        <NoPhotoCover className="trip-card-route" name={false} destination={trip.destination} stops={trip.stops} />
      ) : null}
      <span className="trip-card-body">
        <span className="trip-card-top">
          <Link className="trip-card-link" to={`/travel/trips/${trip.id}`}>
            {trip.destination}
          </Link>
          <span className="trip-card-when">{tripWhen(trip)}</span>
        </span>
        <span className="trip-card-line">
          <span className="trip-card-meta">
            {tripDates(trip)} · {trip.days} {trip.days === 1 ? "day" : "days"}
            {nights > 0 && ` · ${nights} ${nights === 1 ? "night" : "nights"}`}
          </span>
          <Companions names={trip.companions} />
        </span>
        {isMember(trip) && <span className="trip-card-meta">{sharedBy(trip)}</span>}
      </span>
    </li>
  );
}

/** A past trip as a compact row: a small faded photo, the name (the link) and its dates. */
export function TripRow({ trip }: { trip: Trip }) {
  return (
    <li className="trip-row">
      <span className="trip-row-thumb" style={coverStyle(trip)} aria-hidden="true">
        {!trip.photo && tripInitial(trip.destination)}
      </span>
      <span className="trip-row-text">
        <Link className="trip-row-link" to={`/travel/trips/${trip.id}`}>
          {trip.destination}
        </Link>
        <span className="trip-row-dates">{tripDates(trip)}</span>
      </span>
    </li>
  );
}

export const sortKey = (b: Pick<Booking, "starts" | "at" | "segments" | "kind">) => `${b.starts}T${b.at ?? b.segments[0]?.departs?.slice(11) ?? (b.kind === "hotel" ? "15:00" : "00:00")}`;

const words = (text: string) =>
  text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);

/** Whether two words are the same allowing one letter's difference in longer ones
 * ("Cellar" and "Celler"). */
function alike(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.min(a.length, b.length) < 5 || Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  let j = 0;
  let edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      i += 1;
      j += 1;
      continue;
    }
    edits += 1;
    if (edits > 1) return false;
    if (a.length > b.length) i += 1;
    else if (b.length > a.length) j += 1;
    else {
      i += 1;
      j += 1;
    }
  }
  return edits + (a.length - i) + (b.length - j) <= 1;
}

/** An address that only repeats the entry's own name ("El Cellar" under "Girona ·
 * Sa Tuna · El Celler"): every word of it is already in the title. */
export function repeatsTitle(text: string, title: string): boolean {
  const mine = words(text);
  const theirs = words(title);
  return mine.length > 0 && mine.every((w) => theirs.some((t) => alike(w, t)));
}

/** A note that only says which day it is ("Day 3"), which the itinerary already shows. */
export const onlyNamesDay = (note: string) => /^\s*day\s*\d{1,2}\s*\.?\s*$/i.test(note);

type Leg = Booking["segments"][number];

/** A flight's or train's legs that leave on a day, and those that land on it. */
export const leavingOn = (b: Pick<Booking, "segments">, iso: string): Leg[] => b.segments.filter((s) => s.departs?.slice(0, 10) === iso);
export const landingOn = (b: Pick<Booking, "segments">, iso: string): Leg[] => b.segments.filter((s) => s.arrives?.slice(0, 10) === iso);

/** A flight or train on a day it only lands: shown as its arrival. */
export const landsOnly = (b: Pick<Booking, "kind" | "segments">, iso: string) =>
  (b.kind === "flight" || b.kind === "rail") && leavingOn(b, iso).length === 0 && landingOn(b, iso).length > 0;

/** "08:25 → 16:05", with the day when a leg lands on another one. Times are local
 * and always 24-hour, as on a boarding pass. */
export function legTimes(departs: string | null, arrives: string | null): string {
  const time = (iso: string) => iso.slice(11, 16);
  if (!departs) return arrives ? `arrives ${time(arrives)}` : "";
  if (!arrives) return `departs ${time(departs)}`;
  const nextDay = arrives.slice(0, 10) !== departs.slice(0, 10);
  return `${time(departs)} → ${time(arrives)}${nextDay ? ` (${day(arrives.slice(0, 10))})` : ""}`;
}

export function useHome(): string {
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/me") });
  return me.data?.user.home_currency ?? "";
}

/** The signed-in person's role in the app: "guest" can only open the trips they were invited
 * to, so anything that asks for their own trips, bookings or research waits on this. Undefined
 * until `/me` has loaded. */
export function useAppRole(): Me["user"]["role"] | undefined {
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/me") });
  return me.data?.user.role;
}

/** A trip the person was added to, rather than owns: the plan and no money. */
export const isMember = (trip: Pick<Trip, "role">): boolean => trip.role === "member";

/** Whose trip a shared one is, for the line under its title and on its card. */
export const sharedBy = (trip: Pick<Trip, "owner_name">): string => (trip.owner_name ? `Shared by ${trip.owner_name}` : "Shared with you");

/** Where it was booked and its reference, which the user can copy for the counter or the app. */
export function BookedWith({ booking }: { booking: Booking }) {
  const [copied, setCopied] = useState(false);
  if (!booking.reference && !booking.booked_via) return null;
  async function copy() {
    try {
      await navigator.clipboard.writeText(booking.reference ?? "");
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }
  return (
    <span className="caption">
      {booking.booked_via && `Booked on ${booking.booked_via}`}
      {booking.booked_via && booking.reference && " · "}
      {booking.reference && (
        <>
          Ref <strong className="num">{booking.reference}</strong>{" "}
          <button type="button" className="link-btn" onClick={() => void copy()} aria-label={`Copy reference ${booking.reference}`}>
            {copied ? "Copied" : "Copy"}
          </button>
        </>
      )}
      <br />
    </span>
  );
}

export function BookingLines({ booking, noTime = false }: { booking: Booking; noTime?: boolean }) {
  return (
    <>
      <KindLines booking={booking} noTime={noTime} />
      <PlaceLine booking={booking} />
      <BookedWith booking={booking} />
    </>
  );
}

/** What an entry says about its kind. ``glance``: only what reads at a glance (times and
 * dates), leaving the address and note for where the entry is opened. */
export function KindLines({ booking, noTime, glance = false }: { booking: Booking; noTime: boolean; glance?: boolean }) {
  // Nothing the entry's title or day already says.
  const note = !glance && booking.note && !onlyNamesDay(booking.note) && (
    <span className="caption">
      {booking.note}
      <br />
    </span>
  );
  if (booking.kind === "activity") {
    const address = !glance && booking.address && !repeatsTitle(booking.address, booking.title) ? booking.address : null;
    return (
      <>
        <span className="caption">
          {booking.at && !noTime && `${booking.at} · `}
          {address}
          {((booking.at && !noTime) || address) && <br />}
        </span>
        {note}
      </>
    );
  }
  if (booking.kind === "hotel") {
    return (
      <>
        <span className="caption">
          {booking.check_in && `Check in ${day(booking.check_in)}`}
          {booking.check_out && ` · out ${day(booking.check_out)}`}
          {!glance && booking.address && ` · ${booking.address}`}
          <br />
        </span>
        {note}
      </>
    );
  }
  return (
    <>
      {booking.segments.map((s, n) => (
        <span key={n} className="caption">
          {/* One leg is already named by the title; more get their own number and route. */}
          {booking.segments.length > 1 && `${[s.number, [s.origin, s.destination].filter(Boolean).join(" → ")].filter(Boolean).join(" ")} · `}
          {legTimes(s.departs, s.arrives)}
          <br />
        </span>
      ))}
    </>
  );
}

/** An entry's own link, to book or read more. */
export function OpenLink({ booking }: { booking: Booking }) {
  if (!booking.link) return null;
  return (
    <a className="caption entry-link" href={booking.link} target="_blank" rel="noopener noreferrer" aria-label={`Open the link for ${booking.title}`}>
      Open link ↗
    </a>
  );
}

/** The trip's stops: the ones the user saved, else those the hotels suggest. */
export function stopsOf(detail: TripDetail): TripStop[] {
  const saved = detail.trip.stops ?? [];
  return saved.length > 0 ? saved : (detail.suggested_stops ?? []);
}

/** The stop a day belongs to. On a travel day, where one stop ends and the next starts,
 * it's the one that starts that day. Null outside every stop. */
export function stopOfDay(stops: TripStop[], iso: string): TripStop | null {
  const within = stops.filter((s) => s.start <= iso && iso <= s.end);
  return within.find((s) => s.start === iso) ?? within[0] ?? null;
}

export { stopColor };

/** Plain words for what a place is, tried in order on its Google kind and its category. */
const KIND_WORDS: [RegExp, string][] = [
  [/(?<![\p{L}\p{N}])(temples?|shrines?|pagodas?|monaster(?:y|ies))(?![\p{L}\p{N}])/iu, "temples"],
  [/(?<![\p{L}\p{N}])(restaurants?|food|ramen|sushi|cafes?|cafés?|coffee|markets?|bakery|bakeries|izakayas?|eateries|noodles?)(?![\p{L}\p{N}])/iu, "food"],
  [/(?<![\p{L}\p{N}])(museums?|galler(?:y|ies))(?![\p{L}\p{N}])/iu, "museums"],
  [/(?<![\p{L}\p{N}])(parks?|gardens?|nature|hiking|forests?|beach(?:es)?|mountains?)(?![\p{L}\p{N}])/iu, "nature"],
  [/(?<![\p{L}\p{N}])(shopping|stores?|malls?|shops?|boutiques?)(?![\p{L}\p{N}])/iu, "shopping"],
  [/(?<![\p{L}\p{N}])(bars?|nightlife|pubs?|night clubs?|clubs?)(?![\p{L}\p{N}])/iu, "nightlife"],
];

function kindWord(...texts: (string | null | undefined)[]): string | null {
  for (const text of texts) {
    if (!text) continue;
    const hit = KIND_WORDS.find(([pattern]) => pattern.test(text));
    if (hit) return hit[1];
  }
  return null;
}

/** The entries' most common value (ties go to the first seen), best first. */
function commonest(values: string[]): string[] {
  const counts = new Map<string, number>();
  for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([v]) => v);
}

/** A day's name worked out from where its places are: the neighbourhood most of them
 * are in, and their one or two main kinds ("Gion · temples & food"). Only plans count
 * for kinds; hotels and flights don't. Null when nothing says. */
export function suggestLabel(entries: Booking[], linked: Map<string, LinkedPlace>): string | null {
  const area = commonest(entries.map((b) => linked.get(b.id)?.place.area?.trim() ?? "").filter(Boolean))[0];
  const kinds = commonest(
    entries
      .filter((b) => b.kind === "activity")
      .map((b) => kindWord(linked.get(b.id)?.place.kind, b.category))
      .filter((k): k is string => k !== null),
  ).slice(0, 2);
  const what = kinds.join(" & ");
  if (area && what) return `${area} · ${what}`;
  return area || what || null;
}
