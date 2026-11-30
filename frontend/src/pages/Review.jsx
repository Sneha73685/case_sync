/**
 * Review Page Component
 * Handles the case: transcript, extraction, people, field review and
 * approval (C12, components/FieldReviewPanel.jsx), the template FIR draft
 * (edit, review, reject) and the PDF download.
 *
 * A case is approved only through field review, which stores the immutable
 * FIR snapshot on the server. The draft's own workflow no longer approves.
 */

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { useParams, useLocation, Link } from "react-router-dom";
import useStore from "../store/useStore";
import useAuth from "../store/useAuth";
import {
  getCaseDetail,
  updateFIRDraft,
  updateCaseStatus,
  extractEntities,
  generateFIR,
  regenerateFIR,
  downloadPDF,
} from "../api/api";
import AttachRecording from "../components/AttachRecording";
import ProcessingStatus from "../components/ProcessingStatus";
import useProcessingStatus from "../hooks/useProcessingStatus";
import RegistrationCard from "../components/RegistrationCard";
import TranscriptView from "../components/TranscriptView";
import EntitiesPanel from "../components/EntitiesPanel";
import PeoplePanel from "../components/PeoplePanel";
import ExtractionWarnings from "../components/ExtractionWarnings";
import FieldReviewPanel from "../components/FieldReviewPanel";
import {
  useUnsavedChangesGuard,
  UnsavedChangesDialog,
} from "../components/UnsavedChanges";
import { firGenerationOverrides } from "../utils/registration";
import { displayTimestamp } from "../utils/timestamps";

// Status badge component
function StatusBadge({ status }) {
  const statusConfig = {
    DRAFT: { class: "badge-draft", label: "Draft", icon: "📝" },
    REVIEWED: { class: "badge-reviewed", label: "Reviewed", icon: "👀" },
    APPROVED: { class: "badge-approved", label: "Approved", icon: "✅" },
    REJECTED: { class: "badge-rejected", label: "Rejected", icon: "❌" },
  };

  const config = statusConfig[status] || statusConfig.DRAFT;

  return (
    <span className={`badge ${config.class} text-sm`}>
      {config.icon} {config.label}
    </span>
  );
}

// Language badge component
function LanguageBadge({ language }) {
  const isHindi = language === "hi";
  return (
    <span className={`badge ${isHindi ? "badge-hindi" : "badge-english"}`}>
      {isHindi ? "हिंदी (Hindi)" : "English"}
    </span>
  );
}

// Asks before an action that replaces stored data. Same structure and
// styling as UnsavedChangesDialog; Cancel is the default (focused) choice.
const CONFIRMATIONS = {
  extract: {
    title: "Replace extracted information?",
    message:
      "Extracting information again will replace the currently stored extracted information, including any manual corrections. This action cannot be undone. Do you want to continue?",
    confirm: "Replace and extract again",
    // What happens to people: nothing is merged, removed or changed
    details: [
      "People already added to this case, and their roles, are kept.",
      "People imported from the earlier extraction may then be shown as from an earlier transcript version.",
      "Importing people from the new extraction may add further records with the same names.",
      "You can review the list and remove duplicate records yourself under People and Roles.",
    ],
  },
  regenerate: {
    title: "Replace FIR draft?",
    message:
      "Regenerating this draft will replace its existing contents, including any manual edits. The new draft will return to DRAFT status and must be reviewed again. Do you want to continue?",
    confirm: "Replace and regenerate",
  },
};

// Shown wherever an existing draft may not reflect edited information.
// Nothing records which information a draft was made from beyond its
// transcript version, so this is a reminder, not a detection.
export const DRAFT_NOT_UPDATED_NOTE =
  "Changes to extracted information do not automatically update an existing FIR draft. Regenerate the draft to incorporate the latest information, then review it again.";

function ConfirmDialog({ action, onConfirm, onCancel }) {
  if (!action) return null;
  const { title, message, confirm, details = [] } = CONFIRMATIONS[action];

  return (
    <div
      className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
      aria-describedby="confirm-message"
    >
      <div className="bg-white p-6 rounded-lg shadow-xl max-w-md mx-4">
        <h2 id="confirm-title" className="text-lg font-semibold text-gray-900 mb-2">
          {title}
        </h2>
        <div id="confirm-message" className="mb-5 space-y-2 text-sm text-gray-600">
          <p>{message}</p>
          {details.length > 0 && (
            <ul className="list-disc space-y-1 pl-5">
              {details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
        <div className="flex justify-end space-x-3">
          <button onClick={onConfirm} className="btn btn-secondary text-red-600">
            {confirm}
          </button>
          <button autoFocus onClick={onCancel} className="btn btn-primary">
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

function Review() {
  const { caseId } = useParams();
  const location = useLocation();
  // Message handed over by the upload page when a processing step failed
  const arrivalNotice = location.state?.notice;
  const {
    currentCase,
    transcript,
    entities,
    firDraft,
    loadFullCase,
    setFirDraft,
    setEntities,
    updateStatus,
    setLoading,
    setError,
    setSuccess,
  } = useStore();

  // Local state
  const [editingFIR, setEditingFIR] = useState(false);
  const [firContent, setFirContent] = useState("");
  const [officerNotes, setOfficerNotes] = useState("");
  // The officer recorded for a review, approval or rejection is the signed-in
  // officer, taken by the server from the session: shown here, never typed.
  const signedInOfficer = useAuth((state) => state.officer);
  const [loadingLocal, setLoadingLocal] = useState(true);
  // Recovery actions: which one is running, and the last failure of each
  const [busyAction, setBusyAction] = useState(null); // "extract" | "generate" | "regenerate"
  const [actionError, setActionError] = useState({});
  // Last failure of "Save Changes"; the typed text stays in the editor
  const [saveError, setSaveError] = useState(null);
  // The registration editor holds changes that are not saved yet
  const [registrationDirty, setRegistrationDirty] = useState(false);
  // The transcript correction editor holds text that is not saved yet
  const [transcriptDirty, setTranscriptDirty] = useState(false);
  // The entities editor holds changes that are not saved yet
  const [entitiesDirty, setEntitiesDirty] = useState(false);
  // The people panel holds a typed name (a new person or a rename) not saved yet
  const [peopleDirty, setPeopleDirty] = useState(false);
  // A field decision is open in the field review panel and not recorded yet
  const [fieldsDirty, setFieldsDirty] = useState(false);
  // Incremented whenever the case is reloaded: the field review reloads with it
  const [caseVersion, setCaseVersion] = useState(0);
  // The extracted information was saved on this page since the draft was
  // last generated here. Only what happened on this page is known: edits
  // made before it was opened are not detected.
  const [entitiesSavedHere, setEntitiesSavedHere] = useState(false);
  // A replacing recovery action waiting for the officer's confirmation
  const [confirmAction, setConfirmAction] = useState(null); // "extract" | "regenerate"
  // Set synchronously while a recovery action runs: a second click arriving
  // before the buttons re-render as disabled starts nothing
  const actionRunning = useRef(false);

  // What the FIR editor and the notes field hold, and what was last loaded
  // into them: a reload with keepEdits leaves text the officer typed alone.
  const typedRef = useRef({ editing: false, content: "", notes: "", loadedContent: "", loadedNotes: "" });
  typedRef.current.editing = editingFIR;
  typedRef.current.content = firContent;
  typedRef.current.notes = officerNotes;

  // Load the case as the server has it. Returns the case detail, or null
  // when it could not be loaded. With keepEdits (a reload the officer did
  // not ask for, such as when background processing finishes), unsaved FIR
  // text and notes typed on this page are kept.
  const refreshCase = useCallback(async (options) => {
    if (!caseId) return null;
    const keepEdits = options?.keepEdits === true;

    try {
      const fullCase = await getCaseDetail(caseId);
      loadFullCase(fullCase);
      setCaseVersion((version) => version + 1);
      const typed = typedRef.current;
      const storedContent = fullCase.fir_draft?.content || "";
      const storedNotes = fullCase.fir_draft?.officer_notes || "";
      if (!(keepEdits && typed.editing && typed.content !== typed.loadedContent)) {
        setFirContent(storedContent);
        typed.loadedContent = storedContent;
      }
      if (!(keepEdits && typed.notes !== typed.loadedNotes)) {
        setOfficerNotes(storedNotes);
        typed.loadedNotes = storedNotes;
      }
      return fullCase;
    } catch (error) {
      setError(error.message);
      return null;
    }
  }, [caseId, loadFullCase, setError]);

  // Always load from the server when the page opens: what is shown and which
  // actions are offered must reflect the stored case, not data kept from the
  // upload page (which is partial when a processing step failed).
  useEffect(() => {
    let active = true;
    setLoadingLocal(true);
    setEditingFIR(false);
    setActionError({});
    setSaveError(null);
    setRegistrationDirty(false);
    setTranscriptDirty(false);
    setEntitiesDirty(false);
    setPeopleDirty(false);
    setFieldsDirty(false);
    setEntitiesSavedHere(false);
    refreshCase().then((loaded) => {
      if (!active) return;
      setLoadingLocal(false);
      if (loaded && arrivalNotice) setError(arrivalNotice);
    });
    return () => {
      active = false;
    };
  }, [refreshCase, arrivalNotice, setError]);

  // Background processing of the recording (transcription, then
  // extraction): polled while it runs. When it ends the case is reloaded,
  // keeping anything typed on this page.
  const processingInitial = useMemo(
    () =>
      currentCase && String(currentCase.id) === String(caseId)
        ? {
            case_id: currentCase.id,
            processing_status: currentCase.processing_status ?? null,
            processing_error_code: currentCase.processing_error_code ?? null,
            processing_attempts: currentCase.processing_attempts ?? null,
            processing_updated_at: currentCase.processing_updated_at ?? null,
          }
        : null,
    [currentCase, caseId],
  );
  const handleProcessingSettled = useCallback(
    async (status) => {
      await refreshCase({ keepEdits: true });
      if (status === "ready") {
        setSuccess(
          "Processing finished. Check the transcript, then the extracted information: both are suggestions until you confirm them.",
        );
      }
    },
    [refreshCase, setSuccess],
  );
  const {
    processing,
    active: processingActive,
    paused: processingPaused,
    resume: resumeProcessingChecks,
    retry: retryProcessingRun,
    retrying: processingRetrying,
    retryError: processingRetryError,
  } = useProcessingStatus(caseId, processingInitial, { onSettled: handleProcessingSettled });
  const processingBlockedReason = processingActive
    ? "The recording is still being processed. This can be done when processing has finished."
    : null;

  // Run a processing step that is missing for this case (also used to retry
  // one that failed). Nothing is uploaded again: the stored transcript is used.
  const runRecoveryAction = async (action, operation, successMessage) => {
    if (actionRunning.current) return;
    actionRunning.current = true;
    setBusyAction(action);
    setActionError((errors) => ({ ...errors, [action]: null }));
    try {
      await operation(caseId);
      // A draft made now is made from the information as it is stored now
      if (action === "generate" || action === "regenerate") setEntitiesSavedHere(false);
      await refreshCase();
      setSuccess(successMessage);
    } catch (error) {
      // The request may still have completed on the server (for example
      // after a timeout), so show the case as it is actually stored.
      await refreshCase();
      setActionError((errors) => ({ ...errors, [action]: error.message }));
      setError(error.message);
    } finally {
      actionRunning.current = false;
      setBusyAction(null);
    }
  };

  const handleExtract = () =>
    runRecoveryAction(
      "extract",
      extractEntities,
      "Information extracted from the transcript. Please verify it.",
    );

  // After a transcript correction: extract again from the current version.
  // Only on the officer's request; it replaces the stored information.
  // Unsaved FIR text would be replaced by the reload that follows, and
  // unsaved entity edits by the extraction itself
  const reExtractBlockedReason = () =>
    hasUnsavedChanges
      ? "Save or cancel your changes to the FIR text first."
      : entitiesDirty
        ? "Save or cancel your changes to the extracted information first."
        : null;

  const reExtract = () =>
    runRecoveryAction(
      "extract",
      extractEntities,
      "Information extracted again from the current transcript version. Please verify it. The FIR draft is not regenerated automatically.",
    );

  // A registered case passes its complainant name, address and police
  // station: the only registration values the generate endpoint accepts.
  const handleGenerate = () =>
    runRecoveryAction(
      "generate",
      (id) => generateFIR(id, firGenerationOverrides(currentCase)),
      "FIR draft generated.",
    );

  // Regenerate a draft made from an earlier transcript version, from the
  // current entities. Only on the officer's request; the new draft is in
  // DRAFT and must be reviewed.
  const regenerate = () =>
    runRecoveryAction(
      "regenerate",
      (id) => regenerateFIR(id, firGenerationOverrides(currentCase)),
      "FIR draft regenerated from the current information. It must be reviewed before approval.",
    );

  // Both replace stored data: nothing is sent until the officer confirms
  const regenerateBlockedReason = () =>
    hasUnsavedChanges
      ? "Save or cancel your changes to the FIR text first."
      : entitiesDirty
        ? "Save or cancel your changes to the extracted information first."
        : null;

  // Opens the confirmation; refused (with the reason) while edits are unsaved
  const requestConfirmation = (action) => {
    const blocked = action === "extract" ? reExtractBlockedReason() : regenerateBlockedReason();
    if (blocked) {
      setError(blocked);
      return;
    }
    setConfirmAction(action);
  };

  const confirmPending = () => {
    const action = confirmAction;
    setConfirmAction(null);
    // Checked again: nothing may have become unsaved since the dialog opened
    const blocked = action === "extract" ? reExtractBlockedReason() : regenerateBlockedReason();
    if (blocked) {
      setError(blocked);
      return;
    }
    if (action === "extract") reExtract();
    else if (action === "regenerate") regenerate();
  };

  // Save FIR changes
  const handleSaveFIR = async () => {
    const statusBefore = firDraft?.status;
    setSaveError(null);
    try {
      setLoading(true);
      // The server decides the resulting state: changing the text of a
      // reviewed draft returns it to DRAFT.
      const saved = await updateFIRDraft(caseId, {
        content: firContent,
        officer_notes: officerNotes,
      });
      setFirDraft(saved);
      updateStatus(saved.status);
      setEditingFIR(false);
      setSuccess(
        saved.status !== statusBefore
          ? "FIR draft saved. The text changed, so it must be reviewed again before approval."
          : "FIR draft saved successfully",
      );
    } catch (error) {
      // Nothing is reloaded here: the editor keeps exactly what was typed,
      // stays open, and "Save Changes" can be pressed again.
      setSaveError(error.message);
      setError(error.message);
    } finally {
      setLoading(false);
    }
  };

  // Update case status
  const handleStatusUpdate = async (newStatus) => {
    // No status change while anything typed on this page is unsaved: a
    // reload would replace the FIR editor's text, and a review or approval
    // must not be made while other changes are still outstanding. The
    // buttons are disabled in this state; the same rule is enforced here.
    const blocked = statusBlockedReason();
    if (blocked) {
      setError(blocked);
      return;
    }

    try {
      setLoading(true);
      await updateCaseStatus(caseId, newStatus, officerNotes);
      await refreshCase();
      setSuccess(`Case status updated to ${newStatus}`);
    } catch (error) {
      // Show the state the case is really in (it may have changed elsewhere)
      await refreshCase();
      setError(error.message);
    } finally {
      setLoading(false);
    }
  };

  // Download PDF: the server prints the approved snapshot of an approved
  // case, or the draft (marked as a draft) of any other case
  const handleDownloadPDF = async () => {
    try {
      setLoading(true);
      const result = await downloadPDF(caseId);
      setSuccess(
        result?.document === "approved-snapshot"
          ? "Approved FIR downloaded (printed from the approved snapshot)."
          : "Draft PDF downloaded. It is not an approved FIR.",
      );
    } catch (error) {
      setError(error.message);
    } finally {
      setLoading(false);
    }
  };

  // Server timestamps (UTC) shown in the viewer's timezone; passed to the
  // registration, transcript and entity panels so every time reads the same
  const formatDate = displayTimestamp;

  // Text typed in the editor that is not stored yet
  const hasUnsavedChanges =
    editingFIR && firDraft != null && firContent !== firDraft.content;

  // Leaving the page is held back while there is unsaved FIR text or an
  // unsaved registration change (see components/UnsavedChanges.jsx). Saving
  // or cancelling clears both, so neither is affected.
  // Unsaved work anywhere on the page, by panel. Nothing is discarded here:
  // the officer saves or discards it in its own panel.
  const unsavedWork = [
    hasUnsavedChanges && "FIR text",
    registrationDirty && "registration details",
    transcriptDirty && "transcript correction",
    entitiesDirty && "extracted information",
    peopleDirty && "people and roles",
    fieldsDirty && "field decision",
  ].filter(Boolean);
  function statusBlockedReason() {
    return unsavedWork.length > 0
      ? `Save or discard your unsaved changes first (${unsavedWork.join(", ")}). The status cannot be changed while changes are outstanding.`
      : null;
  }

  const { blocker } = useUnsavedChangesGuard(
    hasUnsavedChanges || registrationDirty || transcriptDirty || entitiesDirty || peopleDirty ||
      fieldsDirty,
  );

  if (loadingLocal) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-8">
        <div className="flex items-center justify-center h-64">
          <div className="loading-spinner w-12 h-12"></div>
        </div>
      </div>
    );
  }

  if (!currentCase || currentCase.id !== caseId) {
    return (
      <div className="max-w-7xl mx-auto px-4 py-8">
        <div className="text-center py-12">
          <h2 className="text-2xl font-bold text-gray-900 mb-4">
            Case Not Found
          </h2>
          <Link to="/dashboard" className="btn btn-primary">
            Go to Dashboard
          </Link>
        </div>
      </div>
    );
  }

  // Approved: by field approval (the case, with its snapshot), or a draft
  // approved before field approval existed. Either way the case is final.
  const caseIsFinal = firDraft?.status === "APPROVED" || currentCase?.status === "APPROVED";
  const isApproved = caseIsFinal;
  // Officer names recorded before sign-in existed have no officer ID: they
  // are free text that nobody verified, and are marked as such.
  const unverifiedRoles = [
    ["reviewed_by", "reviewed_by_officer_id", "reviewer"],
    ["approved_by", "approved_by_officer_id", "approver"],
    ["rejected_by", "rejected_by_officer_id", "rejecting officer"],
  ]
    .filter(([label, id]) => firDraft?.[label] && !firDraft?.[id])
    .map(([, , role]) => role);

  // Which processing steps are missing. A step is offered only when the data
  // it needs is stored, the step has not been done, and the case is not final.
  // While the recording is being processed, the server refuses these steps
  // (409): they are not offered (the processing panel says what is running)
  const canExtract = !!transcript?.text && !entities && !caseIsFinal && !processingActive;
  const canGenerate = !!entities && !firDraft && !caseIsFinal && !processingActive;
  // Made from an earlier (or unknown) transcript version: kept, but redone
  // only on the officer's request
  const entitiesStale = entities?.is_stale === true;
  const draftStale = firDraft?.is_stale === true;
  const canReExtract = !!transcript?.text && entitiesStale && !caseIsFinal && !processingActive;
  // Regenerating replaces the draft (after confirmation): offered for an
  // out-of-date draft, and for a current one (for example after editing the
  // extracted information), whenever the information is current
  const canRegenerate =
    !!firDraft && !!entities && !entitiesStale && !caseIsFinal && !processingActive;
  const showRegenerate =
    !!firDraft && !caseIsFinal && !processingActive && (draftStale || canRegenerate);
  // The recording can be attached while nothing is being (or was) processed
  // for the case, or when the earlier recording was lost before it was
  // transcribed; otherwise the processing panel shows where things stand
  const processingStatus = processing?.processing_status ?? null;
  const canAttachRecording =
    processingStatus === null ||
    (processingStatus === "failed" && processing?.processing_error_code === "audio_missing");
  const regenerateBlocked = hasUnsavedChanges || entitiesDirty;

  return (
    <div className="max-w-7xl mx-auto px-4 py-8">
      <ConfirmDialog
        action={confirmAction}
        onConfirm={confirmPending}
        onCancel={() => setConfirmAction(null)}
      />

      {/* Unsaved-changes dialog: shown when a navigation is being held back */}
      <UnsavedChangesDialog
        blocker={blocker}
        message={
          hasUnsavedChanges
            ? "Your changes to the FIR text have not been saved. If you leave this page they will be lost."
            : transcriptDirty
              ? "Your transcript correction has not been saved. If you leave this page it will be lost."
              : entitiesDirty
                ? "Your changes to the extracted information have not been saved. If you leave this page they will be lost."
                : peopleDirty && !registrationDirty
                  ? "A name you typed under People and Roles has not been saved. If you leave this page it will be lost."
                  : fieldsDirty && !registrationDirty
                    ? "A field decision you started has not been recorded. If you leave this page it will be lost."
                    : "Your changes to the registration details have not been saved. If you leave this page they will be lost."
        }
      />

      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <div className="flex items-center space-x-3 mb-2">
            <h1 className="text-3xl font-bold text-gray-900">
              Case: {caseId.substring(0, 8).toUpperCase()}
            </h1>
            <StatusBadge
              status={currentCase?.status === "APPROVED" ? "APPROVED" : firDraft?.status || "DRAFT"}
            />
            <LanguageBadge language={currentCase?.language} />
          </div>
          <p className="text-gray-600">
            Created: {formatDate(currentCase?.created_at)}
          </p>
        </div>

        <div className="flex items-center space-x-3">
          <Link to="/dashboard" className="btn btn-secondary">
            ← Back to Dashboard
          </Link>
        </div>
      </div>

      {/* Background processing of the recording: shown while it runs, and
          with the reason and Retry when it failed */}
      <div className="mb-6 empty:hidden">
        <ProcessingStatus
          processing={processing}
          paused={processingPaused}
          onResume={resumeProcessingChecks}
          onRetry={retryProcessingRun}
          retrying={processingRetrying}
          retryError={processingRetryError}
        />
      </div>

      <div className="grid lg:grid-cols-3 gap-6">
        {/* Left Column - Transcript & Entities */}
        <div className="lg:col-span-1 space-y-6">
          {/* Registration (registered cases only; nothing is inferred for
              cases created by the audio-first upload) */}
          {currentCase.registered_at && (
            <RegistrationCard
              key={`registration-${currentCase.id}`}
              caseData={currentCase}
              canEdit={!firDraft && !caseIsFinal}
              lockedReason={
                caseIsFinal
                  ? "This case is approved and can no longer be changed."
                  : "The registration can no longer be changed because an FIR draft has been generated from it."
              }
              onRefresh={refreshCase}
              onEditingChange={setRegistrationDirty}
              formatDate={formatDate}
            />
          )}

          {/* Transcript: attach a recording when there is none yet */}
          {!transcript && !caseIsFinal ? (
            <div className="card">
              <h3 className="text-lg font-semibold text-gray-900 mb-3">
                Transcript
              </h3>
              {canAttachRecording ? (
                <AttachRecording
                  caseId={caseId}
                  onRefresh={refreshCase}
                  // Registered without audio and never processed: the case
                  // language is still the one given at registration, not a
                  // detected one (the case record is checked too: the live
                  // status loads later). A case created by an earlier audio
                  // upload (no registered_at) may hold a detected language.
                  registeredLanguage={
                    currentCase?.registered_at &&
                    processingStatus === null &&
                    currentCase?.processing_status == null
                      ? currentCase?.language
                      : null
                  }
                />
              ) : (
                <p className="text-sm text-gray-600">
                  The recording is stored. Its transcript appears here when transcription has
                  finished.
                </p>
              )}
            </div>
          ) : (
            <TranscriptView
              key={caseId}
              caseId={caseId}
              transcript={transcript}
              language={currentCase?.language}
              canEdit={!caseIsFinal}
              stalenessKey={[
                transcript?.id,
                entities?.source_transcript_id,
                entities?.extracted_at,
                firDraft?.source_transcript_id,
                firDraft?.updated_at,
              ].join("|")}
              blockedReason={
                hasUnsavedChanges
                  ? "Save or cancel your changes to the FIR text first: saving a correction reloads the case."
                  : processingBlockedReason
              }
              onRefresh={refreshCase}
              onEditingChange={setTranscriptDirty}
              formatDate={formatDate}
            />
          )}

          {/* Entities Box */}
          <div className="card">
            <h3 className="text-lg font-semibold text-gray-900 mb-4">
              Extracted Entities
            </h3>

            {entities ? (
              <EntitiesPanel
                key={caseId}
                caseId={caseId}
                entities={entities}
                transcript={transcript}
                language={currentCase?.language}
                caseIsFinal={caseIsFinal}
                blockedReason={processingBlockedReason}
                onSaved={(saved) => {
                  setEntities(saved);
                  setEntitiesSavedHere(true);
                }}
                onRefresh={refreshCase}
                onEditingChange={setEntitiesDirty}
                formatDate={formatDate}
                staleAction={canReExtract && (
                  <div className="mt-2 space-y-2">
                    <p className="text-yellow-800">
                      This information was extracted from an earlier transcript
                      version (or its source is unknown). It is kept, but the
                      FIR draft cannot be regenerated from it. Extracting again
                      reads the current version and replaces this information,
                      including any edits made to it.
                    </p>
                    {reExtractBlockedReason() && (
                      <p className="text-yellow-800">{reExtractBlockedReason()}</p>
                    )}
                    {actionError.extract && (
                      <p className="text-red-600" role="alert">
                        Extraction failed: {actionError.extract}
                      </p>
                    )}
                    <button
                      onClick={() => requestConfirmation("extract")}
                      disabled={reExtractBlockedReason() !== null || busyAction !== null}
                      className="btn btn-secondary text-sm disabled:opacity-50"
                    >
                      {busyAction === "extract"
                        ? "Extracting… this can take a few minutes"
                        : "Extract again from the current transcript"}
                    </button>
                  </div>
                )}
              />
            ) : canExtract ? (
              <div className="space-y-3">
                <p className="text-sm text-gray-600">
                  Information has not been extracted from this transcript yet.
                  The recording does not need to be uploaded again.
                </p>
                {actionError.extract && (
                  <p className="text-sm text-red-600" role="alert">
                    Extraction failed: {actionError.extract}
                  </p>
                )}
                <button
                  onClick={handleExtract}
                  disabled={busyAction !== null}
                  className="btn btn-primary disabled:opacity-50"
                >
                  {busyAction === "extract"
                    ? "Extracting… this can take a few minutes"
                    : actionError.extract
                      ? "Retry extraction"
                      : "Extract information"}
                </button>
              </div>
            ) : (
              <p className="text-gray-500">
                {transcript?.text
                  ? "No entities extracted"
                  : "No transcript is stored for this case, so nothing can be extracted."}
              </p>
            )}
          </div>

          {/* People and roles: loaded separately from the case, and again
              when the transcript, extraction or approval changes. Importing
              and adding a person happen only on the officer's action. */}
          <PeoplePanel
            key={`people-${caseId}`}
            caseId={caseId}
            transcript={transcript}
            entities={entities}
            language={currentCase?.language}
            caseIsFinal={caseIsFinal}
            onRefresh={refreshCase}
            onEditingChange={setPeopleDirty}
          />

          {/* Officer Input */}
          <div className="card">
            <h3 className="text-lg font-semibold text-gray-900 mb-3">
              Officer Details
            </h3>

            <div className="space-y-4">
              <div>
                <p className="block text-sm font-medium text-gray-700 mb-1">
                  Signed in as
                </p>
                <p className="text-sm text-gray-900" data-testid="acting-officer">
                  {signedInOfficer
                    ? `${signedInOfficer.name} (${signedInOfficer.badge_id})`
                    : "Not signed in"}
                </p>
                <p className="text-xs text-gray-500 mt-1">
                  Field decisions, approval, and reviews and rejections of
                  the draft are recorded under this signed-in officer.
                </p>
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">
                  Notes
                </label>
                <textarea
                  value={officerNotes}
                  onChange={(e) => setOfficerNotes(e.target.value)}
                  disabled={isApproved}
                  className="textarea h-20"
                  placeholder="Add any notes..."
                />
              </div>
            </div>
          </div>
        </div>

        {/* Right Column - FIR Draft */}
        <div className="lg:col-span-2 space-y-6">
          {/* Review warnings from the extraction: shown apart from the FIR
              fields, never applied to the draft. Absent when there are none. */}
          <ExtractionWarnings entities={entities} />

          {/* Field review and approval (C12): the only way a case is
              approved. Reloaded with the case. */}
          {transcript && (
            <FieldReviewPanel
              key={`fields-${caseId}`}
              caseId={caseId}
              transcriptId={transcript?.id ?? null}
              transcriptText={transcript?.text ?? ""}
              refreshKey={caseVersion}
              processingActive={processingActive}
              blockedReason={
                unsavedWork.filter((work) => work !== "field decision").length > 0
                  ? `Save or discard your unsaved changes first (${unsavedWork
                      .filter((work) => work !== "field decision")
                      .join(", ")}).`
                  : null
              }
              onCaseChanged={refreshCase}
              onEditingChange={setFieldsDirty}
              formatDate={formatDate}
            />
          )}

          <div className="card">
            <div className="flex items-center justify-between mb-4">
              <div>
                <h3 className="text-lg font-semibold text-gray-900">FIR Draft</h3>
                <p className="text-xs text-gray-500">
                  The template draft. It is never the approved FIR: approval
                  is made in field review.
                </p>
              </div>

              {!isApproved && firDraft && (
                <div className="flex items-center space-x-2">
                  {editingFIR ? (
                    <>
                      <button
                        onClick={handleSaveFIR}
                        className="btn btn-primary"
                      >
                        Save Changes
                      </button>
                      <button
                        onClick={() => {
                          setEditingFIR(false);
                          setSaveError(null);
                          setFirContent(firDraft?.content || "");
                        }}
                        className="btn btn-secondary"
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      onClick={() => setEditingFIR(true)}
                      className="btn btn-secondary"
                    >
                      Edit FIR
                    </button>
                  )}
                </div>
              )}
            </div>

            {showRegenerate && (
              <div
                className="mb-4 space-y-2 rounded-md border border-yellow-300 bg-yellow-50 p-3 text-sm"
              >
                {draftStale ? (
                  <p className="text-yellow-800">
                    This draft was generated from an earlier transcript version
                    (or its source is unknown). It is kept, but it cannot be
                    reviewed or approved until it is regenerated. Regenerating
                    replaces the draft text, including any edits made to it; the
                    new draft must be reviewed again.
                  </p>
                ) : (
                  <>
                    <p className="font-medium text-yellow-900" role="note">
                      {DRAFT_NOT_UPDATED_NOTE}
                    </p>
                    <p className="text-gray-700">
                      Regenerating replaces the draft text, including any edits
                      made to it. Nothing is regenerated automatically.
                    </p>
                  </>
                )}
                {!canRegenerate && (
                  <p className="text-yellow-800">
                    Extract the information again from the current transcript
                    first (Extracted Entities, on the left): the draft is
                    regenerated from it.
                  </p>
                )}
                {canRegenerate && regenerateBlocked && (
                  <p className="text-yellow-800">{regenerateBlockedReason()}</p>
                )}
                {actionError.regenerate && (
                  <p className="text-red-600" role="alert">
                    Regeneration failed: {actionError.regenerate}
                  </p>
                )}
                <button
                  onClick={() => requestConfirmation("regenerate")}
                  disabled={!canRegenerate || regenerateBlocked || busyAction !== null}
                  className="btn btn-secondary text-sm disabled:opacity-50"
                >
                  {busyAction === "regenerate" ? "Regenerating…" : "Regenerate FIR draft"}
                </button>
              </div>
            )}

            {!firDraft ? (
              <div className="h-96 flex flex-col items-center justify-center text-center space-y-3 bg-gray-50 rounded-lg p-6">
                {canGenerate ? (
                  <>
                    <p className="text-sm text-gray-600 max-w-md">
                      No FIR draft has been generated for this case yet. Check
                      the extracted information on the left, then generate the
                      draft.
                    </p>
                    {actionError.generate && (
                      <p className="text-sm text-red-600" role="alert">
                        Generation failed: {actionError.generate}
                      </p>
                    )}
                    <button
                      onClick={handleGenerate}
                      disabled={busyAction !== null}
                      className="btn btn-primary disabled:opacity-50"
                    >
                      {busyAction === "generate"
                        ? "Generating…"
                        : actionError.generate
                          ? "Retry FIR generation"
                          : "Generate FIR draft"}
                    </button>
                  </>
                ) : (
                  <p className="text-sm text-gray-500 max-w-md">
                    {canExtract
                      ? "No FIR draft yet. Extract the information from the transcript first (on the left); the draft is generated from it."
                      : "No FIR draft has been generated for this case."}
                  </p>
                )}
              </div>
            ) : editingFIR ? (
              <>
                {saveError && (
                  <p className="mb-2 text-sm text-red-600" role="alert">
                    Saving failed: {saveError} Your text is still in the editor
                    and has not been saved. You can press "Save Changes" again.
                  </p>
                )}
                <textarea
                  value={firContent}
                  onChange={(e) => setFirContent(e.target.value)}
                  className={`textarea h-96 font-mono text-sm ${
                    currentCase?.language === "hi" ? "font-hindi" : ""
                  }`}
                />
              </>
            ) : (
              <div
                className={`fir-content h-96 overflow-y-auto ${
                  currentCase?.language === "hi" ? "font-hindi" : ""
                }`}
              >
                {firDraft.content}
              </div>
            )}

            {/* Action Buttons */}
            <div className="mt-6 pt-6 border-t border-gray-200">
              {statusBlockedReason() && !caseIsFinal && (
                <p className="mb-3 text-sm text-yellow-700" role="status">
                  {statusBlockedReason()}
                </p>
              )}
              {entitiesSavedHere && firDraft && !draftStale && !caseIsFinal && (
                <div className="mb-3 rounded-md border border-yellow-300 bg-yellow-50 p-3 text-sm" role="status">
                  <p className="font-medium text-yellow-900">
                    You saved changes to the extracted information on this page. {DRAFT_NOT_UPDATED_NOTE}
                  </p>
                </div>
              )}
              {draftStale && !caseIsFinal && (
                <p className="mb-3 text-sm text-yellow-700" role="status">
                  This draft must be regenerated from the current transcript
                  before it can be reviewed or approved.
                </p>
              )}
              <div className="flex flex-wrap items-center justify-between gap-4">
                {/* Status Actions: all disabled while any panel holds
                    unsaved changes (a disabled fieldset disables its buttons) */}
                <fieldset
                  disabled={statusBlockedReason() !== null}
                  className="flex items-center space-x-3 disabled:opacity-50"
                >
                  {firDraft?.status === "DRAFT" && !draftStale && !caseIsFinal && (
                    <button
                      onClick={() => handleStatusUpdate("REVIEWED")}
                      className="btn btn-secondary"
                    >
                      Mark as Reviewed
                    </button>
                  )}

                  {firDraft?.status === "REVIEWED" && !caseIsFinal && (
                    <>
                      <button
                        onClick={() => handleStatusUpdate("DRAFT")}
                        className="btn btn-secondary text-yellow-600"
                      >
                        Return to Draft
                      </button>
                      <button
                        onClick={() => handleStatusUpdate("REJECTED")}
                        className="btn btn-danger"
                      >
                        Reject FIR
                      </button>
                      <span className="text-xs text-gray-600" data-testid="approval-moved">
                        Approve the FIR in field review.
                      </span>
                    </>
                  )}

                  {firDraft?.status === "REJECTED" && !caseIsFinal && (
                    <>
                      <button
                        onClick={() => handleStatusUpdate("DRAFT")}
                        className="btn btn-secondary text-yellow-600"
                      >
                        Return to Draft
                      </button>
                      <span className="text-red-600 font-medium flex items-center">
                        <svg
                          className="w-5 h-5 mr-2"
                          fill="currentColor"
                          viewBox="0 0 20 20"
                        >
                          <path
                            fillRule="evenodd"
                            d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z"
                            clipRule="evenodd"
                          />
                        </svg>
                        FIR Rejected - Needs Corrections
                      </span>
                    </>
                  )}

                  {isApproved && (
                    <span className="text-green-600 font-medium flex items-center">
                      <svg
                        className="w-5 h-5 mr-2"
                        fill="currentColor"
                        viewBox="0 0 20 20"
                      >
                        <path
                          fillRule="evenodd"
                          d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z"
                          clipRule="evenodd"
                        />
                      </svg>
                      FIR Approved
                    </span>
                  )}
                </fieldset>

                {/* PDF download: the approved FIR (printed from the
                    snapshot by the server) once approved, else the draft */}
                {(firDraft || caseIsFinal) && (
                <button
                  onClick={handleDownloadPDF}
                  className="btn btn-primary flex items-center"
                >
                  <svg
                    className="w-5 h-5 mr-2"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={2}
                      d="M12 10v6m0 0l-3-3m3 3l3-3m2 8H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                    />
                  </svg>
                  {caseIsFinal ? "Download approved FIR (PDF)" : "Download draft PDF"}
                </button>
                )}
              </div>
            </div>

            {/* Approval Info */}
            {/* The rejecting officer is the draft's own rejected_by, never
                the reviewer. It is kept after a rejected draft is edited or
                reviewed again, and then shown as an earlier rejection. */}
            {/* The rejection reason is the draft's own rejection_reason,
                never the general officer notes: it belongs to the latest
                rejection and is kept, as history, in the same way. */}
            {(firDraft?.reviewed_by || firDraft?.approved_by || firDraft?.rejected_by ||
              firDraft?.rejection_reason || firDraft?.status === "REJECTED") && (
              <div className="mt-4 pt-4 border-t border-gray-200 text-sm text-gray-500">
                {firDraft?.reviewed_by && (
                  <p>Reviewed by: {firDraft.reviewed_by}</p>
                )}
                {firDraft?.approved_by && (
                  <p>Approved by: {firDraft.approved_by}</p>
                )}
                {firDraft?.status === "REJECTED" ? (
                  <>
                    <p className="text-red-600">
                      Rejected by: {firDraft.rejected_by || "Not recorded"}
                    </p>
                    <p className="text-red-600 whitespace-pre-wrap">
                      Rejection reason: {firDraft.rejection_reason || "Not recorded"}
                    </p>
                  </>
                ) : (
                  (firDraft?.rejected_by || firDraft?.rejection_reason) && (
                    <>
                      {firDraft.rejected_by && (
                        <p>Previously rejected by: {firDraft.rejected_by}</p>
                      )}
                      <p className="whitespace-pre-wrap">
                        Previous rejection reason: {firDraft.rejection_reason || "Not recorded"}
                      </p>
                    </>
                  )
                )}
                {unverifiedRoles.length > 0 && (
                  <p className="mt-2 text-xs text-gray-400" data-testid="unverified-officer-labels">
                    Not verified (recorded before officer sign-in): {unverifiedRoles.join(", ")}.
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export default Review;
