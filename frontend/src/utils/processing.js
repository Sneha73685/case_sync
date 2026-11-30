/**
 * Background processing stages of a case's recording (backend
 * services/pipeline.py), shared by the case page and the dashboard.
 */

// A case in one of these is queued or being processed: its status is polled
export const ACTIVE_PROCESSING_STATUSES = Object.freeze(["queued", "transcribing", "extracting"]);

export const isActiveProcessing = (status) => ACTIVE_PROCESSING_STATUSES.includes(status);

// Short, honest labels for each stored status (null = not recorded: nothing shown)
export const PROCESSING_BADGE_LABELS = Object.freeze({
  queued: "Queued",
  transcribing: "Transcribing",
  extracting: "Extracting",
  ready: "Processed",
  failed: "Processing failed",
});
