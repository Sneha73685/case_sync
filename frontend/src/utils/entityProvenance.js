/**
 * Per-value provenance of extracted information (pure functions).
 *
 * A stored value is "In AI output" only when a span the extraction service
 * itself produced backs it. Nothing here can tell whether an officer typed
 * or changed a value: the backend records no such thing. A value that is not
 * backed is only "not in the AI output".
 *
 * MIRRORS THE BACKEND. The qualification rules intentionally mirror
 * backend/services/case_people.py (_is_ai_person_span, ai_backed_names,
 * classify_extracted_names), generalised from person names to every
 * category with the category tables of backend/services/extraction (ner.py, service.py).
 * A change to either implementation must be made in both, with tests on
 * both sides (frontend/src/utils/entityProvenance.test.js and
 * backend/tests/test_case_people.py) and review.
 *
 * Rules:
 * - A span qualifies when it is regex output of the category's regex group,
 *   or model output with `promoted` exactly true and one of the category's
 *   model types (read from `entity_group`, else `entity`, as the service
 *   reads it). Anything else does not qualify.
 * - Its `word` must be a non-empty string and its offsets integers that
 *   locate exactly that word in the source transcript text. Offsets are
 *   counted in Unicode code points, as Python counts them.
 * - Matching is exact string equality: no trimming, case folding, fuzzy
 *   matching or identity resolution.
 * - The extraction lists each value once, so each distinct backed value
 *   backs at most one stored entry, however many spans found it. A span
 *   never backs more than one stored value.
 * - Indicators exist only for a current extraction, checked against the
 *   current transcript version it was made from. For a stale or unknown
 *   source, or without that text, there are none (null), never a guess.
 */

export const IN_AI_OUTPUT = "In AI output";
export const NOT_IN_AI_OUTPUT = "Not in AI output — added or changed after extraction";

// category -> regex group and model types (backend/services/extraction/ner.py)
export const ENTITY_CATEGORIES = Object.freeze({
  person_names: Object.freeze({ regexGroup: "PER", modelTypes: Object.freeze(["PER", "PERSON", "B-PER", "I-PER"]) }),
  locations: Object.freeze({ regexGroup: "LOC", modelTypes: Object.freeze(["LOC", "LOCATION", "GPE", "B-LOC", "I-LOC"]) }),
  dates: Object.freeze({ regexGroup: "DATE", modelTypes: Object.freeze(["DATE", "TIME", "B-DATE", "I-DATE"]) }),
});

const isPlainObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

/**
 * True when `span` is AI output of `category` lying exactly in `codePoints`
 * (the source text as an array of code points).
 */
export function isQualifyingSpan(span, category, codePoints) {
  const rule = ENTITY_CATEGORIES[category];
  if (!rule || !isPlainObject(span) || !Array.isArray(codePoints)) return false;

  const { word, start, end } = span;
  if (typeof word !== "string" || word === "") return false;
  // Integers only; Number.isInteger excludes booleans and numeric strings
  if (!Number.isInteger(start) || !Number.isInteger(end)) return false;
  if (!(start >= 0 && start < end && end <= codePoints.length)) return false;
  if (codePoints.slice(start, end).join("") !== word) return false;

  if (span.source === "regex") return span.entity_group === rule.regexGroup;
  if (span.source === "model") {
    const type = "entity_group" in span ? span.entity_group : span.entity;
    return span.promoted === true && rule.modelTypes.includes(type);
  }
  return false;
}

/** The distinct backed values of a category (each can back one stored entry). */
export function backedValues(rawEntities, category, transcriptText) {
  if (typeof transcriptText !== "string" || !Array.isArray(rawEntities)) return new Set();
  const codePoints = Array.from(transcriptText);
  return new Set(
    rawEntities
      .filter((span) => isQualifyingSpan(span, category, codePoints))
      .map((span) => span.word),
  );
}

/**
 * For each stored value, in order: true when backed (In AI output), false
 * otherwise. A backed value backs only its first equal entry.
 */
export function classifyValues(values, rawEntities, category, transcriptText) {
  const available = backedValues(rawEntities, category, transcriptText);
  return (Array.isArray(values) ? values : []).map((value) => {
    if (typeof value === "string" && available.has(value)) {
      available.delete(value);
      return true;
    }
    return false;
  });
}

/**
 * The transcript text the stored extraction was made from, only when it is
 * certainly available: the extraction is current and `transcript` is the
 * very version it names. Otherwise null.
 */
export function sourceTextOf(entities, transcript) {
  if (!entities || entities.is_stale !== false) return null;
  if (!entities.source_transcript_id || !transcript) return null;
  if (transcript.id !== entities.source_transcript_id) return null;
  return typeof transcript.text === "string" ? transcript.text : null;
}

/**
 * Per-value indicators for every category, or null when they cannot be
 * established (stale or unknown source, or source text unavailable).
 */
export function valueProvenance(entities, transcript) {
  const text = sourceTextOf(entities, transcript);
  if (text === null) return null;
  const result = {};
  for (const category of Object.keys(ENTITY_CATEGORIES)) {
    result[category] = classifyValues(entities[category], entities.raw_entities, category, text);
  }
  return result;
}

// ASCII and Devanagari digits, as the backend masks them
const isDigit = (ch) => /^[0-9०-९]$/.test(ch);
const isGroupSeparator = (ch) => ch === " " || ch === "-";
// The backend masks a run only when it has at least this many digits
const MIN_MASKED_RUN_DIGITS = 8;

/** A run as the backend masks it: every digit but the last four becomes "X". */
function maskRun(run) {
  const total = run.filter(isDigit).length;
  let seen = 0;
  return run.map((ch) => {
    if (!isDigit(ch)) return ch;
    seen += 1;
    return seen <= total - 4 ? "X" : ch;
  });
}

/**
 * True when `shown` is `source` with one or more Aadhaar-like numbers masked
 * and nothing else changed (both arrays of code points). Mirrors
 * mask_aadhaar_in_text in backend/services/extraction/rules.py: a maximal
 * run of digit groups joined by single spaces or hyphens is masked whole,
 * every digit but the last four replaced by "X", and only a run of at least
 * eight digits is ever masked. Any other difference, including a digit
 * changed into "X" outside that pattern, is not masking.
 */
function isAadhaarMaskingOnly(shown, source) {
  if (shown.length !== source.length) return false;
  let masked = false;
  let i = 0;
  while (i < source.length) {
    if (!isDigit(source[i])) {
      if (shown[i] !== source[i]) return false;
      i += 1;
      continue;
    }
    // The maximal run of digit groups starting here
    let end = i;
    while (end < source.length) {
      if (isDigit(source[end])) end += 1;
      else if (isGroupSeparator(source[end]) && isDigit(source[end + 1] ?? "")) end += 1;
      else break;
    }
    const run = source.slice(i, end);
    const shownRun = shown.slice(i, end).join("");
    if (shownRun !== run.join("")) {
      if (run.filter(isDigit).length < MIN_MASKED_RUN_DIGITS) return false;
      if (shownRun !== maskRun(run).join("")) return false;
      masked = true;
    }
    i = end;
  }
  return masked;
}

/**
 * Whether the stored incident statement is the source transcript text. The
 * extraction stores that text trimmed of surrounding whitespace, with
 * Aadhaar-like numbers masked (backend/services/extraction/service.py).
 *
 * - "same": exactly the trimmed transcript text;
 * - "masked": the trimmed transcript text with Aadhaar-like numbers masked,
 *   and no other difference;
 * - "different": any other difference;
 * - null when the source text is not certainly available.
 */
export function incidentComparison(entities, transcript) {
  const text = sourceTextOf(entities, transcript);
  if (text === null) return null;
  const incident = entities.incident ?? "";
  const source = text.trim();
  if (incident === source) return "same";
  if (typeof incident === "string" && isAadhaarMaskingOnly(Array.from(incident), Array.from(source))) {
    return "masked";
  }
  return "different";
}

/**
 * The raw spans as shown in "Extraction details": only text, category,
 * source, and (when present) model score and promotion. Offsets and other
 * internal fields are left out.
 */
export function describeSpans(rawEntities) {
  if (!Array.isArray(rawEntities)) return [];
  return rawEntities.filter(isPlainObject).map((span) => {
    const category = "entity_group" in span ? span.entity_group : span.entity;
    return {
      text: typeof span.word === "string" ? span.word : "",
      category: typeof category === "string" ? category : "",
      source: typeof span.source === "string" ? span.source : "",
      score: typeof span.score === "number" && Number.isFinite(span.score) ? span.score : null,
      promoted: typeof span.promoted === "boolean" ? span.promoted : null,
    };
  });
}
