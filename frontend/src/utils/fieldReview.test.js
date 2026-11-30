import { describe, expect, it } from "vitest";
import {
  availableActions,
  buildDecision,
  findOccurrences,
  readinessSummary,
  reasonRequired,
  typedValue,
} from "./fieldReview";
import FIXTURES from "../test/fieldReviewFixtures.json";

const field = (overrides = {}) => ({
  field_id: "IIF1.03A.OCC_TIME_FROM", type: "time", candidates: [], officer_values: [],
  not_stated_allowed: true, decision: null, revision: null, ...overrides,
});
const candidate = (value, id = value) => ({ candidate_id: id, value, evidence: { start: 0, end: 1, quote: "x" } });

describe("which decisions are offered", () => {
  it("one AI value: accept, edit, not stated; never manual", () => {
    expect(availableActions(field({ candidates: [candidate("21:30")] }))).toEqual(["accept", "edit", "not_stated"]);
  });

  it("conflicting values: choose (no plain accept)", () => {
    expect(availableActions(field({ candidates: [candidate("21:30"), candidate("22:15")] })))
      .toEqual(["choose", "edit", "not_stated"]);
  });

  it("the same value found twice is one value", () => {
    expect(availableActions(field({ candidates: [candidate("21:30", "a"), candidate("21:30", "b")] })))
      .toContain("accept");
  });

  it("no candidate: manual entry; not stated only for assessed informant fields", () => {
    expect(availableActions(field({ not_stated_allowed: false }))).toEqual(["manual"]);
  });

  it("reconfirm only for a decision made on an earlier transcript", () => {
    const needs = { value: "21:30", validity: "needs_review", review_reason: "transcript_changed" };
    expect(availableActions(field({ decision: needs }))).toContain("reconfirm");
    expect(availableActions(field({ decision: { ...needs, review_reason: "officer_value_changed" } })))
      .not.toContain("reconfirm");
  });

  it("reasons: always for edit and choose; beside a candidate for not stated", () => {
    const withCandidate = field({ candidates: [candidate("21:30")] });
    expect(reasonRequired(withCandidate, "edit")).toBe(true);
    expect(reasonRequired(withCandidate, "not_stated")).toBe(true);
    expect(reasonRequired(field(), "not_stated")).toBe(false);
    expect(reasonRequired(withCandidate, "accept", { candidate: withCandidate.candidates[0] })).toBe(false);
    const disagrees = field({ candidates: [candidate("21:30")], officer_values: [{ value: "22:00", source: "x" }] });
    expect(reasonRequired(disagrees, "accept", { candidate: disagrees.candidates[0] })).toBe(true);
  });
});

describe("decision requests", () => {
  it("carry the transcript and revision the officer saw", () => {
    const body = buildDecision({ transcript_id: "t2" }, field({ revision: 3 }), "manual", { value: "10:00", reason: " " });
    expect(body).toEqual({ field_id: "IIF1.03A.OCC_TIME_FROM", action: "manual", source_transcript_id: "t2",
      expected_revision: 3, value: "10:00" });
  });

  it("type the value for its field type, without validating it", () => {
    expect(typedValue("names", "A\n B ;C\n")).toEqual(["A", "B", "C"]);
    expect(typedValue("amount", "25,000")).toBe(25000);
    expect(typedValue("date", " 2026-03-03 ")).toBe("2026-03-03");
  });

  it("finds every place a quote occurs", () => {
    expect(findOccurrences("ab ab", "ab")).toEqual([
      { start: 0, end: 2, quote: "ab" }, { start: 3, end: 5, quote: "ab" }]);
    expect(findOccurrences("abc", "zz")).toEqual([]);
  });
});

describe("readiness summary", () => {
  it("reads the server's own readiness", () => {
    const summary = readinessSummary(FIXTURES.state_conflict);
    expect(summary.ready).toBe(false);
    expect(summary.requiredCount).toBe(FIXTURES.state_conflict.required_field_ids.length);
    expect(summary.missing.map((m) => m.field_id)).toContain("IIF1.01.DISTRICT");
    expect(summary.conflicts.map((f) => f.field_id)).toEqual(["IIF1.03A.OCC_TIME_FROM"]);
    expect(summary.reasons).toEqual(["Some required fields have no decision yet."]);
  });

  it("an approved case is reported as blocked by its approval", () => {
    expect(readinessSummary(FIXTURES.state_approved).reasons).toEqual(["The case is already approved."]);
  });
});
