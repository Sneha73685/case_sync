/**
 * CaseSync API Client
 * Handles all API communication with the FastAPI backend
 *
 * Timestamps: every instant the API returns (created_at, updated_at,
 * registered_at, extracted_at, confirmed_at, ...) is ISO 8601 UTC text with a
 * "Z" suffix, e.g. "2026-11-20T04:30:00Z". Display them only through
 * utils/timestamps.js, which shows them in the viewer's timezone. Officer-
 * entered incident_date ("YYYY-MM-DD") and incident_time ("HH:MM:SS") are
 * wall-clock values without a zone and are never converted.
 */

import axios from "axios";

// Create axios instance with base configuration
const api = axios.create({
  baseURL: "/api", // Proxied to backend in development
  timeout: 60000, // 60 second timeout for audio processing
  headers: {
    "Content-Type": "application/json",
  },
});

// A manual entity extraction runs within its request and can take minutes
// (the first extraction after a restart loads the language model): it gets a
// longer limit so that a slow but successful extraction is not reported as
// failed.
const LONG_OPERATION_TIMEOUT = 300000; // 5 minutes

// An upload is answered (202) as soon as the recording is stored: it no
// longer waits for transcription, which runs in the background. Its limit
// covers only sending the file (up to 50 MB) over a slow connection.
const UPLOAD_TRANSFER_TIMEOUT = 300000; // 5 minutes

// Request interceptor for debugging
api.interceptors.request.use(
  (config) => {
    console.log(`[API] ${config.method?.toUpperCase()} ${config.url}`);
    return config;
  },
  (error) => {
    // Not the error object itself: it can carry the request body
    console.error("[API] Request could not be sent");
    return Promise.reject(error);
  },
);

// One URL path segment. Identifiers are UUIDs, but are encoded regardless so
// that no value can change the path. Personal data never goes in a URL.
const segment = (value) => encodeURIComponent(String(value));

// Location parts of a FastAPI validation error that are not field names
const VALIDATION_LOCATIONS = new Set(["body", "query", "path", "form", "header"]);

/**
 * Turn the list-shaped "detail" of a FastAPI validation error (HTTP 422)
 * into readable text and per-field messages. Only "loc" and "msg" are read:
 * each item also carries "input", the submitted value, which may be
 * personal data and is never used.
 */
export function formatValidationErrors(detail) {
  const fieldErrors = {};
  const parts = [];

  for (const item of detail) {
    if (!item || typeof item.msg !== "string") continue;
    // Pydantic prefixes messages from custom validators with "Value error, "
    const msg = item.msg.replace(/^Value error, /, "");
    const loc = Array.isArray(item.loc) ? item.loc : [];
    const field = [...loc]
      .reverse()
      .find((part) => typeof part === "string" && !VALIDATION_LOCATIONS.has(part));

    if (field) {
      if (!fieldErrors[field]) fieldErrors[field] = msg;
      const name = field.replace(/_/g, " ");
      parts.push(`${name.charAt(0).toUpperCase()}${name.slice(1)}: ${msg}`);
    } else {
      parts.push(msg);
    }
  }

  return {
    message: parts.length ? parts.join("; ") : "The request was not valid.",
    fieldErrors,
  };
}

/**
 * The Error a failed request is rejected with. Its message is the backend's
 * own text where there is one; `status` is the HTTP status (null when no
 * response arrived) and `fieldErrors` maps field names to messages.
 */
export async function toApiError(error) {
  let data = error.response?.data;

  // A file download (responseType "blob") delivers an error response as a
  // Blob too. The backend's errors are JSON, so read it back as such;
  // anything that is not JSON is ignored.
  if (typeof Blob !== "undefined" && data instanceof Blob) {
    try {
      data = JSON.parse(await data.text());
    } catch {
      data = null;
    }
  }

  let fieldErrors = {};
  let message;

  if (Array.isArray(data?.detail)) {
    ({ message, fieldErrors } = formatValidationErrors(data.detail));
  } else {
    // Only the backend's own message text is shown ("detail", or "message"
    // of the generic error, or the "message" of a structured detail such as
    // a field approval that is not ready). Anything else falls back to a
    // plain message.
    message = [data?.detail, data?.detail?.message, data?.message].find(
      (value) => typeof value === "string" && value.trim() !== "",
    );
  }

  const result = new Error(
    message || error.message || "An unexpected error occurred",
  );
  result.status = error.response?.status ?? null;
  result.fieldErrors = fieldErrors;
  // A structured refusal (an object "detail", e.g. the blocking fields of a
  // field approval that is not ready), kept for the page to show
  result.detail =
    data?.detail && typeof data.detail === "object" && !Array.isArray(data.detail)
      ? data.detail
      : null;
  return result;
}

// Called when the server answers 401 to any request except sign-in: the
// officer's session has ended (logout elsewhere, idle or absolute expiry,
// deactivation). Registered by the authentication store (store/useAuth.js),
// which this module does not import, to keep the two independent.
let unauthorizedHandler = null;

/**
 * Register the function called when a request is refused with 401.
 * @param {Function|null} handler
 */
export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

// A failed sign-in is answered with 401 too; it is not an ended session.
const isSignInRequest = (config) => config?.url === "/auth/login";

// Response interceptor for error handling
api.interceptors.response.use(
  (response) => {
    return response;
  },
  async (error) => {
    // Diagnostics name the request only. Request and response bodies are
    // never logged: they can hold complainant details and statements.
    console.error(
      `[API] ${error.config?.method?.toUpperCase() ?? "REQUEST"} ${error.config?.url ?? ""} failed:`,
      error.response?.status ?? "no response",
    );

    if (error.response?.status === 401 && !isSignInRequest(error.config) && unauthorizedHandler) {
      unauthorizedHandler();
    }

    return Promise.reject(await toApiError(error));
  },
);

// ============== Authentication APIs ==============
//
// The session is an HttpOnly cookie set by the server (path /api): this
// code never sees or stores the token. Requests are same-origin (Vite proxy
// in development, nginx in Docker), so the browser sends it automatically.

/**
 * Sign in with a badge ID and password.
 * @returns {Promise} The signed-in officer { id, badge_id, name, police_station }
 */
export const login = async (badgeId, password) => {
  const response = await api.post("/auth/login", { badge_id: badgeId, password });
  return response.data;
};

/**
 * End the current session.
 * @returns {Promise} { success: true }
 */
export const logout = async () => {
  const response = await api.post("/auth/logout", {});
  return response.data;
};

/**
 * The signed-in officer; rejected with status 401 when there is no session.
 * @returns {Promise} { id, badge_id, name, police_station }
 */
export const getCurrentOfficer = async () => {
  const response = await api.get("/auth/me");
  return response.data;
};

// ============== Audio Upload APIs ==============

// The values the server accepts for declared_language
export const DECLARED_LANGUAGES = Object.freeze(["hi", "en", "mixed"]);

/**
 * The multipart body of a recording upload: the file and the officer's
 * declarations, which the server requires (422 otherwise). Nothing is sent
 * unless consent was explicitly confirmed and a valid language chosen.
 *
 * The "multipart/form-data" header given with these requests only stops
 * axios from turning the FormData into JSON (the instance default); in the
 * browser axios removes it, and the browser sets the header with its
 * boundary.
 */
function recordingForm(file, { consent, declaredLanguage } = {}) {
  if (consent !== true) {
    throw new Error("Confirm the recording consent before uploading. Nothing was sent.");
  }
  if (!DECLARED_LANGUAGES.includes(declaredLanguage)) {
    throw new Error("Choose the language of the recording before uploading. Nothing was sent.");
  }
  const formData = new FormData();
  formData.append("file", file);
  formData.append("consent", "true");
  formData.append("declared_language", declaredLanguage);
  return formData;
}

/**
 * Upload a recording as a new case (audio-first). Answered with HTTP 202 as
 * soon as the recording is stored and queued: transcription and extraction
 * run in the background (follow them with getProcessingStatus).
 * @param {File} file - Audio file to upload
 * @param {{consent: boolean, declaredLanguage: string}} declarations - consent
 *   must be true; declaredLanguage one of DECLARED_LANGUAGES
 * @returns {Promise<{success: boolean, message: string, case_id: string, processing_status: string}>}
 */
export const uploadAudio = async (file, declarations) => {
  const formData = recordingForm(file, declarations);

  const response = await api.post("/upload/audio", formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
    timeout: UPLOAD_TRANSFER_TIMEOUT,
  });

  return response.data;
};

/**
 * Attach the recording of a registered case. Answered with HTTP 202 once it
 * is stored and queued; it is then transcribed (version 1 of the transcript)
 * and the information extracted in the background. Refused (409) when the
 * case already has a recording or is being processed.
 * @param {string} caseId - Case UUID
 * @param {File} file - Audio file to upload
 * @param {{consent: boolean, declaredLanguage: string}} declarations - As for uploadAudio
 * @returns {Promise} Same shape as uploadAudio
 */
export const uploadAudioToCase = async (caseId, file, declarations) => {
  const formData = recordingForm(file, declarations);

  const response = await api.post(`/upload/audio/${segment(caseId)}`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
    timeout: UPLOAD_TRANSFER_TIMEOUT,
  });

  return response.data;
};

// ============== Background processing APIs ==============

/**
 * Where the processing of a case's recording stands.
 * @param {string} caseId - Case UUID
 * @returns {Promise<{case_id: string, processing_status: string|null,
 *   processing_error_code: string|null, processing_error_message: string|null,
 *   processing_attempts: number|null, processing_updated_at: string|null}>}
 *   The error code and its fixed message are given only while failed.
 */
export const getProcessingStatus = async (caseId) => {
  const response = await api.get(`/cases/${segment(caseId)}/processing`);
  return response.data;
};

/**
 * Queue a case whose processing failed again (HTTP 202). It resumes with
 * extraction when the case has a transcript, otherwise with transcription.
 * Refused (409) unless the processing failed, or when the recording is
 * missing; (400) for an approved case.
 * @param {string} caseId - Case UUID
 * @returns {Promise<{success: boolean, message: string, case_id: string, processing_status: string}>}
 */
export const retryProcessing = async (caseId) => {
  const response = await api.post(`/cases/${segment(caseId)}/retry`, {});
  return response.data;
};

/**
 * Get transcript for a case
 * @param {string} caseId - Case UUID
 * @returns {Promise} Transcript data
 */
export const getTranscript = async (caseId) => {
  const response = await api.get(`/upload/transcript/${caseId}`);
  return response.data;
};

/**
 * Correct a transcript by storing a NEW version (PUT /upload/transcript/{case_id}).
 * No stored version is ever changed.
 *
 * Sent as form fields (the backend reads Form parameters): `text` and
 * `base_version` always; `author_label` and `reason` only when given.
 * The multipart Content-Type is set explicitly: with the instance's JSON
 * default, axios would turn the FormData into a JSON body.
 *
 * Refused, storing nothing: 409 when `baseVersion` is no longer the current
 * version (the response header X-Current-Transcript-Version names it), 400
 * once the case is approved, 404 without a transcript, 422 for blank text or
 * invalid fields. Identical text stores nothing and answers with the current
 * version and `version_created` = false.
 *
 * @param {string} caseId - Case UUID
 * @param {string} text - Corrected transcript text
 * @param {number} baseVersion - Version number the correction was based on
 * @param {{authorLabel?: (string|null), reason?: (string|null)}} [options]
 *   authorLabel: free-text label, recorded as UNAUTHENTICATED (not an identity);
 *   reason: optional reason for the correction
 * @returns {Promise<Object>} The stored (or, if identical, current) version
 */
export const updateTranscript = async (
  caseId,
  text,
  baseVersion,
  { authorLabel = null, reason = null } = {},
) => {
  const formData = new FormData();
  formData.append("text", text);
  // Left out when not given, so the backend reports it as missing (422)
  if (baseVersion !== undefined && baseVersion !== null) {
    formData.append("base_version", String(baseVersion));
  }
  if (authorLabel !== null && authorLabel !== undefined) {
    formData.append("author_label", authorLabel);
  }
  if (reason !== null && reason !== undefined) {
    formData.append("reason", reason);
  }

  const response = await api.put(`/upload/transcript/${segment(caseId)}`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  });
  return response.data;
};

/**
 * Complete version history of a case's transcript, oldest first
 * (GET /upload/transcript/{case_id}/versions). 404 without a transcript.
 * @param {string} caseId - Case UUID
 * @returns {Promise<{case_id: string, current_version: number, total: number, versions: Object[]}>}
 *   Each version has the same shape as getTranscript's response
 */
export const getTranscriptVersions = async (caseId) => {
  const response = await api.get(`/upload/transcript/${segment(caseId)}/versions`);
  return response.data;
};

// ============== NER (Entity Extraction) APIs ==============

// ============== Transcript workspace (C9) ==============

/**
 * Timed segments of one transcript version, in time order
 * (GET /upload/transcript/{case_id}/segments?version=N; current version
 * when `version` is omitted). Each segment: index, start_seconds,
 * end_seconds, char_start, char_end, text, flags. `derived` is true for a
 * correction: its segments carry the recording's times into its own text.
 * An empty list means the version has no timed segments (plain text only).
 *
 * @param {string} caseId
 * @param {number} [version]
 */
export const getTranscriptSegments = async (caseId, version) => {
  const response = await api.get(`/upload/transcript/${segment(caseId)}/segments`, {
    params: version === undefined || version === null ? {} : { version },
  });
  return response.data;
};

/**
 * Store a correction as a NEW transcript version from the workspace
 * (POST /upload/transcript/{case_id}/revisions). A reason is required.
 * Give `segmentEdits` ([{index, text}] of the changed segments of
 * `baseVersion`) or, for a version without segments, `text`.
 *
 * Answers with the stored version (`version_created` true), or with the
 * current version and `version_created` false when nothing changed.
 * Refused, storing nothing: 409 when `baseVersion` is no longer current,
 * 400 once the case is approved, 422 for a missing reason or invalid edit.
 *
 * @param {string} caseId
 * @param {{baseVersion: number, reason: string, authorLabel?: (string|null),
 *          segmentEdits?: Array<{index: number, text: string}>, text?: string}} revision
 */
export const createTranscriptRevision = async (
  caseId,
  { baseVersion, reason, authorLabel = null, segmentEdits, text },
) => {
  const body = { base_version: baseVersion, reason };
  if (authorLabel) body.author_label = authorLabel;
  if (segmentEdits !== undefined) body.segment_edits = segmentEdits;
  if (text !== undefined) body.text = text;
  const response = await api.post(`/upload/transcript/${segment(caseId)}/revisions`, body);
  return response.data;
};

/**
 * Whether the extraction results or the FIR draft were made from an older
 * transcript version (GET /cases/{case_id}/extraction-staleness). Decided
 * by the server from stored version identifiers.
 *
 * @param {string} caseId
 */
export const getExtractionStaleness = async (caseId) => {
  const response = await api.get(`/cases/${segment(caseId)}/extraction-staleness`);
  return response.data;
};

/**
 * URL of the case's recording for an <audio> element. Same-origin: the
 * browser sends the session cookie, and the server answers Range requests.
 *
 * @param {string} caseId
 */
export const caseAudioUrl = (caseId) => `/api/cases/${segment(caseId)}/audio`;

/**
 * Extract entities from transcript
 * @param {string} caseId - Case UUID
 * @returns {Promise} Extracted entities
 */
export const extractEntities = async (caseId) => {
  const response = await api.post(`/ner/extract/${caseId}`, {}, {
    timeout: LONG_OPERATION_TIMEOUT,
  });
  return response.data;
};

/**
 * Get extracted entities for a case
 * @param {string} caseId - Case UUID
 * @returns {Promise} Entity data
 */
export const getEntities = async (caseId) => {
  const response = await api.get(`/ner/entities/${caseId}`);
  return response.data;
};

/**
 * Update extracted entities
 * @param {string} caseId - Case UUID
 * @param {Object} entities - Updated entity values
 * @returns {Promise} Updated entities
 */
export const updateEntities = async (caseId, entities) => {
  const response = await api.put(`/ner/entities/${caseId}`, entities);
  return response.data;
};

// ============== FIR Generation APIs ==============

/**
 * Generate the first FIR draft of a case from its entities.
 * Refused (409) when the case already has a draft: an existing draft, which
 * may have been edited, is never replaced by this call.
 * @param {string} caseId - Case UUID
 * @param {Object} options - Optional generation parameters
 * @returns {Promise} Generated FIR draft
 */
export const generateFIR = async (caseId, options = {}) => {
  const response = await api.post(`/fir/generate/${caseId}`, options);
  return response.data;
};

/**
 * Regenerate the FIR draft of a case from its current entities
 * (POST /fir/regenerate/{case_id}). Replaces the existing draft text,
 * including any edits made to it; the new draft is in DRAFT status and must
 * be reviewed again. Takes the same optional overrides as generateFIR
 * (complainant_name, complainant_address, police_station), sent in the body.
 * Refused, changing nothing: 409 when the entities were not extracted from
 * the current transcript version (extract again first), 400 once the case is
 * approved, 404 without entities.
 * @param {string} caseId - Case UUID
 * @param {Object} options - Optional overrides
 * @returns {Promise} { success, case_id, fir_content, language, status }
 */
export const regenerateFIR = async (caseId, options = {}) => {
  const response = await api.post(`/fir/regenerate/${segment(caseId)}`, options);
  return response.data;
};

/**
 * Get FIR draft for a case
 * @param {string} caseId - Case UUID
 * @returns {Promise} FIR draft data
 */
export const getFIRDraft = async (caseId) => {
  const response = await api.get(`/fir/draft/${caseId}`);
  return response.data;
};

/**
 * Update FIR draft content
 * @param {string} caseId - Case UUID
 * @param {Object} data - { content, officer_notes }
 * @returns {Promise} Updated FIR draft
 */
export const updateFIRDraft = async (caseId, data) => {
  const response = await api.put(`/fir/draft/${caseId}`, data);
  return response.data;
};

// ============== Review APIs ==============

/**
 * Update the status of the FIR draft (template draft workflow). The officer
 * recorded for a review or rejection is the signed-in officer, taken by the
 * server from the session; no officer name is sent.
 *
 * APPROVED is refused by the server: a case is approved only through field
 * review (approveFields below), which stores the immutable snapshot.
 * @param {string} caseId - Case UUID
 * @param {string} status - New status (DRAFT, REVIEWED, REJECTED)
 * @param {string} notes - Optional notes
 * @returns {Promise} Status update response
 */
export const updateCaseStatus = async (caseId, status, notes = null) => {
  const response = await api.put(`/review/status/${caseId}`, {
    status,
    notes,
  });
  return response.data;
};

/**
 * Get list of all cases
 * @param {Object} params - Filter parameters { status, language, skip, limit }
 * @returns {Promise} Case list with total count
 */
export const getCases = async (params = {}) => {
  const response = await api.get("/review/cases", { params });
  return response.data;
};

/**
 * Register a case without audio (POST /api/review/cases)
 * @param {Object} registration - Registration fields (see utils/registration.js)
 * @returns {Promise} The created case (201)
 */
export const registerCase = async (registration) => {
  const response = await api.post("/review/cases", registration);
  return response.data;
};

/**
 * Change registration fields of a case. Only the fields sent are changed;
 * an optional field sent as null is cleared. Refused (409) once an FIR draft
 * exists and (400) once the case is approved.
 * @param {string} caseId - Case UUID
 * @param {Object} changes - Changed registration fields
 * @returns {Promise} The updated case
 */
export const updateRegistration = async (caseId, changes) => {
  const response = await api.patch(`/review/case/${caseId}`, changes);
  return response.data;
};

/**
 * Get complete case details
 * @param {string} caseId - Case UUID
 * @returns {Promise} Full case details including transcript, entities, FIR
 */
export const getCaseDetail = async (caseId) => {
  const response = await api.get(`/review/case/${caseId}`);
  return response.data;
};

/**
 * Get dashboard statistics
 * @returns {Promise} Stats object
 */
export const getDashboardStats = async () => {
  const response = await api.get("/review/stats");
  return response.data;
};

/**
 * Delete a case (only DRAFT status)
 * @param {string} caseId - Case UUID
 * @returns {Promise} Delete confirmation
 */
export const deleteCase = async (caseId) => {
  const response = await api.delete(`/review/case/${caseId}`);
  return response.data;
};

// ============== PDF APIs ==============

/**
 * Generate and download the FIR PDF. The server decides which document it
 * is: the approved FIR rendered from the case's immutable snapshot, or, for a
 * case not approved, the draft marked as such (header X-CaseSync-Document).
 * An approved case without a valid snapshot is refused (409), never printed
 * from its draft.
 * @param {string} caseId - Case UUID
 * @returns {Promise} { success, filename, document: "approved-snapshot" | "draft" | null }
 */
export const downloadPDF = async (caseId) => {
  const response = await api.get(`/pdf/generate/${caseId}`, {
    responseType: "blob",
  });

  // Create download link
  const url = window.URL.createObjectURL(new Blob([response.data]));
  const link = document.createElement("a");
  link.href = url;

  // Extract filename from Content-Disposition header or use default
  const contentDisposition = response.headers["content-disposition"];
  let filename = `FIR_${caseId.substring(0, 8)}.pdf`;

  if (contentDisposition) {
    const filenameMatch = contentDisposition.match(/filename=(.+)/);
    if (filenameMatch) {
      filename = filenameMatch[1].replace(/"/g, "");
    }
  }

  link.setAttribute("download", filename);
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);

  return {
    success: true,
    filename,
    document: response.headers["x-casesync-document"] ?? null,
  };
};

/**
 * Check PDF preview info
 * @param {string} caseId - Case UUID
 * @returns {Promise} PDF info
 */
export const getPDFPreview = async (caseId) => {
  const response = await api.get(`/pdf/preview/${caseId}`);
  return response.data;
};

// ============== Field review (C12) APIs ==============
//
// The IIF-I fields of a case with their AI candidates, evidence and the
// officer's decisions, and the field approval that stores the immutable FIR
// snapshot. The server is authoritative for everything here: readiness, the
// approval hash and every refusal. The client never computes the hash.

const fieldsPath = (caseId) => `/fields/${segment(caseId)}`;

/**
 * The field review state (GET /api/fields/{case_id}): fields by FIR section,
 * candidates with evidence, current decisions, unassigned mentions and the
 * approval readiness (with the server's preview hash).
 */
export const getFieldReview = async (caseId) => {
  const response = await api.get(fieldsPath(caseId));
  return response.data;
};

/**
 * Record one decision on one field. `decision` holds field_id, action,
 * source_transcript_id and expected_revision (the field's revision as shown,
 * null when it had none), and the keys the action takes (candidate_id,
 * source, value, evidence, reason, phone_owner_confirmed). A field decided
 * meanwhile by someone else is refused with 409: nothing is overwritten.
 */
export const recordFieldDecision = async (caseId, decision) => {
  const response = await api.post(`${fieldsPath(caseId)}/decisions`, decision);
  return response.data;
};

/**
 * Extract again from the current transcript (audited). Decisions are kept;
 * those resting on an earlier version are reported as needing review.
 */
export const reextractFields = async (caseId) => {
  const response = await api.post(`${fieldsPath(caseId)}/reextract`, {}, {
    timeout: LONG_OPERATION_TIMEOUT,
  });
  return response.data;
};

/**
 * Approval readiness and the content_sha256 the server would store
 * (GET /api/fields/{case_id}/approval). Nothing is written.
 */
export const getApprovalPreview = async (caseId) => {
  const response = await api.get(`${fieldsPath(caseId)}/approval`);
  return response.data;
};

/**
 * Approve the fields as reviewed: `contentSha256` is exactly the hash the
 * server previewed. Returns { snapshot_id, content_sha256, approved_at,
 * approved_by }. Refused with 409 when the fields changed since the
 * preview, 422 when they are not ready.
 */
export const approveFields = async (caseId, contentSha256) => {
  const response = await api.post(`${fieldsPath(caseId)}/approve`, {
    content_sha256: contentSha256,
  });
  return response.data;
};

// ============== People APIs ==============
//
// People of a case, the roles an officer assigns to them, and officer
// confirmation against the current transcript version (backend:
// routes/people.py). Each function builds its own request body from the
// arguments it names: origin, extraction provenance, transcript versions,
// confirmation times and identity are set by the server and cannot be sent.
//
// Errors are the usual rejected Error with `status` and `message` (see
// toApiError). Every route answers 400 for a malformed ID and 404 for an
// unknown case; every change answers 400 once the case is approved. A 400
// therefore does not by itself say which of the two applies. Statuses
// specific to each operation are listed on the function.
//
// The backend recomputes is_stale and is_confirmation_current from the
// current transcript on every read; after any change, getPeople returns the
// state as stored.

/**
 * Where a person came from. Set by the server only.
 * - "EXTRACTED": produced by the AI extraction. The name is a stored
 *   extraction entry backed by a qualifying AI-produced person-name span
 *   (regex output, or promoted model output) of the exact transcript version
 *   recorded in extracted_from_transcript_id. A name an officer typed or
 *   changed in the entity record is never EXTRACTED.
 * - "OFFICER_ADDED": added explicitly by an officer.
 * @typedef {"EXTRACTED"|"OFFICER_ADDED"} PersonOrigin
 */

/**
 * A role an officer assigned. Never assigned automatically, and it says
 * nothing about confirmation.
 * @typedef {"COMPLAINANT"|"VICTIM"|"ACCUSED"|"SUSPECT"|"WITNESS"|"OTHER"} PersonRole
 */

/**
 * A person of a case (PersonResponse).
 * @typedef {Object} Person
 * @property {string} id
 * @property {string} case_id
 * @property {string} name - Display name (trimmed). For EXTRACTED people, the extracted name
 * @property {PersonOrigin} origin
 * @property {(string|null)} extracted_from_transcript_id - Transcript version the AI
 *   extraction read; null for OFFICER_ADDED people
 * @property {PersonRole[]} roles - In the fixed order of PERSON_ROLES. Independent of confirmation
 * @property {(string|null)} confirmed_against_transcript_id - Version an officer confirmed
 *   the person against; null when unconfirmed. Kept (not erased) when the transcript changes
 * @property {(string|null)} confirmed_at - Server time of the confirmation (ISO 8601 UTC with "Z")
 * @property {(string|null)} confirmed_by_label - Free text typed at confirmation; not an identity
 * @property {("UNAUTHENTICATED"|null)} confirmed_by_identity_assurance - "UNAUTHENTICATED"
 *   whenever a confirmation exists (nobody is authenticated); null when unconfirmed
 * @property {boolean} is_confirmation_current - True only when confirmed against the
 *   CURRENT transcript version; false when unconfirmed or confirmed against an older one
 * @property {boolean} is_stale - Extraction provenance only, not confirmation: true for an
 *   EXTRACTED person whose source is not the current transcript version; always false for
 *   OFFICER_ADDED people
 * @property {string} created_at - ISO 8601 UTC with "Z"
 * @property {string} updated_at - ISO 8601 UTC with "Z"
 */

/**
 * All people of a case (PeopleListResponse), ordered by creation time, then id.
 * @typedef {Object} PeopleList
 * @property {string} case_id
 * @property {(string|null)} current_transcript_id - Current transcript version; null without a transcript
 * @property {Person[]} people
 */

/**
 * Result of importing the AI-extracted names (PeopleImportResponse).
 * @typedef {Object} PeopleImportResult
 * @property {boolean} success
 * @property {string} case_id
 * @property {string} source_transcript_id - Version the stored extraction read (the current one)
 * @property {boolean} already_imported - True when EXTRACTED people of this version already
 *   existed: nothing was created by this request
 * @property {number} created_count - EXTRACTED people created by this request
 * @property {number} skipped_count - Stored entries that are not a usable name (blank, not
 *   text, too long, control characters); nothing is created for them
 * @property {number} unverified_count - Usable names not backed by a qualifying AI span of the
 *   source version (for example a name an officer typed or changed in the entity record).
 *   They are NOT created as people; an officer adds them with addPerson
 * @property {Person[]} people - The EXTRACTED people of source_transcript_id, created now or earlier
 *
 * skipped_count and unverified_count describe the stored entries as they are now, also when
 * already_imported is true.
 */

/**
 * Result of deleting a person: the person is not returned.
 * @typedef {Object} DeleteResult
 * @property {boolean} success
 * @property {string} message
 */

/**
 * Body of addPerson and renamePerson: the name only.
 * @typedef {Object} PersonNameRequest
 * @property {string} name - 1-255 characters after trimming, no control characters
 */

/**
 * Body of assignPersonRole.
 * @typedef {Object} PersonRoleRequest
 * @property {PersonRole} role
 */

/**
 * Body of confirmPerson: the label only. The transcript version and the
 * time are chosen by the server.
 * @typedef {Object} PersonConfirmRequest
 * @property {(string|null)} confirmed_by_label - Optional free text, max 255; blank is "not given"
 */

/** The roles, in the backend's order (PersonRole in backend/schemas/schemas.py). */
export const PERSON_ROLES = Object.freeze([
  "COMPLAINANT",
  "VICTIM",
  "ACCUSED",
  "SUSPECT",
  "WITNESS",
  "OTHER",
]);

/** The origins, in the backend's order (PersonOrigin in backend/schemas/schemas.py). */
export const PERSON_ORIGINS = Object.freeze(["EXTRACTED", "OFFICER_ADDED"]);

const peoplePath = (caseId) => `/people/${segment(caseId)}`;
const personPath = (caseId, personId) => `${peoplePath(caseId)}/${segment(personId)}`;

/**
 * All people of a case (GET /people/{case_id}).
 * @param {string} caseId
 * @returns {Promise<PeopleList>}
 */
export const getPeople = async (caseId) => {
  const response = await api.get(peoplePath(caseId));
  return response.data;
};

/**
 * One person (GET /people/{case_id}/{person_id}). 404 when the person does
 * not exist or belongs to another case.
 * @param {string} caseId
 * @param {string} personId
 * @returns {Promise<Person>}
 */
export const getPerson = async (caseId, personId) => {
  const response = await api.get(personPath(caseId, personId));
  return response.data;
};

/**
 * Add a person an officer entered (POST /people/{case_id}; 201). Origin is
 * always OFFICER_ADDED; no role or confirmation is set. 422 for an invalid
 * name (error.fieldErrors.name).
 * @param {string} caseId
 * @param {string} name
 * @returns {Promise<Person>}
 */
export const addPerson = async (caseId, name) => {
  /** @type {PersonNameRequest} */
  const body = { name };
  const response = await api.post(peoplePath(caseId), body);
  return response.data;
};

/**
 * Create EXTRACTED people from the AI-extracted names of the current
 * extraction (POST /people/{case_id}/import). No request body: names are
 * read only from the stored extraction. Idempotent per transcript version
 * (already_imported). 404 without an extraction; 409 when the extraction is
 * not from the current transcript version (or its source is unknown: extract
 * again first) or the transcript changed while importing.
 * @param {string} caseId
 * @returns {Promise<PeopleImportResult>}
 */
export const importExtractedPeople = async (caseId) => {
  const response = await api.post(`${peoplePath(caseId)}/import`);
  return response.data;
};

/**
 * Change the display name of an OFFICER_ADDED person (PUT
 * /people/{case_id}/{person_id}). Clears the person's confirmation (it was
 * of the earlier name); roles are kept. 409 for an EXTRACTED person, whose
 * name cannot be changed; 422 for an invalid name.
 * @param {string} caseId
 * @param {string} personId
 * @param {string} name
 * @returns {Promise<Person>}
 */
export const renamePerson = async (caseId, personId, name) => {
  /** @type {PersonNameRequest} */
  const body = { name };
  const response = await api.put(personPath(caseId, personId), body);
  return response.data;
};

/**
 * Delete a person and its roles (DELETE /people/{case_id}/{person_id}).
 * @param {string} caseId
 * @param {string} personId
 * @returns {Promise<DeleteResult>}
 */
export const deletePerson = async (caseId, personId) => {
  const response = await api.delete(personPath(caseId, personId));
  return response.data;
};

/**
 * Assign a role (POST /people/{case_id}/{person_id}/roles; 201). 409 when the
 * person already has it; 422 for a role not in PERSON_ROLES.
 * @param {string} caseId
 * @param {string} personId
 * @param {PersonRole} role
 * @returns {Promise<Person>}
 */
export const assignPersonRole = async (caseId, personId, role) => {
  /** @type {PersonRoleRequest} */
  const body = { role };
  const response = await api.post(`${personPath(caseId, personId)}/roles`, body);
  return response.data;
};

/**
 * Remove a role (DELETE /people/{case_id}/{person_id}/roles/{role}). 404 when
 * the person does not have it; 422 for a role not in PERSON_ROLES.
 * @param {string} caseId
 * @param {string} personId
 * @param {PersonRole} role
 * @returns {Promise<Person>}
 */
export const removePersonRole = async (caseId, personId, role) => {
  const response = await api.delete(`${personPath(caseId, personId)}/roles/${segment(role)}`);
  return response.data;
};

/**
 * Confirm a person against the CURRENT transcript version
 * (POST /people/{case_id}/{person_id}/confirm). The server chooses the
 * version and the time; only the label is sent. The label is recorded as
 * UNAUTHENTICATED: a confirmation is not identity verification.
 * Re-confirming replaces the earlier confirmation; roles are not changed.
 * 404 without a transcript; 409 when the transcript changed meanwhile.
 * @param {string} caseId
 * @param {string} personId
 * @param {(string|null)} [confirmedByLabel]
 * @returns {Promise<Person>}
 */
export const confirmPerson = async (caseId, personId, confirmedByLabel = null) => {
  /** @type {PersonConfirmRequest} */
  const body = { confirmed_by_label: confirmedByLabel };
  const response = await api.post(`${personPath(caseId, personId)}/confirm`, body);
  return response.data;
};

// Export API instance for custom requests
export default api;
