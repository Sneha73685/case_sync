/**
 * Timezone helpers for tests.
 *
 * The suite is meant to pass in any timezone; `npm run test:timezones` runs
 * it with TZ set (at process start) to UTC, Asia/Kolkata and
 * America/New_York. Expected display text is derived here from an instant
 * built with Date.UTC, independently of the parser under test
 * (utils/timestamps.js), so a value read as local time instead of UTC fails
 * in every zone except UTC itself.
 */

/** The timezone the test process runs in (TZ, or the system default). */
export function currentTimeZone() {
  return process.env.TZ || Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/**
 * The text the interface should show for a UTC instant (month 1-12), in
 * the test process's timezone.
 */
export function localDisplay(year, month, day, hour, minute, second = 0) {
  return new Date(Date.UTC(year, month - 1, day, hour, minute, second)).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
