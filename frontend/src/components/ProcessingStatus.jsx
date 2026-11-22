/**
 * Where the background processing of a case's recording stands
 * (hooks/useProcessingStatus.js): the current stage while it runs, the
 * fixed message and a Retry button when it failed. Nothing is shown for a
 * case that was never processed or whose processing has finished.
 */

import { isActiveProcessing } from "../utils/processing";

// The stages in order, with honest labels: what the server is doing now
export const PROCESSING_STAGES = [
  { status: "queued", label: "Waiting to start" },
  { status: "transcribing", label: "Transcribing the recording" },
  { status: "extracting", label: "Extracting the information" },
  { status: "ready", label: "Done" },
];

export const PROCESSING_STAGE_TEXT = {
  queued: "The recording is waiting to be processed. Another case may be processed first.",
  transcribing: "The recording is being transcribed. This can take a few minutes.",
  extracting: "The transcript is stored. Persons, places and dates are being extracted from it.",
};

const FALLBACK_FAILURE_MESSAGE = "Processing failed.";

function StageList({ status }) {
  const current = PROCESSING_STAGES.findIndex((stage) => stage.status === status);
  return (
    <ol className="mt-3 flex flex-wrap gap-2 text-xs" aria-label="Processing stages">
      {PROCESSING_STAGES.map((stage, index) => {
        const state = index < current ? "done" : index === current ? "current" : "pending";
        const classes = {
          done: "bg-green-50 text-green-700 border-green-200",
          current: "bg-blue-100 text-blue-800 border-blue-300 font-semibold",
          pending: "bg-gray-50 text-gray-500 border-gray-200",
        }[state];
        return (
          <li
            key={stage.status}
            className={`px-2 py-1 rounded border ${classes}`}
            aria-current={state === "current" ? "step" : undefined}
          >
            {index + 1}. {stage.label}
          </li>
        );
      })}
    </ol>
  );
}

function ProcessingStatus({ processing, paused, onResume, onRetry, retrying, retryError }) {
  const status = processing?.processing_status ?? null;

  if (isActiveProcessing(status)) {
    return (
      <div className="card border-blue-200 bg-blue-50" data-testid="processing-status">
        <div role="status" aria-live="polite">
          <div className="flex items-center gap-3">
            <div className="loading-spinner w-5 h-5" aria-hidden="true" />
            <h3 className="text-base font-semibold text-gray-900">
              Processing the recording: {PROCESSING_STAGES.find((s) => s.status === status).label}
            </h3>
          </div>
          <p className="mt-2 text-sm text-gray-700">{PROCESSING_STAGE_TEXT[status]}</p>
          <p className="mt-1 text-xs text-gray-500">
            This page updates by itself. The results are suggestions for you to check.
          </p>
        </div>
        <StageList status={status} />
        {paused && (
          <div className="mt-3 text-sm text-yellow-800" role="alert">
            The processing status could not be checked.{" "}
            <button type="button" className="underline font-medium" onClick={onResume}>
              Check again
            </button>
          </div>
        )}
      </div>
    );
  }

  if (status === "failed") {
    const lostRecording = processing?.processing_error_code === "audio_missing";
    return (
      <div className="card border-red-200 bg-red-50" data-testid="processing-status">
        <div role="alert">
          <h3 className="text-base font-semibold text-red-800">Processing failed</h3>
          <p className="mt-1 text-sm text-red-800">
            {processing?.processing_error_message || FALLBACK_FAILURE_MESSAGE}
          </p>
          {processing?.processing_attempts > 0 && (
            <p className="mt-1 text-xs text-red-700">
              Attempts so far: {processing.processing_attempts}
            </p>
          )}
        </div>
        {lostRecording ? (
          <p className="mt-3 text-sm text-gray-700">
            Attach the recording again to process it.
          </p>
        ) : (
          <div className="mt-3 flex items-center gap-3">
            <button
              type="button"
              className="btn btn-primary disabled:opacity-50"
              onClick={onRetry}
              disabled={retrying}
            >
              {retrying ? "Retrying…" : "Retry processing"}
            </button>
            <span className="text-xs text-gray-600">
              Processing resumes where it stopped: an existing transcript is not transcribed again.
            </span>
          </div>
        )}
        {retryError && (
          <p className="mt-2 text-sm text-red-700" role="alert">
            {retryError}
          </p>
        )}
      </div>
    );
  }

  return null;
}

export default ProcessingStatus;
