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
 * category with the category tables of backend/services/ner_service.py.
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

// category -> regex group and model types (backend/services/ner_service.py)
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

/**
 * Whether the stored incident statement is the source transcript text. The
 * extraction stores that text trimmed of surrounding whitespace
 * (ner_service._extract_incident_summary). "same", "different", or null when
 * the source text is not certainly available.
 */
export function incidentComparison(entities, transcript) {
  const text = sourceTextOf(entities, transcript);
  if (text === null) return null;
  return (entities.incident ?? "") === text.trim() ? "same" : "different";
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
