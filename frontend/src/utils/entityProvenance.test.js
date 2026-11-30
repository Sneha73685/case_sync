import { describe, expect, it } from "vitest";
import {
  ENTITY_CATEGORIES,
  backedValues,
  classifyValues,
  describeSpans,
  incidentComparison,
  isQualifyingSpan,
  sourceTextOf,
  valueProvenance,
} from "./entityProvenance";

const TEXT = "My name is Asha Verma. I saw Mr. Ravi Kumar near Lakeview Market on 12/03/2026.";
const chars = Array.from(TEXT);

// A span for `word` at its real offsets in `text`
function span(word, overrides = {}, text = TEXT, occurrence = 0) {
  let start = -1;
  for (let i = 0; i <= occurrence; i += 1) start = text.indexOf(word, start + 1);
  return { entity_group: "PER", word, start, end: start + Array.from(word).length, score: null, source: "regex", ...overrides };
}

describe("qualifying spans", () => {
  it.each([
    ["person_names", "Asha Verma", "PER"],
    ["locations", "Lakeview Market", "LOC"],
    ["dates", "12/03/2026", "DATE"],
  ])("accepts regex output of the category's group (%s)", (category, word, group) => {
    expect(isQualifyingSpan(span(word, { entity_group: group }), category, chars)).toBe(true);
  });

  it.each([
    ["person_names", ["PER", "PERSON", "B-PER", "I-PER"]],
    ["locations", ["LOC", "LOCATION", "GPE", "B-LOC", "I-LOC"]],
    ["dates", ["DATE", "TIME", "B-DATE", "I-DATE"]],
  ])("accepts promoted model output of every %s type", (category, types) => {
    expect(ENTITY_CATEGORIES[category].modelTypes).toEqual(types);
    for (const type of types) {
      const model = span("Asha Verma", { source: "model", entity_group: type, promoted: true, score: 0.9 });
      expect(isQualifyingSpan(model, category, chars)).toBe(true);
    }
  });

  it("reads the model type from 'entity' when there is no 'entity_group'", () => {
    const { entity_group: _ignored, ...rest } = span("Asha Verma", { source: "model", promoted: true });
    expect(isQualifyingSpan({ ...rest, entity: "B-PER" }, "person_names", chars)).toBe(true);
  });

  it.each([
    ["model output not promoted", { source: "model", promoted: false }],
    ["model output without promotion", { source: "model" }],
    ["promotion not exactly true", { source: "model", promoted: "true" }],
    ["promotion truthy number", { source: "model", promoted: 1 }],
    ["wrong category (regex LOC for names)", { entity_group: "LOC" }],
    ["wrong category (model LOC for names)", { source: "model", promoted: true, entity_group: "LOC" }],
    ["regex with a model-only type", { entity_group: "PERSON" }],
    ["unknown source", { source: "officer" }],
    ["no source", { source: undefined }],
    ["wrong offsets", { start: 1 }],
    ["offsets past the end", { end: chars.length + 1 }],
    ["reversed offsets", { start: 20, end: 11 }],
    ["string offsets", { start: "11", end: "21" }],
    ["boolean offsets", { start: true }],
    ["empty word", { word: "" }],
    ["non-string word", { word: 42 }],
  ])("rejects %s", (_name, overrides) => {
    expect(isQualifyingSpan(span("Asha Verma", overrides), "person_names", chars)).toBe(false);
  });

  it.each([null, undefined, "PER", 5, [], [span("Asha Verma")]])("rejects a malformed span (%s)", (value) => {
    expect(isQualifyingSpan(value, "person_names", chars)).toBe(false);
  });

  it("rejects an unknown category", () => {
    expect(isQualifyingSpan(span("Asha Verma"), "phone_numbers", chars)).toBe(false);
  });

  it("counts offsets in code points, as the backend (Python) does", () => {
    const text = "😀 Mr. Asha Verma";
    // In code points "Asha Verma" starts at 6; in UTF-16 units it would be 7
    const astral = { entity_group: "PER", word: "Asha Verma", start: 6, end: 16, source: "regex" };
    expect(isQualifyingSpan(astral, "person_names", Array.from(text))).toBe(true);
    expect(isQualifyingSpan({ ...astral, start: 7, end: 17 }, "person_names", Array.from(text))).toBe(false);
  });

  it("checks Hindi spans against the text", () => {
    const text = "मेरा नाम आशा वर्मा है";
    const word = "आशा वर्मा";
    const start = Array.from(text).indexOf("आ");
    const hindi = { entity_group: "PER", word, start, end: start + Array.from(word).length, source: "regex" };
    expect(isQualifyingSpan(hindi, "person_names", Array.from(text))).toBe(true);
  });
});

describe("matching stored values", () => {
  const raw = [
    span("Asha Verma"),
    span("Ravi Kumar"),
    span("Lakeview Market", { entity_group: "LOC" }),
    span("12/03/2026", { entity_group: "DATE" }),
  ];

  it("is exact: no trimming, case folding or near matches", () => {
    expect(
      classifyValues(["Asha Verma", "asha verma", " Ravi Kumar", "Ravi", "Ravi Kumar"], raw, "person_names", TEXT),
    ).toEqual([true, false, false, false, true]);
  });

  it("keeps categories apart", () => {
    expect(classifyValues(["Lakeview Market"], raw, "person_names", TEXT)).toEqual([false]);
    expect(classifyValues(["Lakeview Market"], raw, "locations", TEXT)).toEqual([true]);
    expect(classifyValues(["12/03/2026"], raw, "dates", TEXT)).toEqual([true]);
  });

  it("lets a backed value back only one stored entry", () => {
    expect(classifyValues(["Asha Verma", "Asha Verma"], raw, "person_names", TEXT)).toEqual([true, false]);
  });

  it("does not let two spans of one value back two entries (the extraction lists it once)", () => {
    const text = "Mr. Asha Verma met Mr. Asha Verma.";
    const twice = [span("Asha Verma", {}, text, 0), span("Asha Verma", {}, text, 1)];
    expect(backedValues(twice, "person_names", text)).toEqual(new Set(["Asha Verma"]));
    expect(classifyValues(["Asha Verma", "Asha Verma"], twice, "person_names", text)).toEqual([true, false]);
  });

  it("handles malformed raw output and values safely", () => {
    expect(classifyValues(["Asha Verma"], null, "person_names", TEXT)).toEqual([false]);
    expect(classifyValues(["Asha Verma"], "x", "person_names", TEXT)).toEqual([false]);
    expect(classifyValues(["Asha Verma"], [null, 3, "s", {}], "person_names", TEXT)).toEqual([false]);
    expect(classifyValues([42, null], raw, "person_names", TEXT)).toEqual([false, false]);
    expect(classifyValues(null, raw, "person_names", TEXT)).toEqual([]);
    expect(classifyValues(["Asha Verma"], raw, "person_names", null)).toEqual([false]);
  });
});

describe("record-level conditions", () => {
  const transcript = { id: "t2", text: TEXT };
  const entities = (overrides = {}) => ({
    person_names: ["Asha Verma", "Meera Iyer"],
    locations: ["Lakeview Market"],
    dates: [],
    incident: TEXT,
    raw_entities: [span("Asha Verma"), span("Lakeview Market", { entity_group: "LOC" })],
    source_transcript_id: "t2",
    is_stale: false,
    ...overrides,
  });

  it("classifies every category of a current extraction against its own transcript", () => {
    expect(valueProvenance(entities(), transcript)).toEqual({
      person_names: [true, false],
      locations: [true],
      dates: [],
    });
  });

  it.each([
    ["stale", { is_stale: true }, transcript],
    ["staleness unknown", { is_stale: undefined }, transcript],
    ["source unknown", { source_transcript_id: null }, transcript],
    ["another version shown", {}, { id: "t1", text: TEXT }],
    ["no transcript", {}, null],
    ["no transcript text", {}, { id: "t2", text: null }],
  ])("gives no per-value indicators when %s", (_name, overrides, shown) => {
    expect(valueProvenance(entities(overrides), shown)).toBeNull();
    expect(sourceTextOf(entities(overrides), shown)).toBeNull();
    expect(incidentComparison(entities(overrides), shown)).toBeNull();
  });

  it("compares the incident with the source text as the extraction stores it (trimmed)", () => {
    expect(incidentComparison(entities(), { id: "t2", text: `  ${TEXT}\n` })).toBe("same");
    expect(incidentComparison(entities({ incident: "Edited statement" }), transcript)).toBe("different");
    expect(incidentComparison(entities({ incident: null }), transcript)).toBe("different");
  });

  // The masked form is what the backend stores (services/extraction/rules.py,
  // mask_aadhaar_in_text): every digit of the number but the last four is "X".
  describe("Aadhaar masking", () => {
    const compare = (source, incident) =>
      incidentComparison(entities({ incident }), { id: "t2", text: source });

    it("is the same when the statement is the transcript exactly", () => {
      const source = "Mera aadhaar 2345 6789 0123 hai.";
      expect(compare(`  ${source}\n`, source)).toBe("same");
    });

    it.each([
      ["4-4-4 with spaces", "Mera aadhaar 2345 6789 0123 hai.", "Mera aadhaar XXXX XXXX 0123 hai."],
      ["12 digits together", "UID 234567890123.", "UID XXXXXXXX0123."],
      ["hyphens", "number 2345-6789-0123", "number XXXX-XXXX-0123"],
      ["Devanagari digits", "मेरा आधार २३४५ ६७८९ ०१२३ है", "मेरा आधार XXXX XXXX ०१२३ है"],
      ["a whole mixed run", "011-2345 6789 0000-0000-0000", "XXX-XXXX XXXX XXXX-XXXX-0000"],
      ["an 11-digit number after the keyword", "aadhar 2345 6789 012", "aadhar XXXX XXX9 012"],
    ])("is masked when only an Aadhaar-like number is masked (%s)", (_name, source, incident) => {
      expect(compare(source, incident)).toBe("masked");
    });

    it("is masked when several numbers are masked", () => {
      const source = "आधार 2345 6789 0123 और UID 987654321098, phone 9876543210.";
      const incident = "आधार XXXX XXXX 0123 और UID XXXXXXXX1098, phone 9876543210.";
      expect(compare(source, incident)).toBe("masked");
    });

    it.each([
      ["ordinary wording changed", "My phone was stolen.", "My bag was stolen."],
      ["a digit changed", "Paid 5000 rupees.", "Paid 6000 rupees."],
      ["a short number shown as X", "Room 1234 was open.", "Room XX34 was open."],
      ["the last four digits masked as well", "aadhaar 2345 6789 0123", "aadhaar XXXX XXXX XXXX"],
      ["only part of a run masked", "aadhaar 2345 6789 0123", "aadhaar XXXX 6789 0123"],
      ["a letter replaced by X", "aadhaar 2345 6789 0123 Ravi", "aadhaar XXXX XXXX 0123 XAvi"],
      ["text added", "aadhaar 2345 6789 0123", "aadhaar XXXX XXXX 0123 extra"],
    ])("is different for any other change (%s)", (_name, source, incident) => {
      expect(compare(source, incident)).toBe("different");
    });

    it("is different when masking comes with an unrelated wording change", () => {
      const source = "Mera aadhaar 2345 6789 0123 hai. Phone chori hua.";
      const incident = "Mera aadhaar XXXX XXXX 0123 hai. Bag chori hua.";
      expect(compare(source, incident)).toBe("different");
    });

    it("is different when one of several numbers is masked and another is altered", () => {
      const source = "aadhaar 2345 6789 0123, UID 987654321098";
      const incident = "aadhaar XXXX XXXX 0123, UID 987654321099";
      expect(compare(source, incident)).toBe("different");
    });
  });
});

describe("extraction details", () => {
  it("keeps only text, category, source, score and promotion", () => {
    expect(
      describeSpans([
        { entity_group: "PER", word: "Asha Verma", start: 0, end: 10, score: 0.98, source: "model", promoted: true, extra: "x" },
        { entity: "LOC", word: "Delhi", start: 3, end: 8, score: null, source: "regex" },
        null,
        "junk",
      ]),
    ).toEqual([
      { text: "Asha Verma", category: "PER", source: "model", score: 0.98, promoted: true },
      { text: "Delhi", category: "LOC", source: "regex", score: null, promoted: null },
    ]);
    expect(describeSpans(null)).toEqual([]);
  });
});
