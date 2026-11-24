/**
 * Transcript View (C9 transcript workspace)
 *
 * Shows a case's transcript as timed segments next to its recording, lets
 * the officer view every stored version (the original and each correction),
 * and stores a correction as a NEW version with a required reason.
 *
 * Rules:
 * - Version 1 (the original transcript) and every earlier version are shown
 *   read-only. Only the current version can be corrected, and a correction
 *   never changes a stored version: the server stores a new one.
 * - Clicking a segment seeks the recording to the segment's start and plays
 *   it. The segment being played is highlighted.
 * - A correction names the version it was based on. If another version is
 *   saved meanwhile, saving is refused and the officer's text is kept.
 * - "Transcript changed — re-run extraction" is shown when the server
 *   reports that extraction results or the FIR draft were made from an
 *   older version (stored version identifiers, not times or text). Nothing
 *   is re-extracted automatically.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  caseAudioUrl,
  createTranscriptRevision,
  getExtractionStaleness,
  getTranscriptSegments,
  getTranscriptVersions,
} from "../api/api";
import { displayTimestamp } from "../utils/timestamps";
import AudioPlayer, { formatClock } from "./AudioPlayer";
import {
  AUTHOR_LABEL_MAX_LENGTH,
  CORRECTION_REASON_MAX_LENGTH,
  ORIGIN_LABELS,
} from "./TranscriptPanel";

export const STALE_EXTRACTION_MESSAGE = "Transcript changed — re-run extraction";

const STALE_PARTS = {
  entities: "Extracted information",
  people: "Extracted people",
  fir_draft: "FIR draft",
};

function versionTitle(version) {
  if (version.version_number === 1) return "Version 1 — Original";
  return `Version ${version.version_number} — ${ORIGIN_LABELS[version.origin] || "Transcript"}`;
}

/** The segment playing at `seconds`: the last one that has started. */
export function segmentAt(segments, seconds) {
  if (!segments?.length || !Number.isFinite(seconds)) return null;
  let found = null;
  for (const segment of segments) {
    if (segment.start_seconds <= seconds + 0.001) found = segment;
    else break;
  }
  if (found && seconds > found.end_seconds + 0.25) {
    // Between two segments (silence): nothing is being spoken
    return null;
  }
  return found;
}

function StaleBanner({ staleness }) {
  if (!staleness?.stale) return null;
  const parts = Object.keys(STALE_PARTS).filter((key) => staleness[key]?.stale);
  return (
    <div
      className="mb-3 rounded-md border border-yellow-400 bg-yellow-50 p-3 text-sm text-yellow-900"
      role="alert"
      data-testid="stale-extraction-banner"
    >
      <p className="font-semibold">{STALE_EXTRACTION_MESSAGE}</p>
      <ul className="ml-4 mt-1 list-disc text-xs">
        {parts.map((key) => (
          <li key={key}>
            {STALE_PARTS[key]}: made from version {staleness[key].source_version ?? "unknown"}; the
            current version is {staleness.current_version}.
          </li>
        ))}
      </ul>
      <p className="mt-1 text-xs">
        Nothing was re-extracted automatically. The earlier results are kept until you redo them.
      </p>
    </div>
  );
}

function VersionDetails({ version, versionsById, formatDate }) {
  const parent = version.parent_version_id ? versionsById[version.parent_version_id] : null;
  return (
    <div className="mb-2 space-y-0.5 text-xs text-gray-600" data-testid="version-details">
      <p>
        Saved: {formatDate(version.created_at)}
        {parent && ` · based on version ${parent.version_number}`}
      </p>
      {version.origin === "HUMAN_CORRECTION" && (
        <>
          <p>
            Corrected by:{" "}
            {version.author_label
              ? `${version.author_label} (label as typed — identity not verified)`
              : "no label given (identity not verified)"}
          </p>
          {version.correction_reason && <p>Reason: {version.correction_reason}</p>}
        </>
      )}
    </div>
  );
}

/**
 * @param {Object} props
 * @param {string} props.caseId
 * @param {Object|null} props.transcript - Current version, as the case detail has it
 * @param {string} props.language - "hi" or "en"
 * @param {boolean} props.canEdit - False once the case is final
 * @param {string|null} [props.blockedReason] - Why a correction cannot be saved now
 * @param {Function} props.onRefresh - Reloads the case; resolves when done
 * @param {Function} [props.onEditingChange] - (hasUnsavedChanges)
 * @param {string} [props.stalenessKey] - Changes whenever extraction results may have changed
 * @param {Function} [props.formatDate]
 */
function TranscriptView({
  caseId,
  transcript,
  language,
  canEdit,
  blockedReason = null,
  onRefresh,
  onEditingChange = () => {},
  stalenessKey = "",
  formatDate = displayTimestamp,
}) {
  const textClass = language === "hi" ? "font-hindi" : "";
  const currentNumber = transcript?.version_number ?? null;
  const player = useRef(null);

  // Version history
  const [history, setHistory] = useState(null);
  const [historyError, setHistoryError] = useState(null);
  const [selected, setSelected] = useState(currentNumber);

  // Segments, by version number: {status: "loading"|"ready"|"error", data, error}
  const [segmentsByVersion, setSegmentsByVersion] = useState({});

  const [staleness, setStaleness] = useState(null);
  const [playhead, setPlayhead] = useState(null);
  const [clickedIndex, setClickedIndex] = useState(null);

  // Correction editor
  const [editing, setEditing] = useState(false);
  const [baseVersion, setBaseVersion] = useState(null);
  const [drafts, setDrafts] = useState({});
  const [wholeText, setWholeText] = useState("");
  const [reason, setReason] = useState("");
  const [authorLabel, setAuthorLabel] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState(null);

  const loadHistory = useCallback(async () => {
    setHistoryError(null);
    try {
      setHistory(await getTranscriptVersions(caseId));
    } catch (error) {
      setHistoryError(error.message);
    }
  }, [caseId]);

  // The history, again whenever a new current version appears; the new
  // current version is then the one shown
  useEffect(() => {
    if (currentNumber === null) return;
    setSelected(currentNumber);
    loadHistory();
  }, [currentNumber, loadHistory]);

  const loadSegments = useCallback(
    async (number) => {
      setSegmentsByVersion((all) => ({ ...all, [number]: { status: "loading" } }));
      try {
        const data = await getTranscriptSegments(caseId, number);
        setSegmentsByVersion((all) => ({ ...all, [number]: { status: "ready", data } }));
      } catch (error) {
        setSegmentsByVersion((all) => ({
          ...all,
          [number]: { status: "error", error: error.message },
        }));
      }
    },
    [caseId],
  );

  useEffect(() => {
    if (selected !== null && segmentsByVersion[selected] === undefined) loadSegments(selected);
  }, [selected, segmentsByVersion, loadSegments]);

  useEffect(() => {
    if (currentNumber === null) return undefined;
    let ignore = false;
    (async () => {
      try {
        const result = await getExtractionStaleness(caseId);
        if (!ignore) setStaleness(result);
      } catch {
        // No banner rather than a wrong one; the panels below keep their own notices
        if (!ignore) setStaleness(null);
      }
    })();
    return () => {
      ignore = true;
    };
  }, [caseId, currentNumber, stalenessKey]);

  const versions = useMemo(() => history?.versions ?? [], [history]);
  const versionsById = useMemo(
    () => Object.fromEntries(versions.map((v) => [v.id, v])),
    [versions],
  );
  const selectedVersion =
    versions.find((v) => v.version_number === selected) ||
    (selected === currentNumber ? transcript : null);
  const segmentState = selected !== null ? segmentsByVersion[selected] : undefined;
  const segments = segmentState?.status === "ready" ? segmentState.data.segments : [];
  const isCurrent = selected === currentNumber;

  const playing = segmentAt(segments, playhead);
  const activeIndex = playing ? playing.index : clickedIndex;

  // Offered only when the server says the recording is in storage: a legacy
  // transcript can name an audio file that was never kept, and the player
  // would only request it to get a 404. The recording belongs to the case,
  // so any loaded version's answer holds, and switching versions keeps the
  // player in place.
  const hasRecording = Object.values(segmentsByVersion).some(
    (state) => state.status === "ready" && state.data.has_recording === true,
  );

  const seekTo = (segment) => {
    setClickedIndex(segment.index);
    setPlayhead(segment.start_seconds);
    player.current?.seekTo(segment.start_seconds);
  };

  // --- editing ---------------------------------------------------------------

  const editsFrom = (source) =>
    source
      .filter((s) => drafts[s.index] !== undefined && drafts[s.index] !== s.text)
      .map((s) => ({ index: s.index, text: drafts[s.index] }));

  const baseText = transcript?.text ?? "";
  const changedEdits = editing && segments.length ? editsFrom(segments) : [];
  const changed = editing && (segments.length ? changedEdits.length > 0 : wholeText !== baseText);
  const hasUnsavedChanges = editing && (changed || reason !== "" || authorLabel !== "");

  useEffect(() => {
    onEditingChange(hasUnsavedChanges);
  }, [hasUnsavedChanges, onEditingChange]);

  const startEditing = () => {
    setDrafts(Object.fromEntries(segments.map((s) => [s.index, s.text])));
    setWholeText(baseText);
    setBaseVersion(currentNumber);
    setReason("");
    setAuthorLabel("");
    setSaveError(null);
    setConflict(false);
    setNotice(null);
    setEditing(true);
  };

  const cancelEditing = () => {
    setEditing(false);
    setSaveError(null);
    setConflict(false);
  };

  const baseOutdated = editing && baseVersion !== currentNumber;
  const blankSegment =
    editing && segments.length > 0 && changedEdits.some((edit) => edit.text.trim() === "");

  const saveDisabledReason = !canEdit
    ? "This case can no longer be changed."
    : blockedReason
      ? blockedReason
      : baseOutdated || conflict
        ? `Version ${currentNumber} was saved after you started. Cancel, then correct the current version.`
        : !changed
          ? "Change the text of at least one segment."
          : blankSegment || (!segments.length && wholeText.trim() === "")
            ? "The transcript text must not be blank."
            : reason.trim() === ""
              ? "Give a reason for the correction."
              : null;

  const handleSave = async () => {
    if (saveDisabledReason || saving) return;
    setSaving(true);
    setSaveError(null);
    setNotice(null);
    try {
      const result = await createTranscriptRevision(caseId, {
        baseVersion,
        reason,
        authorLabel: authorLabel.trim() ? authorLabel : null,
        ...(segments.length ? { segmentEdits: changedEdits } : { text: wholeText }),
      });
      setEditing(false);
      if (result?.version_created === false) {
        setNotice(`No change: the text is the same as version ${result.version_number}.`);
        return;
      }
      setNotice(
        `Version ${result.version_number} saved. Version 1 and every earlier version are unchanged.`,
      );
      await onRefresh();
    } catch (error) {
      // The officer's text and reason stay in the editor
      setSaveError(error.message);
      if (error.status === 409) {
        setConflict(true);
        await onRefresh();
      }
    } finally {
      setSaving(false);
    }
  };

  // --- rendering -------------------------------------------------------------

  if (!transcript) {
    return (
      <div className="card">
        <h3 className="mb-3 text-lg font-semibold text-gray-900">Transcript</h3>
        <p className="text-sm text-gray-500">No transcript available</p>
      </div>
    );
  }

  return (
    <div className="card" data-testid="transcript-view">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-lg font-semibold text-gray-900">Transcript</h3>
        {canEdit && isCurrent && !editing && segmentState?.status === "ready" && (
          <button
            type="button"
            onClick={startEditing}
            className="text-sm text-primary-600 hover:text-primary-800"
          >
            Correct transcript
          </button>
        )}
      </div>

      <StaleBanner staleness={staleness} />

      {notice && (
        <p className="mb-3 text-sm text-green-700" role="status">
          {notice}
        </p>
      )}

      {/* Versions */}
      <div className="mb-3">
        {historyError && (
          <p className="text-xs text-red-600" role="alert">
            The version list could not be loaded: {historyError}{" "}
            <button type="button" onClick={loadHistory} className="underline">
              Try again
            </button>
          </p>
        )}
        {versions.length > 0 && (
          <div className="flex flex-wrap gap-2" role="group" aria-label="Transcript versions">
            {versions.map((version) => {
              const isSelected = version.version_number === selected;
              const isCurrentVersion = version.version_number === currentNumber;
              return (
                <button
                  key={version.id}
                  type="button"
                  aria-pressed={isSelected}
                  disabled={editing}
                  onClick={() => setSelected(version.version_number)}
                  className={`rounded-md border px-2 py-1 text-xs disabled:opacity-50 ${
                    isSelected
                      ? "border-primary-600 bg-primary-50 font-semibold text-primary-800"
                      : "border-gray-300 text-gray-700 hover:bg-gray-50"
                  }`}
                >
                  {version.version_number === 1 ? "Version 1 (original)" : `Version ${version.version_number}`}
                  {isCurrentVersion ? " · current" : ""}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {selectedVersion && (
        <div className="mb-2">
          <p className="text-sm font-medium text-gray-900" data-testid="selected-version">
            Viewing {versionTitle(selectedVersion)}
            {isCurrent ? " (current version)" : " (earlier version — read-only)"}
          </p>
          {selected === 1 && (
            <p className="text-xs italic text-gray-600">
              The original transcript is kept exactly as first stored and is never changed.
              {selectedVersion.origin === "ASR_ORIGINAL" &&
                " Automatic transcription — not independently verified."}
            </p>
          )}
          <VersionDetails
            version={selectedVersion}
            versionsById={versionsById}
            formatDate={formatDate}
          />
        </div>
      )}

      {hasRecording && (
        <div className="mb-3">
          <AudioPlayer ref={player} src={caseAudioUrl(caseId)} onTimeUpdate={setPlayhead} />
        </div>
      )}

      {/* Segments */}
      {currentNumber === null && (
        <div
          className={`max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-gray-50 p-3 text-sm ${textClass}`}
          data-testid="plain-transcript"
        >
          {transcript.text}
        </div>
      )}
      {segmentState?.status === "loading" && (
        <p className="text-sm text-gray-500" role="status">
          Loading transcript segments…
        </p>
      )}
      {segmentState?.status === "error" && (
        <>
          <p className="mb-2 text-sm text-red-600" role="alert">
            The timed segments could not be loaded: {segmentState.error}{" "}
            <button type="button" onClick={() => loadSegments(selected)} className="underline">
              Try again
            </button>
          </p>
          {selectedVersion && !editing && (
            <div
              className={`max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-gray-50 p-3 text-sm ${textClass}`}
              data-testid="plain-transcript"
            >
              {selectedVersion.text}
            </div>
          )}
        </>
      )}

      {segmentState?.status === "ready" && !editing && (
        <>
          {segments.length > 0 ? (
            <ol
              className={`max-h-96 space-y-1 overflow-y-auto rounded-lg bg-gray-50 p-2 text-sm ${textClass}`}
              aria-label="Transcript segments"
            >
              {segments.map((segment) => {
                const active = segment.index === activeIndex;
                return (
                  <li key={segment.index}>
                    <button
                      type="button"
                      onClick={() => seekTo(segment)}
                      aria-current={active ? "true" : undefined}
                      data-testid={`segment-${segment.index}`}
                      className={`flex w-full gap-3 rounded px-2 py-1 text-left hover:bg-white ${
                        active ? "bg-primary-50 ring-1 ring-primary-300" : ""
                      }`}
                    >
                      <span className="shrink-0 font-mono text-xs text-gray-500">
                        {formatClock(segment.start_seconds)}–{formatClock(segment.end_seconds)}
                      </span>
                      <span className="text-gray-900">{segment.text}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
          ) : (
            <div
              className={`max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-gray-50 p-3 text-sm ${textClass}`}
              data-testid="plain-transcript"
            >
              {selectedVersion?.text}
            </div>
          )}
          {segmentState.data.derived && segments.length > 0 && (
            <p className="mt-1 text-xs text-gray-500">
              Times are those of the recording, carried over from the original segments.
            </p>
          )}
        </>
      )}

      {editing && (
        <div className="space-y-3">
          {(conflict || baseOutdated) && (
            <p className="rounded-md border border-orange-300 bg-orange-50 p-2 text-sm text-orange-800" role="alert">
              A newer version was saved after you started correcting version {baseVersion}. Nothing
              was stored by your request; your text is kept below.
            </p>
          )}
          {saveError && !conflict && (
            <p className="text-sm text-red-600" role="alert">
              Not saved: {saveError}
            </p>
          )}
          <p className="text-xs text-gray-600">
            Correcting version {baseVersion}. Saving stores a new version; no stored version is
            changed. Extracted information and the FIR draft will then be out of date.
          </p>

          {segments.length > 0 ? (
            <ol className="space-y-2" aria-label="Segments being corrected">
              {segments.map((segment) => (
                <li key={segment.index}>
                  <label className="block text-sm">
                    <span className="mb-1 flex items-center gap-2 text-xs text-gray-600">
                      <span className="font-mono">
                        {formatClock(segment.start_seconds)}–{formatClock(segment.end_seconds)}
                      </span>
                      <span>Segment {segment.index + 1}</span>
                    </span>
                    <textarea
                      value={drafts[segment.index] ?? ""}
                      onChange={(event) =>
                        setDrafts((all) => ({ ...all, [segment.index]: event.target.value }))
                      }
                      className={`textarea h-16 text-sm ${textClass}`}
                    />
                  </label>
                  {hasRecording && (
                    <button
                      type="button"
                      onClick={() => seekTo(segment)}
                      className="text-xs text-primary-600 hover:text-primary-800"
                    >
                      Play from {formatClock(segment.start_seconds)}
                    </button>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            <label className="block text-sm">
              <span className="mb-1 block font-medium text-gray-700">Corrected transcript text</span>
              <textarea
                value={wholeText}
                onChange={(event) => setWholeText(event.target.value)}
                className={`textarea h-64 text-sm ${textClass}`}
              />
            </label>
          )}

          <label className="block text-sm">
            <span className="mb-1 block font-medium text-gray-700">Reason for the correction (required)</span>
            <textarea
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              maxLength={CORRECTION_REASON_MAX_LENGTH}
              required
              className="textarea h-16 text-sm"
            />
          </label>
          <label className="block text-sm">
            <span className="mb-1 block font-medium text-gray-700">
              Your name or label (optional — identity not verified)
            </span>
            <input
              type="text"
              value={authorLabel}
              onChange={(event) => setAuthorLabel(event.target.value)}
              maxLength={AUTHOR_LABEL_MAX_LENGTH}
              className="input text-sm"
            />
          </label>

          {saveDisabledReason && (
            <p className="text-xs text-gray-600" role="status">
              {saveDisabledReason}
            </p>
          )}
          <div className="flex space-x-2">
            <button
              type="button"
              onClick={handleSave}
              disabled={saving || saveDisabledReason !== null}
              className="btn btn-primary text-sm disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save as new version"}
            </button>
            <button type="button" onClick={cancelEditing} disabled={saving} className="btn btn-secondary text-sm">
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export default TranscriptView;
