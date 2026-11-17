/**
 * CaseSync API Client
 * Handles all API communication with the FastAPI backend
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

// Transcription and entity extraction can take minutes (long recordings, or
// the first extraction after a restart, which loads the language model).
// These calls get a longer limit so that a slow but successful operation is
// not reported as failed.
const LONG_OPERATION_TIMEOUT = 300000; // 5 minutes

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
    // of the generic error). Anything else falls back to a plain message.
    message = [data?.detail, data?.message].find(
      (value) => typeof value === "string" && value.trim() !== "",
    );
  }

  const result = new Error(
    message || error.message || "An unexpected error occurred",
  );
  result.status = error.response?.status ?? null;
  result.fieldErrors = fieldErrors;
  return result;
}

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

    return Promise.reject(await toApiError(error));
  },
);

// ============== Audio Upload APIs ==============

/**
 * Upload audio file for transcription
 * @param {File} file - Audio file to upload
 * @returns {Promise} Response with case_id, transcript, and detected_language
 */
export const uploadAudio = async (file) => {
  const formData = new FormData();
  formData.append("file", file);

  const response = await api.post("/upload/audio", formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
    timeout: LONG_OPERATION_TIMEOUT,
  });

  return response.data;
};

/**
 * Attach the recording of a registered case and transcribe it (version 1 of
 * its transcript). Refused (409) when the case already has a recording.
 * Only transcribes: extraction and FIR generation are separate actions.
 * @param {string} caseId - Case UUID
 * @param {File} file - Audio file to upload
 * @returns {Promise} Same shape as uploadAudio
 */
export const uploadAudioToCase = async (caseId, file) => {
  const formData = new FormData();
  formData.append("file", file);

  const response = await api.post(`/upload/audio/${caseId}`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
    timeout: LONG_OPERATION_TIMEOUT,
  });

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
 * Update transcript text
 * @param {string} caseId - Case UUID
 * @param {string} text - New transcript text
 * @returns {Promise} Updated transcript
 */
export const updateTranscript = async (caseId, text) => {
  const formData = new FormData();
  formData.append("text", text);

  const response = await api.put(`/upload/transcript/${caseId}`, formData);
  return response.data;
};

// ============== NER (Entity Extraction) APIs ==============

/**
 * Extract entities from transcript
 * @param {string} caseId - Case UUID
 * @returns {Promise} Extracted entities
 */
export const extractEntities = async (caseId) => {
  const response = await api.post(`/ner/extract/${caseId}`, null, {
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
 * Update case status
 * @param {string} caseId - Case UUID
 * @param {string} status - New status (DRAFT, REVIEWED, APPROVED)
 * @param {string} officerName - Optional officer name
 * @param {string} notes - Optional notes
 * @returns {Promise} Status update response
 */
export const updateCaseStatus = async (
  caseId,
  status,
  officerName = null,
  notes = null,
) => {
  const response = await api.put(`/review/status/${caseId}`, {
    status,
    officer_name: officerName,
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
 * Generate and download PDF
 * @param {string} caseId - Case UUID
 * @returns {Promise} PDF blob for download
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

  return { success: true, filename };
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

// Export API instance for custom requests
export default api;
