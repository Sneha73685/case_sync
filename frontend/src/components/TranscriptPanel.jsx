/**
 * Transcript Panel
 *
 * Shows the current transcript version of a case, its version history, and
 * lets an officer store a correction as a NEW version. No stored version and
 * no recording is ever changed.
 *
 * Rules:
 * - A correction names the version it was based on (base_version): the
 *   version current when editing started. It changes only through an
 *   explicit "Base my correction on version N" action, never by itself.
 * - A refused or uncertain save keeps the officer's text, label and reason.
 *   Nothing is ever resubmitted automatically.
 * - Saving never extracts information or regenerates the FIR draft: both
 *   become out of date and are redone by the officer.
 */

import { useCallback, useEffect, useState } from "react";
import { getTranscriptVersions, updateTranscript } from "../api/api";
import { displayTimestamp } from "../utils/timestamps";

// Backend limits (backend/services/transcript_versions.py)
export const AUTHOR_LABEL_MAX_LENGTH = 255;
export const CORRECTION_REASON_MAX_LENGTH = 2000;

export const ORIGIN_LABELS = {
  ASR_ORIGINAL: "Automatic transcription — not independently verified",
  HUMAN_CORRECTION: "Officer correction",
  LEGACY_UNVERSIONED: "Transcript from before version tracking",
};

const originLabel = (origin) => ORIGIN_LABELS[origin] || "Transcript";

function formatDuration(value) {
  const seconds = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(seconds)) {
    return null;
  }
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  return `${minutes}:${String(whole % 60).padStart(2, "0")}`;
}

// Who corrected a version and why. The label is what was typed: not an identity.
function CorrectionDetails({ version }) {
  if (version.origin !== "HUMAN_CORRECTION") return null;
  return (
    <div className="mt-1 space-y-0.5 text-xs text-gray-600">
      <p>
        {version.author_label
          ? <>Corrected by: <span className="font-medium">{version.author_label}</span> (label as typed — identity not verified)</>
          : "Corrected by: no label given (identity not verified)"}
      </p>
      {version.correction_reason && <p>Reason: {version.correction_reason}</p>}
    </div>
  );
}

function VersionHistory({ history, expanded, onToggle, textClass, formatDate }) {
  const numberOf = Object.fromEntries(history.versions.map((v) => [v.id, v.version_number]));
  return (
    <ol className="mt-3 space-y-2" aria-label="Transcript versions">
      {history.versions.map((version) => {
        const isCurrent = version.version_number === history.current_version;
        const open = expanded.has(version.version_number);
        return (
          <li key={version.id} className="rounded-md border border-gray-200 p-2 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium text-gray-900">
                Version {version.version_number} — {originLabel(version.origin)}
              </span>
              <span
                className={`text-xs ${isCurrent ? "font-semibold text-green-700" : "text-gray-500"}`}
              >
                {isCurrent ? "Current version" : "Earlier version — not in use"}
              </span>
            </div>
            <p className="text-xs text-gray-500">
              Saved: {formatDate(version.created_at)}
              {version.parent_version_id && numberOf[version.parent_version_id] !== undefined &&
                ` · based on version ${numberOf[version.parent_version_id]}`}
            </p>
            <CorrectionDetails version={version} />
            <button
              type="button"
              onClick={() => onToggle(version.version_number)}
              aria-expanded={open}
              className="mt-1 text-xs text-primary-600 hover:text-primary-800"
            >
              {open ? `Hide text of version ${version.version_number}` : `Show text of version ${version.version_number}`}
            </button>
            {open && (
              <div className={`mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap rounded bg-gray-50 p-2 ${textClass}`}>
                {version.text}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/**
 * @param {Object} props
 * @param {string} props.caseId
 * @param {Object|null} props.transcript - Current version, as the case detail has it
 * @param {string} props.language - "hi" or "en"
 * @param {boolean} props.canEdit - False once the case is final
 * @param {boolean} props.entitiesStale - Extracted information is from an earlier/unknown version
 * @param {boolean} props.draftStale - FIR draft is from an earlier/unknown version
 * @param {string|null} props.blockedReason - Why a correction cannot be saved now (or null)
 * @param {Function} props.onRefresh - Reloads the case; resolves when done
 * @param {Function} props.onEditingChange - (hasUnsavedChanges) for the page's leave guard
 * @param {Function} props.formatDate
 */
function TranscriptPanel({
  caseId,
  transcript,
  language,
  canEdit,
  entitiesStale = false,
  draftStale = false,
  blockedReason = null,
  onRefresh,
  onEditingChange = () => {},
  formatDate = displayTimestamp,
}) {
  const textClass = language === "hi" ? "font-hindi" : "";

  // History (loaded on first opening)
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set());

  // Correction editor
  const [editing, setEditing] = useState(false);
  const [draftText, setDraftText] = useState("");
  const [baseVersion, setBaseVersion] = useState(null);
  const [baseText, setBaseText] = useState("");
  const [authorLabel, setAuthorLabel] = useState("");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [conflict, setConflict] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState(null);

  const currentNumber = transcript?.version_number ?? null;
  const hasUnsavedChanges =
    editing && (draftText !== baseText || authorLabel !== "" || reason !== "");

  useEffect(() => {
    onEditingChange(hasUnsavedChanges);
  }, [hasUnsavedChanges, onEditingChange]);

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      setHistory(await getTranscriptVersions(caseId));
    } catch (loadError) {
      setHistoryError(loadError.message);
    } finally {
      setHistoryLoading(false);
    }
  }, [caseId]);

  const toggleHistory = () => {
    const opening = !historyOpen;
    setHistoryOpen(opening);
    if (opening && history === null && !historyLoading) loadHistory();
  };

  // Reload what the server has: the case, and the history when it was loaded
  const reloadServerState = async () => {
    await onRefresh();
    if (history !== null || historyOpen) await loadHistory();
  };

  const toggleVersion = (number) =>
    setExpanded((open) => {
      const next = new Set(open);
      if (next.has(number)) next.delete(number);
      else next.add(number);
      return next;
    });

  const clearFeedback = () => {
    setError(null);
    setFieldErrors({});
    setConflict(false);
    setUncertain(false);
  };

  const startEditing = () => {
    setDraftText(transcript.text);
    setBaseText(transcript.text);
    setBaseVersion(currentNumber);
    setAuthorLabel("");
    setReason("");
    clearFeedback();
    setNotice(null);
    setEditing(true);
  };

  // Explicitly discards the editor's content
  const closeEditor = () => {
    setEditing(false);
    clearFeedback();
  };

  // The officer chooses to base the correction on the current version
  const rebase = () => {
    setBaseVersion(currentNumber);
    setBaseText(transcript.text);
    setConflict(false);
    setUncertain(false);
    setError(null);
  };

  // The current version is no longer the one the correction is based on
  const baseOutdated = editing && currentNumber !== null && baseVersion !== currentNumber;

  const saveDisabledReason = !canEdit
    ? "This case can no longer be changed."
    : blockedReason
      ? blockedReason
      : baseOutdated
        ? `Version ${currentNumber} is now current. Base your correction on it before saving.`
        : draftText.trim() === ""
          ? "The transcript text must not be blank."
          : draftText === baseText
            ? "The text has not been changed."
            : null;

  const handleSave = async () => {
    if (saveDisabledReason || saving) return;
    setSaving(true);
    clearFeedback();
    setNotice(null);
    try {
      const result = await updateTranscript(caseId, draftText, baseVersion, {
        authorLabel: authorLabel.trim() ? authorLabel : null,
        reason: reason.trim() ? reason : null,
      });
      setEditing(false);
      if (result?.version_created === false) {
        setNotice(`No change: the text is the same as version ${result.version_number}.`);
        return;
      }
      await reloadServerState();
      setNotice(
        `Version ${result?.version_number} saved as an officer correction. Earlier versions and the ` +
          "recording are unchanged. The extracted information and the FIR draft were made from an " +
          "earlier version: extract the information again and regenerate the draft before review. " +
          "Nothing was redone automatically.",
      );
    } catch (saveError) {
      // The officer's text, label and reason stay in the editor in every case
      setError(saveError.message);
      setFieldErrors(saveError.fieldErrors || {});
      if (saveError.status === 409) {
        setConflict(true);
        await reloadServerState();
      } else if (saveError.status === null || saveError.status === undefined) {
        setUncertain(true);
        await reloadServerState();
      } else if (saveError.status === 400 || saveError.status === 404) {
        await reloadServerState();
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="card">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-lg font-semibold text-gray-900">Transcript</h3>
        {canEdit && transcript && !editing && (
          <button
            type="button"
            onClick={startEditing}
            className="text-sm text-primary-600 hover:text-primary-800"
          >
            Correct transcript
          </button>
        )}
      </div>

      {(entitiesStale || draftStale) && (
        <div className="mb-3 rounded-md border border-yellow-300 bg-yellow-50 p-2 text-xs text-yellow-800" role="note">
          <p className="font-medium">Made from an earlier transcript version (kept, not deleted):</p>
          <ul className="ml-4 list-disc">
            {entitiesStale && (
              <li>
                The extracted information. Extract it again from the current version (Extracted
                Entities, below).
              </li>
            )}
            {draftStale && (
              <li>
                The FIR draft. It cannot be reviewed or approved until it is regenerated, after the
                information has been extracted again. A regenerated draft must still be reviewed.
              </li>
            )}
          </ul>
        </div>
      )}

      {notice && (
        <p className="mb-3 text-sm text-green-700" role="status">
          {notice}
        </p>
      )}

      {!transcript ? (
        <p className="text-sm text-gray-500">No transcript available</p>
      ) : (
        <>
          <div className="mb-2 text-xs text-gray-600">
            <p>
              <span className="font-medium text-gray-900">
                {currentNumber !== null ? `Version ${currentNumber} (current)` : "Current version"}
              </span>{" "}
              — {originLabel(transcript.origin)}
            </p>
            <CorrectionDetails version={transcript} />
            {(transcript.audio_filename || formatDuration(transcript.duration_seconds)) && (
              <p className="mt-1">
                Recording:{" "}
                {transcript.audio_filename && <span>{transcript.audio_filename}</span>}
                {formatDuration(transcript.duration_seconds) &&
                  ` (${formatDuration(transcript.duration_seconds)})`}
              </p>
            )}
            <p className="mt-1 italic">
              Correcting the transcript stores a new version. It never changes the original
              recording or any earlier version.
            </p>
          </div>

          {!editing && (
            <div
              className={`max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-gray-50 p-3 text-sm ${textClass}`}
              data-testid="current-transcript"
            >
              {transcript.text}
            </div>
          )}

          {editing && (
            <div className="space-y-3">
              {!canEdit && (
                <p className="text-sm text-red-600" role="alert">
                  This case can no longer be changed. Your text below was not saved.
                </p>
              )}

              {(conflict || baseOutdated) && canEdit && (
                <div className="rounded-md border border-orange-300 bg-orange-50 p-2 text-sm" role="alert">
                  <p className="text-orange-800">
                    {conflict
                      ? `A newer version was saved after you started editing. Nothing was stored by this request. `
                      : `Version ${currentNumber} was saved after you started editing version ${baseVersion}. `}
                    Your text is kept below. Compare it with the current version, then base your
                    correction on it and save again.
                  </p>
                  <p className="mt-2 text-xs font-medium text-gray-700">
                    Current version {currentNumber}:
                  </p>
                  <div className={`mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap rounded bg-white p-2 text-xs ${textClass}`}>
                    {transcript.text}
                  </div>
                  {baseOutdated && (
                    <button type="button" onClick={rebase} className="btn btn-secondary mt-2 text-xs py-1">
                      Base my correction on version {currentNumber}
                    </button>
                  )}
                </div>
              )}

              {uncertain && (
                <p className="text-sm text-orange-700" role="alert">
                  No answer was received, so it is not known whether the correction was stored. Your
                  text is kept and nothing will be resubmitted. The case has been reloaded: check the
                  current version and the history before saving again.
                </p>
              )}

              {error && !conflict && !uncertain && (
                <p className="text-sm text-red-600" role="alert">
                  Not saved: {error}
                </p>
              )}

              <p className="text-xs text-gray-600">
                Correcting version {baseVersion}. Saving creates a new version; no stored version is
                changed. The extracted information and the FIR draft will then be out of date and must
                be redone before review. Nothing is redone automatically.
              </p>

              <label className="block text-sm">
                <span className="mb-1 block font-medium text-gray-700">Corrected transcript text</span>
                <textarea
                  value={draftText}
                  onChange={(e) => setDraftText(e.target.value)}
                  readOnly={!canEdit}
                  className={`textarea h-64 text-sm ${textClass}`}
                />
              </label>
              {fieldErrors.text && <p className="text-xs text-red-600">{fieldErrors.text}</p>}

              <label className="block text-sm">
                <span className="mb-1 block font-medium text-gray-700">
                  Your name or label (optional — identity not verified)
                </span>
                <input
                  type="text"
                  value={authorLabel}
                  onChange={(e) => setAuthorLabel(e.target.value)}
                  maxLength={AUTHOR_LABEL_MAX_LENGTH}
                  readOnly={!canEdit}
                  className="input text-sm"
                />
              </label>
              {fieldErrors.author_label && (
                <p className="text-xs text-red-600">{fieldErrors.author_label}</p>
              )}

              <label className="block text-sm">
                <span className="mb-1 block font-medium text-gray-700">Reason for the correction (optional)</span>
                <textarea
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  maxLength={CORRECTION_REASON_MAX_LENGTH}
                  readOnly={!canEdit}
                  className="textarea h-16 text-sm"
                />
              </label>
              {fieldErrors.reason && <p className="text-xs text-red-600">{fieldErrors.reason}</p>}

              {saveDisabledReason && canEdit && (
                <p className="text-xs text-gray-600" role="status">
                  {saveDisabledReason}
                </p>
              )}

              <div className="flex space-x-2">
                {canEdit && (
                  <button
                    type="button"
                    onClick={handleSave}
                    disabled={saving || saveDisabledReason !== null}
                    className="btn btn-primary text-sm disabled:opacity-50"
                  >
                    {saving ? "Saving…" : "Save as new version"}
                  </button>
                )}
                <button type="button" onClick={closeEditor} disabled={saving} className="btn btn-secondary text-sm">
                  {canEdit ? "Cancel" : "Close and discard my text"}
                </button>
              </div>
            </div>
          )}

          <div className="mt-3">
            <button
              type="button"
              onClick={toggleHistory}
              aria-expanded={historyOpen}
              className="text-sm text-primary-600 hover:text-primary-800"
            >
              {historyOpen ? "Hide version history" : "Show version history"}
            </button>
            {historyOpen && (
              <>
                {historyLoading && <p className="mt-2 text-xs text-gray-500">Loading history…</p>}
                {historyError && (
                  <p className="mt-2 text-xs text-red-600" role="alert">
                    History could not be loaded: {historyError}{" "}
                    <button type="button" onClick={loadHistory} className="underline">
                      Try again
                    </button>
                  </p>
                )}
                {history && (
                  <VersionHistory
                    history={history}
                    expanded={expanded}
                    onToggle={toggleVersion}
                    textClass={textClass}
                    formatDate={formatDate}
                  />
                )}
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export default TranscriptPanel;
