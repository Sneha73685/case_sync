/**
 * Field review and approval (C12) on the case page.
 *
 * Shows the 51 IIF-I fields of the case by FIR section, each with its
 * extraction status, AI candidates and their transcript evidence, the
 * officer's own values and the current decision; lets the officer decide
 * each field; shows approval readiness; and approves the case through the
 * server's field approval, which stores the immutable FIR snapshot.
 *
 * The server is authoritative (backend/services/field_review.py): every
 * decision carries the transcript version and field revision the officer
 * saw, so a field changed meanwhile is refused (409) and reloaded, never
 * overwritten; readiness and the approval hash are the server's; nothing
 * is accepted on the officer's behalf.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  approveFields,
  getApprovalPreview,
  getFieldReview,
  recordFieldDecision,
  reextractFields,
} from "../api/api";
import {
  ACTION_LABELS,
  FIELD_STATUS_CLASSES,
  FIELD_STATUS_LABELS,
  REVIEW_REASONS,
  UNASSIGNED_REASONS,
  allFields,
  availableActions,
  buildDecision,
  distinctCandidates,
  editableText,
  findOccurrences,
  isPhoneField,
  officerOptions,
  readinessSummary,
  reasonRequired,
  typedValue,
  valueText,
} from "../utils/fieldReview";

const INPUT_TYPES = { date: "date", time: "time", datetime: "datetime-local" };

const VALUE_HINTS = {
  date: "A calendar date.",
  time: "A 24-hour time.",
  datetime: "A date and time.",
  year: "A year written YYYY.",
  date_or_year: "A year (YYYY) or a date (YYYY-MM-DD).",
  amount: "An amount in rupees (digits only).",
  phone: "A 10-digit telephone number (optionally starting with +91 or 0).",
  names: "One name per line.",
};

const CONFLICT_NOTICE =
  "This field was changed after you opened it (another decision, or a transcript correction). The fields were reloaded: check the field again before deciding. Nothing was changed.";

function StatusBadge({ status }) {
  if (!status) return <span className="badge bg-gray-100 text-gray-500">No status</span>;
  return (
    <span className={`badge ${FIELD_STATUS_CLASSES[status] ?? "bg-gray-100 text-gray-700"}`}>
      {FIELD_STATUS_LABELS[status] ?? status}
    </span>
  );
}

function Evidence({ evidence }) {
  if (!evidence) return null;
  const at = evidence.audio_time;
  return (
    <span className="block text-xs text-gray-600">
      Transcript: “<span className="font-medium text-gray-800">{evidence.quote}</span>” (characters{" "}
      {evidence.start}–{evidence.end}
      {at ? `, recording ${Number(at.start).toFixed(1)}–${Number(at.end).toFixed(1)} s` : ""})
    </span>
  );
}

function DecisionSummary({ decision, formatDate }) {
  if (!decision) return <p className="text-xs text-gray-500">No decision yet.</p>;
  const needsReview = decision.validity === "needs_review";
  return (
    <div className={`rounded border p-2 text-xs ${needsReview ? "border-yellow-300 bg-yellow-50" : "border-green-200 bg-green-50"}`}>
      <p className="text-gray-900">
        <span className="font-medium">{ACTION_LABELS[decision.action] ?? decision.action}:</span>{" "}
        {decision.value === null ? "Not stated by the informant" : valueText(decision.value)}
      </p>
      <p className="text-gray-600">
        Revision {decision.revision} by {decision.decided_by?.label ?? "an officer"},{" "}
        {formatDate(decision.decided_at)} (transcript version {decision.source_version_number ?? "?"})
      </p>
      {decision.reason && <p className="text-gray-600">Reason: {decision.reason}</p>}
      {decision.evidence && <Evidence evidence={decision.evidence} />}
      {needsReview && (
        <p className="font-medium text-yellow-800" role="note">
          Needs review: {REVIEW_REASONS[decision.review_reason] ?? decision.review_reason}
        </p>
      )}
      {decision.ai_candidates_changed && (
        <p className="text-yellow-800">The AI candidates have changed since this decision.</p>
      )}
    </div>
  );
}

/** The decision editor of one field. Nothing is sent until the officer submits. */
function DecisionEditor({ field, state, transcriptText, transcriptMatches, busy, onSubmit, onCancel, onDirty }) {
  const actions = availableActions(field);
  const [action, setAction] = useState(actions[0] ?? null);
  const ai = distinctCandidates(field);
  const officer = officerOptions(field);
  const [source, setSource] = useState(ai.length === 1 ? "candidate" : "officer");
  const [candidateId, setCandidateId] = useState(
    ai.length === 1 ? ai[0].candidate_id : null,
  );
  const [valueRaw, setValueRaw] = useState(
    editableText(field.type, field.decision?.value ?? field.candidates?.[0]?.value ?? ""),
  );
  const [reason, setReason] = useState("");
  const [phoneOwner, setPhoneOwner] = useState(false);
  const occurrences = useMemo(
    () => findOccurrences(transcriptText, field.decision?.evidence?.quote),
    [transcriptText, field.decision],
  );
  const [occurrence, setOccurrence] = useState(occurrences.length === 1 ? 0 : null);

  const candidate =
    action === "choose" || (action === "accept" && source === "candidate")
      ? field.candidates.find((c) => c.candidate_id === candidateId) ?? null
      : null;
  const needsReason = reasonRequired(field, action, { candidate, source });
  const recordsNumber =
    isPhoneField(field) &&
    action !== "not_stated" &&
    !(action === "reconfirm" && field.decision?.value === null);
  const reconfirmEvidence = action === "reconfirm" && field.decision?.evidence;
  // Evidence is picked in the transcript the page shows: it must be the one
  // the fields were assembled from (the server checks it again)
  const transcriptCurrent = !reconfirmEvidence || transcriptMatches;

  useEffect(() => {
    onDirty(true);
    return () => onDirty(false);
  }, [onDirty]);

  let blocked = null;
  if (!action) blocked = "No decision can be recorded for this field.";
  else if ((action === "choose" || (action === "accept" && source === "candidate")) && !candidate)
    blocked = "Choose the candidate first.";
  else if (action === "accept" && source === "officer" && officer.length !== 1)
    blocked = "There is no single officer value to accept.";
  else if ((action === "edit" || action === "manual") && String(valueRaw).trim() === "")
    blocked = "Enter the value.";
  else if (needsReason && !reason.trim()) blocked = "A reason is required for this decision.";
  else if (recordsNumber && !phoneOwner)
    blocked = "Confirm that the number belongs to the informant.";
  else if (reconfirmEvidence && occurrences.length === 0)
    blocked =
      "The current transcript no longer contains the evidence of this decision. Edit the field instead.";
  else if (reconfirmEvidence && occurrence === null)
    blocked = "Choose where the current transcript says it.";
  else if (!transcriptCurrent) blocked = "Reload the case first.";

  const submit = (event) => {
    event.preventDefault();
    if (blocked || busy) return;
    const choice = { reason };
    if (action === "accept") {
      choice.source = source;
      if (source === "candidate") choice.candidateId = candidateId;
    }
    if (action === "choose") choice.candidateId = candidateId;
    if (action === "edit" || action === "manual") choice.value = typedValue(field.type, valueRaw);
    if (reconfirmEvidence) choice.evidence = occurrences[occurrence];
    if (recordsNumber) choice.phoneOwnerConfirmed = true;
    onSubmit(buildDecision(state, field, action, choice));
  };

  const fieldName = `decision-${field.field_id}`;
  return (
    <form onSubmit={submit} className="mt-2 space-y-3 rounded border border-primary-200 bg-primary-50 p-3 text-sm"
          aria-label={`Decision for ${field.label}`}>
      <fieldset>
        <legend className="mb-1 font-medium text-gray-800">Decision</legend>
        <div className="flex flex-wrap gap-3">
          {actions.map((name) => (
            <label key={name} className="flex items-center gap-1">
              <input type="radio" name={`${fieldName}-action`} value={name} checked={action === name}
                     onChange={() => setAction(name)} />
              {ACTION_LABELS[name]}
            </label>
          ))}
        </div>
      </fieldset>

      {action === "accept" && (
        <fieldset className="space-y-1">
          <legend className="sr-only">Value to accept</legend>
          {ai.length === 1 && (
            <label className="flex items-start gap-2">
              <input type="radio" name={`${fieldName}-source`} checked={source === "candidate"}
                     onChange={() => { setSource("candidate"); setCandidateId(ai[0].candidate_id); }} />
              <span>
                AI value: <span className="font-medium">{valueText(ai[0].value)}</span>
                <Evidence evidence={ai[0].evidence} />
              </span>
            </label>
          )}
          {officer.length === 1 && (
            <label className="flex items-center gap-2">
              <input type="radio" name={`${fieldName}-source`} checked={source === "officer"}
                     onChange={() => { setSource("officer"); setCandidateId(null); }} />
              <span>Officer's value: <span className="font-medium">{valueText(officer[0])}</span></span>
            </label>
          )}
        </fieldset>
      )}

      {action === "choose" && (
        <fieldset className="space-y-1">
          <legend className="font-medium text-gray-800">The candidates disagree: choose one</legend>
          {ai.map((c) => (
            <label key={c.candidate_id} className="flex items-start gap-2">
              <input type="radio" name={`${fieldName}-candidate`} checked={candidateId === c.candidate_id}
                     onChange={() => setCandidateId(c.candidate_id)} />
              <span>
                <span className="font-medium">{valueText(c.value)}</span>
                <Evidence evidence={c.evidence} />
              </span>
            </label>
          ))}
        </fieldset>
      )}

      {(action === "edit" || action === "manual") && (
        <label className="block">
          <span className="font-medium text-gray-800">Value</span>
          {field.type === "names" || field.type === "text" ? (
            <textarea className="textarea h-16" value={valueRaw}
                      onChange={(e) => setValueRaw(e.target.value)} />
          ) : (
            <input className="input" type={INPUT_TYPES[field.type] ?? "text"} value={valueRaw}
                   onChange={(e) => setValueRaw(e.target.value)} />
          )}
          {VALUE_HINTS[field.type] && (
            <span className="text-xs text-gray-500">{VALUE_HINTS[field.type]}</span>
          )}
        </label>
      )}

      {reconfirmEvidence && (
        <fieldset className="space-y-1">
          <legend className="font-medium text-gray-800">
            Where the current transcript says “{field.decision.evidence.quote}”
          </legend>
          {occurrences.length === 0 && (
            <p className="text-red-700">Not found in the current transcript.</p>
          )}
          {occurrences.map((occ, index) => (
            <label key={occ.start} className="flex items-center gap-2">
              <input type="radio" name={`${fieldName}-occurrence`} checked={occurrence === index}
                     onChange={() => setOccurrence(index)} />
              <span className="text-xs text-gray-700">
                …{transcriptText.slice(Math.max(0, occ.start - 30), occ.start)}
                <mark>{occ.quote}</mark>
                {transcriptText.slice(occ.end, occ.end + 30)}… (characters {occ.start}–{occ.end})
              </span>
            </label>
          ))}
        </fieldset>
      )}

      {recordsNumber && (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={phoneOwner} onChange={(e) => setPhoneOwner(e.target.checked)} />
          The number belongs to the informant
        </label>
      )}

      <label className="block">
        <span className="font-medium text-gray-800">
          Reason {needsReason ? "(required)" : "(optional)"}
        </span>
        <textarea className="textarea h-12" value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>

      {blocked && <p className="text-xs text-yellow-800" role="status">{blocked}</p>}
      <div className="flex gap-2">
        <button type="submit" className="btn btn-primary text-sm disabled:opacity-50"
                disabled={blocked !== null || busy}>
          {busy ? "Saving…" : "Record decision"}
        </button>
        <button type="button" className="btn btn-secondary text-sm" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function FieldRow({ field, state, transcriptText, transcriptMatches, locked, editing, busy, error, notice,
                    onEdit, onCancel, onSubmit, onDirty, formatDate }) {
  const actions = availableActions(field);
  const needsReview = field.decision?.validity === "needs_review";
  const decideLabel = field.decision ? (needsReview ? "Review decision" : "Change decision") : "Decide";
  return (
    <li className="py-3" data-testid={`field-${field.field_id}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-gray-900">
            <span className="text-gray-500">{field.item}</span> {field.label}
            {field.required && <span className="ml-2 text-xs font-normal text-red-700">required</span>}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <StatusBadge status={field.status} />
            {field.decided && <span className="badge badge-approved">Decided</span>}
            {needsReview && <span className="badge badge-draft">Needs review</span>}
          </div>
        </div>
        {!locked && !editing && actions.length > 0 && (
          <button type="button" className="btn btn-secondary text-xs" onClick={onEdit}
                  aria-label={`${decideLabel}: ${field.label}`}>
            {decideLabel}
          </button>
        )}
      </div>

      {(field.candidates.length > 0 || field.officer_values.length > 0 || field.warnings.length > 0) && (
        <ul className="mt-2 space-y-1 text-sm">
          {field.candidates.map((c) => (
            <li key={c.candidate_id}>
              <span className="text-gray-500">{c.origin === "ai_inferred" ? "AI inferred" : "AI candidate"}:</span>{" "}
              <span className="font-medium">{valueText(c.value)}</span>
              {c.warnings.length > 0 && (
                <span className="ml-1 text-xs text-yellow-800">({c.warnings.join(", ")})</span>
              )}
              <Evidence evidence={c.evidence} />
            </li>
          ))}
          {field.officer_values.map((entry, index) => (
            <li key={`officer-${index}`}>
              <span className="text-gray-500">Officer's value:</span>{" "}
              <span className="font-medium">{valueText(entry.value)}</span>
            </li>
          ))}
          {field.warnings.length > 0 && (
            <li className="text-xs text-yellow-800">Warnings: {field.warnings.join(", ")}</li>
          )}
        </ul>
      )}

      <div className="mt-2">
        <DecisionSummary decision={field.decision} formatDate={formatDate} />
      </div>
      {notice && <p className="mt-1 text-xs text-yellow-800" role="alert">{notice}</p>}
      {error && <p className="mt-1 text-xs text-red-600" role="alert">{error}</p>}
      {editing && (
        <DecisionEditor field={field} state={state} transcriptText={transcriptText}
                        transcriptMatches={transcriptMatches} busy={busy}
                        onSubmit={onSubmit} onCancel={onCancel} onDirty={onDirty} />
      )}
    </li>
  );
}

function ApprovalDialog({ preview, state, busy, error, onConfirm, onCancel }) {
  const [confirmed, setConfirmed] = useState(false);
  const fields = allFields(state).filter((field) => field.decided || field.required);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-50"
         role="alertdialog" aria-modal="true" aria-labelledby="approve-title">
      <div className="mx-4 flex max-h-[90vh] w-full max-w-2xl flex-col rounded-lg bg-white p-6 shadow-xl">
        <h2 id="approve-title" className="mb-2 text-lg font-semibold text-gray-900">
          Approve the FIR as reviewed
        </h2>
        <div className="space-y-1 text-sm text-gray-700">
          <p>
            Approval stores these field values as the case's immutable FIR snapshot. The case can no
            longer be changed afterwards, and the approved PDF is printed from the snapshot.
          </p>
          <p>
            Transcript version {preview.transcript_version}, extractor {preview.extractor_version},
            catalogue {preview.catalogue_version}; {preview.decisions.length} field decision(s);{" "}
            {preview.people.length} person(s).
          </p>
          <p className="break-all text-xs text-gray-500" data-testid="approval-hash">
            Content SHA-256 (from the server): {preview.content_sha256}
          </p>
        </div>
        <ul className="my-3 flex-1 divide-y overflow-y-auto rounded border text-sm" aria-label="Values to approve">
          {fields.map((field) => (
            <li key={field.field_id} className="flex justify-between gap-4 px-3 py-1">
              <span className="text-gray-600">{field.item} {field.label}</span>
              <span className="text-right font-medium text-gray-900">
                {!field.decided ? "Not decided" : field.decision.value === null
                  ? "Not stated by the informant" : valueText(field.decision.value)}
              </span>
            </li>
          ))}
        </ul>
        <label className="flex items-start gap-2 text-sm text-gray-800">
          <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
          I have reviewed every value above against the statement, and I approve this FIR.
        </label>
        {error && <p className="mt-2 text-sm text-red-600" role="alert">{error}</p>}
        <div className="mt-4 flex justify-end gap-3">
          <button type="button" className="btn btn-success disabled:opacity-50"
                  disabled={!confirmed || busy} onClick={onConfirm}>
            {busy ? "Approving…" : "Approve FIR"}
          </button>
          <button type="button" autoFocus className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

function ReextractDialog({ onConfirm, onCancel }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-50"
         role="alertdialog" aria-modal="true" aria-labelledby="reextract-title">
      <div className="mx-4 max-w-md rounded-lg bg-white p-6 shadow-xl">
        <h2 id="reextract-title" className="mb-2 text-lg font-semibold text-gray-900">
          Extract the fields again?
        </h2>
        <ul className="mb-5 list-disc space-y-1 pl-5 text-sm text-gray-600">
          <li>The information is extracted again from the current transcript version.</li>
          <li>Every decision already recorded is kept, with its history.</li>
          <li>The AI candidates may change: decisions resting on an earlier transcript version are
            marked as needing review, and fields may need a new decision.</li>
          <li>The re-extraction is recorded in the audit trail.</li>
        </ul>
        <div className="flex justify-end gap-3">
          <button type="button" className="btn btn-secondary text-red-600" onClick={onConfirm}>
            Extract again
          </button>
          <button type="button" autoFocus className="btn btn-primary" onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

export default function FieldReviewPanel({
  caseId, transcriptId = null, transcriptText, refreshKey, processingActive, blockedReason, onCaseChanged,
  onEditingChange, formatDate,
}) {
  const [state, setState] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [editing, setEditing] = useState(null); // field_id
  const [busyField, setBusyField] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [fieldNotices, setFieldNotices] = useState({});
  const [onlyPending, setOnlyPending] = useState(false);
  const [confirmReextract, setConfirmReextract] = useState(false);
  const [reextracting, setReextracting] = useState(false);
  const [panelMessage, setPanelMessage] = useState(null);
  const [preview, setPreview] = useState(null);
  const [approving, setApproving] = useState(false);
  const [approvalError, setApprovalError] = useState(null);
  const [approvalBlock, setApprovalBlock] = useState(null);
  const [result, setResult] = useState(null);
  const dirtyRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const next = await getFieldReview(caseId);
      setState(next);
      setLoadError(null);
      return next;
    } catch (error) {
      setLoadError(error.message);
      return null;
    }
  }, [caseId]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const setDirty = useCallback((dirty) => {
    dirtyRef.current = dirty;
    onEditingChange?.(dirty);
  }, [onEditingChange]);

  const summary = readinessSummary(state);
  const locked = !!state?.approved;
  const interactionBlocked = processingActive ? "The recording is still being processed." : blockedReason;

  const submitDecision = async (body) => {
    const fieldId = body.field_id;
    setBusyField(fieldId);
    setFieldErrors((all) => ({ ...all, [fieldId]: null }));
    setFieldNotices((all) => ({ ...all, [fieldId]: null }));
    try {
      await recordFieldDecision(caseId, body);
      setEditing(null);
      setDirty(false);
      await load();
    } catch (error) {
      if (error.status === 409) {
        // Never retried or overwritten: the officer sees the field as it now is
        setEditing(null);
        setDirty(false);
        await load();
        setFieldNotices((all) => ({ ...all, [fieldId]: `${CONFLICT_NOTICE} (${error.message})` }));
      } else {
        setFieldErrors((all) => ({ ...all, [fieldId]: error.message }));
      }
    } finally {
      setBusyField(null);
    }
  };

  const runReextract = async () => {
    setConfirmReextract(false);
    setReextracting(true);
    setPanelMessage(null);
    try {
      await reextractFields(caseId);
      await load();
      await onCaseChanged?.();
      setPanelMessage({ kind: "info", text: "Extracted again from the current transcript. Check the fields marked as needing a decision or review." });
    } catch (error) {
      await load();
      setPanelMessage({ kind: "error", text: `Extraction failed: ${error.message}` });
    } finally {
      setReextracting(false);
    }
  };

  const openApproval = async () => {
    setApprovalError(null);
    setApprovalBlock(null);
    try {
      const next = await getApprovalPreview(caseId);
      if (!next.ready || !next.content_sha256) {
        setApprovalBlock(next);
        await load();
        return;
      }
      setPreview(next);
    } catch (error) {
      setApprovalError(error.message);
    }
  };

  const confirmApproval = async () => {
    setApproving(true);
    setApprovalError(null);
    try {
      // The hash is exactly the one the server previewed: never computed here
      const approved = await approveFields(caseId, preview.content_sha256);
      setPreview(null);
      setResult(approved);
      await load();
      await onCaseChanged?.();
    } catch (error) {
      if (error.status === 409 || error.status === 422 || error.status === 400) {
        setPreview(null);
        await load();
        setApprovalBlock(error.detail ?? null);
      }
      setApprovalError(error.message);
    } finally {
      setApproving(false);
    }
  };

  if (!state) {
    return (
      <div className="card" aria-labelledby="field-review-title">
        <h3 id="field-review-title" className="text-lg font-semibold text-gray-900">Field review</h3>
        {loadError ? (
          <p className="mt-2 text-sm text-red-600" role="alert">Fields could not be loaded: {loadError}</p>
        ) : (
          <p className="mt-2 text-sm text-gray-500">Loading fields…</p>
        )}
      </div>
    );
  }

  const usable = state.state === "ok";
  // The transcript the page shows is the one the fields were assembled from
  const transcriptMatches = transcriptId === null || String(transcriptId) === String(state.transcript_id);
  const canReextract = !locked && !processingActive && state.transcript_id != null && !dirtyRef.current;

  return (
    <section className="card" aria-labelledby="field-review-title">
      {confirmReextract && (
        <ReextractDialog onConfirm={runReextract} onCancel={() => setConfirmReextract(false)} />
      )}
      {preview && (
        <ApprovalDialog preview={preview} state={state} busy={approving} error={approvalError}
                        onConfirm={confirmApproval} onCancel={() => { setPreview(null); setApprovalError(null); }} />
      )}

      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 id="field-review-title" className="text-lg font-semibold text-gray-900">
            Field review and approval
          </h3>
          <p className="text-xs text-gray-500">
            {state.transcript_version ? `Transcript version ${state.transcript_version}` : "No transcript"}
            {state.extractor_version ? ` · extractor ${state.extractor_version}` : ""} · {state.catalogue_version}
          </p>
        </div>
        {canReextract && (
          <button type="button" className="btn btn-secondary text-sm disabled:opacity-50"
                  disabled={reextracting || interactionBlocked != null}
                  onClick={() => setConfirmReextract(true)}>
            {reextracting ? "Extracting…" : "Extract fields again"}
          </button>
        )}
      </div>

      {panelMessage && (
        <p className={`mb-3 text-sm ${panelMessage.kind === "error" ? "text-red-600" : "text-gray-700"}`}
           role={panelMessage.kind === "error" ? "alert" : "status"}>
          {panelMessage.text}
        </p>
      )}

      {locked ? (
        <div className="mb-4 rounded-md border border-green-300 bg-green-50 p-3 text-sm" data-testid="approved-summary">
          <p className="font-medium text-green-900">
            Approved. The FIR is stored as an immutable snapshot and can no longer be changed.
          </p>
          {state.snapshot ? (
            <>
              <p className="text-gray-700">Snapshot: <span className="font-mono">{state.snapshot.id}</span></p>
              <p className="break-all text-gray-700">
                Content SHA-256: <span className="font-mono">{state.snapshot.content_sha256}</span>
              </p>
              <p className="text-gray-700">
                Approved by {state.snapshot.approved_by?.label ?? "an officer"} on{" "}
                {formatDate(state.snapshot.approved_at)}
              </p>
            </>
          ) : (
            <p className="text-yellow-800">
              This case was approved before field approval existed and has no snapshot: no approved
              PDF can be produced for it.
            </p>
          )}
        </div>
      ) : (
        <div className="mb-4 rounded-md border border-gray-200 bg-gray-50 p-3 text-sm" data-testid="readiness">
          <p className="font-medium text-gray-900">
            Required fields decided: {summary.decidedRequiredCount} of {summary.requiredCount}
            <span className="font-normal text-gray-600"> · fields decided in total: {summary.decidedCount} of 51</span>
          </p>
          {summary.ready ? (
            <p className="text-green-800">Every required field is decided. The FIR can be approved.</p>
          ) : (
            <>
              <p className="mt-1 text-gray-800">Approval is blocked:</p>
              <ul className="list-disc pl-5 text-gray-700">
                {summary.reasons.map((reason) => <li key={reason}>{reason}</li>)}
              </ul>
            </>
          )}
          {summary.missing.length > 0 && (
            <p className="mt-1 text-gray-700">
              Missing: {summary.missing.map((entry) => entry.label).join(", ")}
            </p>
          )}
          {summary.conflicts.length > 0 && (
            <p className="mt-1 text-red-700">
              Unresolved conflicts: {summary.conflicts.map((field) => field.label).join(", ")}
            </p>
          )}
          {summary.needsReview.length > 0 && (
            <p className="mt-1 text-yellow-800">
              Needs review: {summary.needsReview.map((entry) => entry.label).join(", ")}
            </p>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button type="button" className="btn btn-success disabled:opacity-50"
                    disabled={!summary.ready || interactionBlocked != null || editing !== null}
                    onClick={openApproval}>
              Review and approve…
            </button>
            {editing !== null && <span className="text-xs text-gray-600">Finish or cancel the open decision first.</span>}
            {interactionBlocked && <span className="text-xs text-yellow-800">{interactionBlocked}</span>}
          </div>
          {approvalError && !preview && <p className="mt-2 text-red-600" role="alert">{approvalError}</p>}
          {approvalBlock?.blocked_by && (
            <p className="mt-2 text-yellow-800" role="alert">
              The server refused approval:{" "}
              {approvalBlock.blocked_by.map((code) => summaryReason(code)).join(" ")}
            </p>
          )}
        </div>
      )}

      {result && (
        <div className="mb-4 rounded-md border border-green-300 bg-green-50 p-3 text-sm" role="status">
          FIR approved. Snapshot <span className="font-mono">{result.snapshot_id}</span> stored by{" "}
          {result.approved_by?.label}.
        </div>
      )}

      {!usable ? (
        <div className="rounded-md border border-yellow-300 bg-yellow-50 p-3 text-sm text-yellow-900" role="status">
          {state.message ?? summaryReason(state.state)}
          {!state.transcript_id && " There is no transcript yet."}
        </div>
      ) : (
        <>
          {!transcriptMatches && (
            <p className="mb-2 text-sm text-yellow-800">Reload the case: the transcript shown is not the current one.</p>
          )}
          {!locked && (
            <label className="mb-2 flex items-center gap-2 text-sm text-gray-700">
              <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)} />
              Show only required fields without a valid decision
            </label>
          )}
          {state.sections.map((section) => {
            const shown = onlyPending
              ? section.fields.filter((field) => field.required && !field.decided)
              : section.fields;
            if (shown.length === 0) return null;
            const pending = section.fields.filter((field) => field.required && !field.decided).length;
            return (
              <details key={section.section} open className="border-t border-gray-200 py-2">
                <summary className="cursor-pointer text-sm font-semibold text-gray-800">
                  {section.section}. {section.title}
                  {pending > 0 && <span className="ml-2 text-xs font-normal text-red-700">{pending} to decide</span>}
                </summary>
                <ul className="divide-y divide-gray-100">
                  {shown.map((field) => (
                    <FieldRow key={field.field_id} field={field} state={state} transcriptText={transcriptText}
                              transcriptMatches={transcriptMatches}
                              locked={locked || interactionBlocked != null}
                              editing={editing === field.field_id} busy={busyField === field.field_id}
                              error={fieldErrors[field.field_id]} notice={fieldNotices[field.field_id]}
                              onEdit={() => { setEditing(field.field_id); setFieldErrors((all) => ({ ...all, [field.field_id]: null })); }}
                              onCancel={() => { setEditing(null); setDirty(false); }}
                              onSubmit={submitDecision} onDirty={setDirty} formatDate={formatDate} />
                  ))}
                </ul>
              </details>
            );
          })}
          {state.unassigned_mentions.length > 0 && (
            <div className="mt-3 border-t border-gray-200 pt-3 text-sm" data-testid="unassigned">
              <p className="font-semibold text-gray-800">Mentions not assigned to a field</p>
              <p className="text-xs text-gray-500">Found in the transcript but not used as a candidate. Decide the fields yourself if they matter.</p>
              <ul className="mt-1 list-disc pl-5 text-gray-700">
                {state.unassigned_mentions.map((mention, index) => (
                  <li key={index}>
                    {mention.word ?? "—"} <span className="text-xs text-gray-500">({mention.entity_group ?? "?"}: {UNASSIGNED_REASONS[mention.reason] ?? mention.reason})</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function summaryReason(code) {
  return readinessSummary({ approval: { blocked_by: [code], undecided: [], needs_review: [] } }).reasons[0];
}
