import { describe, expect, it } from "vitest";
import { displayTimestamp, formatTimestamp, parseServerTimestamp } from "./timestamps";
import { currentTimeZone, localDisplay } from "../test/timezone";

// One instant, 2026-11-20 04:30:00 UTC, written every way the API (or an
// older response) can write it
const INSTANT = Date.UTC(2026, 10, 20, 4, 30, 0);
const SAME_INSTANT = [
  "2026-11-20T04:30:00Z",          // API contract
  "2026-11-20T04:30:00z",
  "2026-11-20T04:30:00",           // legacy, no offset: UTC
  "2026-11-20 04:30:00",           // legacy, space separator
  "2026-11-20T10:00:00+05:30",     // positive offset
  "2026-11-20T10:00:00+0530",
  "2026-11-19T23:30:00-05:00",     // negative offset
  "  2026-11-20T04:30:00Z  ",
];

// What the viewer must see for that instant in the zones the suite is run in
const EXPECTED_BY_ZONE = {
  UTC: "20 Nov 2026, 04:30 am",
  "Etc/UTC": "20 Nov 2026, 04:30 am",
  "Asia/Kolkata": "20 Nov 2026, 10:00 am",
  "Asia/Calcutta": "20 Nov 2026, 10:00 am",
  "America/New_York": "19 Nov 2026, 11:30 pm",
};

describe("parseServerTimestamp", () => {
  it.each(SAME_INSTANT)("reads %j as the same instant", (value) => {
    expect(parseServerTimestamp(value)).toBe(INSTANT);
  });

  it("keeps milliseconds and ignores digits beyond them", () => {
    expect(parseServerTimestamp("2026-11-20T04:30:00.123456Z")).toBe(INSTANT + 123);
    expect(parseServerTimestamp("2026-11-20T04:30:00.5")).toBe(INSTANT + 500);
  });

  it("accepts a time without seconds", () => {
    expect(parseServerTimestamp("2026-11-20T04:30Z")).toBe(INSTANT);
  });

  it.each([null, undefined, "", "   ", "not a date", "2026-11-20", "04:30:00", 1795149000000,
    "2026-02-30T00:00:00Z", "2026-13-01T00:00:00Z", "2026-11-20T24:00:00Z", "2026-11-20T04:60:00Z"])(
    "returns null for %j",
    (value) => {
      expect(parseServerTimestamp(value)).toBeNull();
    },
  );

  it("accepts a real leap day", () => {
    expect(parseServerTimestamp("2028-02-29T00:00:00Z")).toBe(Date.UTC(2028, 1, 29));
  });
});

describe("formatTimestamp", () => {
  it.each(SAME_INSTANT)("shows %j in the viewer's timezone", (value) => {
    expect(formatTimestamp(value)).toBe(localDisplay(2026, 11, 20, 4, 30));
  });

  it("shows the expected wall-clock time in the zone the suite runs in", () => {
    const expected = EXPECTED_BY_ZONE[currentTimeZone()];
    if (expected === undefined) return; // other zones are covered by the test above
    expect(formatTimestamp("2026-11-20T04:30:00Z")).toBe(expected);
    expect(formatTimestamp("2026-11-20T04:30:00")).toBe(expected);
  });

  it("returns null for anything that is not a timestamp", () => {
    for (const value of [null, undefined, "", "garbage"]) expect(formatTimestamp(value)).toBeNull();
  });
});

describe("displayTimestamp", () => {
  it("formats a timestamp", () => {
    expect(displayTimestamp("2026-11-20T04:30:00Z")).toBe(localDisplay(2026, 11, 20, 4, 30));
  });

  it("says when there is no value and when a value cannot be read", () => {
    expect(displayTimestamp(null)).toBe("Not available");
    expect(displayTimestamp(undefined)).toBe("Not available");
    expect(displayTimestamp("")).toBe("Not available");
    expect(displayTimestamp("garbage")).toBe("Invalid date");
  });
});
