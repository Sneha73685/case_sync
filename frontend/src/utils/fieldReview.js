/**
 * Field review (C12) helpers for the case page: what to show for a field,
 * which decisions to offer, and how a decision request is built.
 *
 * The server is authoritative (backend/services/field_review.py): it checks
 * every decision, decides readiness and computes the approval hash. What is
 * here only chooses which controls to offer and explains the server's
 * answers; nothing here approves, validates or completes a value, and no AI
 * candidate is ever accepted without the officer's action.
 */

export const FIELD_STATUS_LABELS = Object.freeze({
  extracted: "Extracted",
  inferred: "Inferred",
  conflicting: "Conflicting",
  not_stated: "Not stated",
  not_assessed: "Not assessed",
  officer_entry: "Officer entry",
});

export const FIELD_STATUS_CLASSES = Object.freeze({
  extracted: "bg-blue-100 text-blue-800",
  inferred: "bg-indigo-100 text-indigo-800",
  conflicting: "bg-red-100 text-red-800",
  not_stated: "bg-gray-100 text-gray-700",
  not_assessed: "bg-gray-100 text-gray-500",
  officer_entry: "bg-teal-100 text-teal-800",
});

export const ACTION_LABELS = Object.freeze({
  accept: "Accept",
  choose: "Choose a candidate",
  edit: "Edit the value",
  manual: "Enter a value",
  not_stated: "Not stated by the informant",
  reconfirm: "Reconfirm",
});

// What the server's blocked_by codes mean for the officer
export const BLOCK_REASONS = Object.freeze({
  approved: "The case is already approved.",
  processing: "The recording is still being processed.",
  stale:
    "The extracted information was made from an earlier transcript version. Extract again from the current transcript.",
  reextract_required:
    "The information was extracted by an earlier extractor. Extract again from the current transcript.",
  no_extraction: "No information has been extracted from the transcript yet.",
  case_not_found: "The case was not found.",
  undecided_fields: "Some required fields have no decision yet.",
  accused_details_undecided:
    "A person has an accused or suspect role, so the accused details must be decided.",
  needs_review:
    "Some decisions rest on an earlier transcript version or a changed officer value and must be reviewed again.",
});

export const REVIEW_REASONS = Object.freeze({
  transcript_changed: "The transcript was corrected after this decision.",
  officer_value_removed: "The officer's value this decision accepted was removed.",
  officer_value_changed: "The officer's value this decision accepted has changed.",
});

export const UNASSIGNED_REASONS = Object.freeze({
  masked: "masked (Aadhaar-like number)",
  overlaps_aadhaar: "touches an Aadhaar-like number",
  no_offsets: "no position in the transcript",
  evidence_not_verified: "not found in the transcript",
  reanchored_value_differs: "the transcript says something different there",
});

/** A stored or candidate value as text (null: an em dash). */
export function valueText(value) {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) return value.join("; ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

// Values compared as the server compares them for offering choices: NFC,
// case-folded, spaces collapsed. Only used to decide which controls to offer.
function comparable(value) {
  if (typeof value === "string") {
    return value.normalize("NFC").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  }
  if (Array.isArray(value)) return value.map(comparable).map(String).sort().join("\u0000");
  return JSON.stringify(value);
}

/** Candidates with distinct values (the first candidate of each value). */
export function distinctCandidates(field) {
  const seen = new Set();
  const out = [];
  for (const candidate of field?.candidates ?? []) {
    const key = comparable(candidate.value);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(candidate);
    }
  }
  return out;
}

/** The officer's own values of a field (registration or roles), distinct. */
export function officerOptions(field) {
  const entries = field?.officer_values ?? [];
  if (entries.length === 0) return [];
  const values = [];
  const seen = new Set();
  for (const entry of entries) {
    const key = comparable(entry.value);
    if (!seen.has(key)) {
      seen.add(key);
      values.push(entry.value);
    }
  }
  // Accused details: the names of every person with an accused role, together
  return field.type === "names" ? [values] : values;
}

/** Whether a decision on the field records a telephone number (owner confirmation needed). */
export const isPhoneField = (field) => field?.type === "phone";

/**
 * The decisions to offer for a field, in display order. Mirrors the server's
 * rules only to avoid offering what it would refuse; the server still checks
 * every request.
 */
export function availableActions(field) {
  if (!field) return [];
  const actions = [];
  const ai = distinctCandidates(field);
  const officer = officerOptions(field);
  const decision = field.decision;
  if (ai.length === 1 || officer.length === 1) actions.push("accept");
  if (ai.length >= 2) actions.push("choose");
  if (ai.length > 0 || (field.officer_values ?? []).length > 0 || (decision && decision.value !== null)) {
    actions.push("edit");
  }
  if (ai.length === 0) actions.push("manual");
  if (field.not_stated_allowed) actions.push("not_stated");
  if (decision?.validity === "needs_review" && decision.review_reason === "transcript_changed") {
    actions.push("reconfirm");
  }
  return actions;
}

/** Whether the server will require a reason for this decision. */
export function reasonRequired(field, action, { candidate = null, source = "candidate" } = {}) {
  const hasOthers = (field?.candidates ?? []).length > 0 || (field?.officer_values ?? []).length > 0;
  if (action === "edit" || action === "choose") return true;
  if (action === "not_stated") return hasOthers;
  if (action === "reconfirm") return field?.decision?.value === null && hasOthers;
  if (action === "accept" && source === "candidate" && candidate) {
    return officerOptions(field).some((value) => comparable(value) !== comparable(candidate.value));
  }
  return false;
}

/** Every position of ``quote`` in ``text`` (for reconfirming evidence). */
export function findOccurrences(text, quote) {
  const out = [];
  if (!text || !quote) return out;
  let from = 0;
  for (;;) {
    const start = text.indexOf(quote, from);
    if (start < 0) break;
    out.push({ start, end: start + quote.length, quote });
    from = start + 1;
  }
  return out;
}

/** The value typed by the officer, in the shape the field's type takes. Not validated here. */
export function typedValue(type, raw) {
  if (type === "names") {
    return String(raw)
      .split(/\n|;/)
      .map((name) => name.trim())
      .filter(Boolean);
  }
  if (type === "amount") {
    const text = String(raw).trim().replace(/,/g, "");
    return text === "" ? "" : Number(text);
  }
  return String(raw).trim();
}

/** The text an editor starts from for a value of this type. */
export function editableText(type, value) {
  if (value === null || value === undefined) return "";
  if (type === "names" && Array.isArray(value)) return value.join("\n");
  return String(value);
}

/**
 * The request body of one decision (POST /api/fields/{case_id}/decisions).
 * ``state`` is the review state the officer saw: its transcript and the
 * field's revision are sent so that the server refuses a decision made on
 * outdated information instead of overwriting a newer one.
 */
export function buildDecision(state, field, action, choice = {}) {
  const body = {
    field_id: field.field_id,
    action,
    source_transcript_id: state.transcript_id,
    expected_revision: field.revision ?? null,
  };
  if (choice.candidateId) body.candidate_id = choice.candidateId;
  if (action === "accept" && choice.source === "officer") body.source = "officer";
  if (action === "edit" || action === "manual") body.value = choice.value;
  if (choice.evidence) body.evidence = choice.evidence;
  if (choice.reason && choice.reason.trim()) body.reason = choice.reason.trim();
  if (isPhoneField(field) && action !== "not_stated" && choice.phoneOwnerConfirmed !== undefined) {
    body.phone_owner_confirmed = choice.phoneOwnerConfirmed;
  }
  return body;
}

/** Every field of the state, in catalogue order. */
export const allFields = (state) => (state?.sections ?? []).flatMap((section) => section.fields);

/**
 * Readiness as the officer reads it, from the server's own answer
 * (state.approval): counts, the missing required fields, the unresolved
 * conflicts and the decisions needing review, and why approval is blocked.
 */
export function readinessSummary(state) {
  const fields = allFields(state);
  const required = new Set(state?.required_field_ids ?? []);
  const approval = state?.approval ?? { ready: false, blocked_by: [], undecided: [], needs_review: [] };
  const requiredFields = fields.filter((field) => required.has(field.field_id));
  return {
    ready: approval.ready === true,
    requiredCount: required.size,
    decidedRequiredCount: requiredFields.filter((field) => field.decided).length,
    decidedCount: fields.filter((field) => field.decided).length,
    missing: approval.undecided.filter((entry) => entry.why === "no_decision"),
    conflicts: fields.filter((field) => field.status === "conflicting" && !field.decided),
    needsReview: approval.needs_review.filter((entry) => entry.blocks_approval),
    reasons: approval.blocked_by.map((code) => BLOCK_REASONS[code] ?? code),
    contentSha256: approval.content_sha256 ?? null,
  };
}
