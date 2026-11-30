/**
 * Server timestamps: one parser and one formatter for the whole interface.
 *
 * Contract (backend/core/timeutils.py): the API returns every instant as
 * ISO 8601 UTC with a "Z" suffix, e.g. "2026-11-20T04:30:00Z". Values from
 * before that contract (or cached responses) have no suffix, e.g.
 * "2026-11-20T04:30:00"; they are UTC too and are read as UTC, never as
 * local time. A value with an explicit offset ("+05:30", "-05:00") is read
 * with that offset. Nothing here adds a fixed offset of its own: the instant
 * is parsed once and shown in the viewer's browser timezone.
 *
 * Officer-entered incident dates and times are wall-clock values, not
 * instants, and must not be passed through these functions.
 */

// date, time to minutes, optional seconds and fraction, optional zone
const SERVER_TIMESTAMP =
  /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:?\d{2})?$/i;

/**
 * The instant of a server timestamp, as milliseconds since the epoch, or
 * null for anything that is not a complete timestamp (null, undefined, "",
 * a date without a time, unparseable text).
 */
export function parseServerTimestamp(value) {
  if (typeof value !== "string") return null;
  const match = SERVER_TIMESTAMP.exec(value.trim());
  if (!match) return null;
  const [, day, hoursMinutes, seconds = "00", fraction = "", zone] = match;
  // Reject impossible values instead of letting the engine roll them over
  // (2026-02-30 would otherwise become 2 March)
  const [hours, minutes] = hoursMinutes.split(":").map(Number);
  if (hours > 23 || minutes > 59 || Number(seconds) > 59) return null;
  const midnight = Date.parse(`${day}T00:00:00Z`);
  if (!Number.isFinite(midnight) || new Date(midnight).toISOString().slice(0, 10) !== day) return null;
  // Canonical ECMAScript date-time text: milliseconds to three digits and an
  // explicit zone, so the engine never falls back to local-time parsing.
  const millis = fraction.padEnd(3, "0").slice(0, 3);
  let offset = (zone || "Z").toUpperCase();
  if (offset !== "Z" && !offset.includes(":")) offset = `${offset.slice(0, 3)}:${offset.slice(3)}`;
  const time = Date.parse(`${day}T${hoursMinutes}:${seconds}.${millis}${offset}`);
  return Number.isFinite(time) ? time : null;
}

const DISPLAY_OPTIONS = Object.freeze({
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

/**
 * A server timestamp in the viewer's timezone, e.g. "20 Nov 2026, 10:00 am"
 * in India for "2026-11-20T04:30:00Z". Returns null when the value is not a
 * timestamp.
 */
export function formatTimestamp(value) {
  const time = parseServerTimestamp(value);
  if (time === null) return null;
  return new Date(time).toLocaleString("en-IN", DISPLAY_OPTIONS);
}

/**
 * formatTimestamp with the page wording for missing and unreadable values:
 * "Not available" when there is no value, "Invalid date" when there is one
 * that cannot be read.
 */
export function displayTimestamp(value) {
  if (value === null || value === undefined || value === "") return "Not available";
  return formatTimestamp(value) ?? "Invalid date";
}
