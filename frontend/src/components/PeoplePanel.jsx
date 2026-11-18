/**
 * People Panel
 *
 * Shows the people of a case as the server stores them: where each person
 * came from, the roles an officer assigned, and whether an officer
 * confirmed the person against a transcript version.
 *
 * Rules:
 * - The server's answer is authoritative. Extraction staleness (is_stale)
 *   and confirmation currency (is_confirmation_current) are shown exactly as
 *   reported, on separate lines: they are different things. Nothing here
 *   works them out again.
 * - "AI-extracted" is shown only for origin EXTRACTED; extraction staleness
 *   is never shown for people an officer added.
 * - A confirmation is an officer's statement that the person was checked
 *   against a transcript version. It is not identity verification and not a
 *   legal determination; its label is free text as typed.
 * - Changes are made only on the officer's explicit action: importing the
 *   AI-extracted names (the server reads its own stored extraction; nothing
 *   is sent), adding a person by name, assigning or removing a role (saved
 *   at once), renaming a person an officer added (extracted names never
 *   change), confirming a person against the transcript version shown (only
 *   an optional, unverified label is sent; the server picks the version and
 *   time), and removing a person (asked first). Only confirming confirms
 *   anyone; a role is not a confirmation.
 *   What is shown after a change is the server's list, never a guess. A
 *   request without an answer is never sent again automatically.
 */

import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  addPerson,
  assignPersonRole,
  confirmPerson,
  deletePerson,
  getPeople,
  importExtractedPeople,
  removePersonRole,
  renamePerson,
} from "../api/api";

// The backend's fixed role order (PersonRoleEnum in backend/schemas/schemas.py)
export const ROLE_LABELS = Object.freeze([
  ["COMPLAINANT", "Complainant"],
  ["VICTIM", "Victim"],
  ["ACCUSED", "Accused"],
  ["SUSPECT", "Suspect"],
  ["WITNESS", "Witness"],
  ["OTHER", "Other"],
]);

export const EMPTY_MESSAGE =
  "No people yet. Import them from the extracted information, or add a person.";

export const FIR_SEPARATION_NOTE =
  "People, assigned roles and confirmations are recorded for this case but are not currently used to generate the FIR draft.";

export const CONFIRMATION_NOTE =
  "A confirmation records an officer's statement that the person was checked against a " +
  "transcript version. It does not verify anyone's identity and is not a legal determination.";

const ROLE_INDEX = Object.fromEntries(ROLE_LABELS.map(([role], index) => [role, index]));
const ROLE_NAME = Object.fromEntries(ROLE_LABELS);

/** Roles in the backend's order, as readable labels. Unknown values are kept, last, as sent. */
export function roleLabels(roles) {
  const list = Array.isArray(roles) ? roles.filter((role) => typeof role === "string") : [];
  return [...list]
    .sort((a, b) => (ROLE_INDEX[a] ?? ROLE_LABELS.length) - (ROLE_INDEX[b] ?? ROLE_LABELS.length))
    .map((role) => ROLE_NAME[role] ?? role);
}

const UTC_STAMP =
  /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;

/**
 * A server timestamp shown in UTC. The backend stores UTC without an offset
 * ("2026-11-18T10:00:00"); such a value is read as UTC, never as local
 * time. Returns null for anything that is not a timestamp.
 */
export function formatUtcTimestamp(value) {
  if (typeof value !== "string") return null;
  const match = UTC_STAMP.exec(value.trim());
  if (!match) return null;
  const [, year, month, day, hour, minute, second = "0", offset] = match;
  const time = offset
    ? Date.parse(value.trim())
    : Date.UTC(Number(year), Number(month) - 1, Number(day), Number(hour), Number(minute), Number(second));
  if (!Number.isFinite(time)) return null;
  return new Date(time).toLocaleString("en-IN", {
    timeZone: "UTC",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

// "version N" only when the referenced version is the one shown on the page
const versionOf = (transcriptId, transcript) =>
  transcriptId != null && transcript?.id != null && transcriptId === transcript.id &&
  transcript.version_number != null
    ? ` (version ${transcript.version_number})`
    : "";

function OriginLine({ person, transcript }) {
  if (person.origin === "OFFICER_ADDED") {
    return <p>Added by an officer.</p>;
  }
  if (person.origin === "EXTRACTED") {
    return person.is_stale === false ? (
      <p>
        AI-extracted from the current transcript version
        {versionOf(person.extracted_from_transcript_id, transcript)}.
      </p>
    ) : (
      <p className="text-yellow-800">
        AI-extracted from an earlier transcript version — not the current version.
      </p>
    );
  }
  return <p>Origin not recorded.</p>;
}

function ConfirmationLine({ person, transcript, textClass }) {
  if (person.confirmed_against_transcript_id == null) {
    return <p>Not confirmed by an officer.</p>;
  }
  const stamp = formatUtcTimestamp(person.confirmed_at);
  return (
    <div className="space-y-0.5">
      {person.is_confirmation_current === true ? (
        <p>
          Confirmed against the current transcript version
          {versionOf(person.confirmed_against_transcript_id, transcript)}.
        </p>
      ) : (
        <p className="text-yellow-800">
          Confirmed against an earlier transcript version — no longer current.
        </p>
      )}
      {stamp && <p>Recorded {stamp} (UTC, server time).</p>}
      <p>
        {person.confirmed_by_label ? (
          <>
            Label: <span className={`font-medium ${textClass}`}>{person.confirmed_by_label}</span>{" "}
            (as typed — identity not verified)
          </>
        ) : (
          "No label was given (identity not verified)."
        )}
      </p>
    </div>
  );
}

function RoleControls({ person, busyRole, pausedReason, onToggleRole, feedback, textClass }) {
  const held = new Set(Array.isArray(person.roles) ? person.roles : []);
  const busy = busyRole !== undefined;
  return (
    <fieldset disabled={busy || pausedReason !== null} className="mt-1 rounded-md border border-gray-200 p-2">
      <legend className={`px-1 text-xs font-medium text-gray-700 ${textClass}`}>
        Assign or remove roles for {person.name}
      </legend>
      <p className="mb-1 text-xs text-gray-600">
        Each change is saved immediately. A role does not confirm the person or verify their identity.
      </p>
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        {ROLE_LABELS.map(([role, label]) => (
          <label key={role} className="inline-flex items-center gap-1 text-xs text-gray-800">
            <input
              type="checkbox"
              checked={held.has(role)}
              onChange={(e) => onToggleRole(person, role, e.target.checked)}
            />
            <span>{label}</span>
            <span className="sr-only"> ({person.name})</span>
          </label>
        ))}
      </div>
      {busy && (
        <p className="mt-1 text-xs text-gray-600" role="status">
          Saving the role {ROLE_NAME[busyRole] ?? busyRole}…
        </p>
      )}
      {!busy && pausedReason && <p className="mt-1 text-xs text-yellow-800">{pausedReason}</p>}
      {feedback && (
        <p
          className={`mt-1 text-xs ${feedback.kind === "alert" ? "text-red-600" : "text-green-800"}`}
          role={feedback.kind === "alert" ? "alert" : "status"}
        >
          {feedback.text}
        </p>
      )}
    </fieldset>
  );
}

export const RENAME_CONFIRMED_WARNING = "Renaming this person will remove their existing confirmation.";

function RenameForm({ person, edit, caseIsFinal, listError, textClass, onChange, onSave, onDiscard }) {
  const headingId = useId();
  const trimmed = edit.text.trim();
  const problem = nameProblem(edit.text);
  const unchanged = trimmed === person.name;
  const blocked = edit.saving
    ? "Saving…"
    : edit.pending
      ? listError
        ? "The name was changed, but the list could not be reloaded to show it. Load the list of people again."
        : "Waiting for the list of people to show the new name…"
      : trimmed !== "" && problem
        ? problem
        : unchanged
          ? "The name is unchanged. Nothing will be sent."
          : problem;
  return (
    <div role="group" aria-labelledby={headingId} className="mt-2 space-y-2 rounded-md border border-gray-300 p-2">
      <p id={headingId} className="text-xs font-medium text-gray-700">
        Rename {person.name}
      </p>
      {person.confirmed_against_transcript_id != null && (
        <p className="text-xs font-medium text-orange-800" role="note">
          {RENAME_CONFIRMED_WARNING}
        </p>
      )}
      <p className="text-xs text-gray-600">
        Changing the name removes any confirmation of this person. Roles are kept.
      </p>
      {person.name !== edit.startName && !edit.pending && (
        <p className="text-xs text-orange-700" role="status">
          The stored name changed to “{person.name}” while you were editing. Your text is kept.
        </p>
      )}
      <label className="block text-xs">
        <span className="mb-1 block font-medium text-gray-700">New name for {person.name}</span>
        <input
          type="text"
          value={edit.text}
          onChange={(e) => onChange(person.id, e.target.value)}
          // Only the button saves: Enter does nothing
          onKeyDown={(e) => {
            if (e.key === "Enter") e.preventDefault();
          }}
          readOnly={caseIsFinal || edit.saving || edit.pending !== null}
          aria-invalid={edit.error?.field ? true : undefined}
          className={`input text-sm ${textClass}`}
          autoComplete="off"
        />
      </label>
      {blocked && !caseIsFinal && <p className="text-xs text-gray-700">{blocked}</p>}
      {edit.error && (
        <p className="text-xs text-red-600" role="alert">
          {edit.error.message}
        </p>
      )}
      {caseIsFinal && (
        <p className="text-xs text-red-600" role="alert">
          This case is approved. The name was not changed.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {!caseIsFinal && (
          <button
            type="button"
            onClick={() => onSave(person)}
            disabled={blocked !== null}
            className="btn btn-primary text-xs disabled:opacity-50"
          >
            {edit.saving ? "Saving…" : "Save name"}
          </button>
        )}
        <button
          type="button"
          onClick={() => onDiscard(person.id)}
          disabled={edit.saving}
          className="btn btn-secondary text-xs disabled:opacity-50"
        >
          {caseIsFinal ? "Discard this name" : "Cancel"}
        </button>
      </div>
    </div>
  );
}

const versionText = (transcript) =>
  transcript?.version_number != null
    ? `transcript version ${transcript.version_number}`
    : "the current transcript version";

export const attestationText = (transcript) =>
  `I have checked this person against ${versionText(transcript)} (the version shown above). This ` +
  "records your statement; it does not verify identity and is not a legal determination.";

function ConfirmForm({
  person, transcript, state, caseIsFinal, blockedReason, listError, textClass,
  onChange, onSubmit, onDiscard, onAcknowledge,
}) {
  const headingId = useId();
  const reconfirm = person.confirmed_against_transcript_id != null;
  const problem = labelProblem(state.label);
  const version = transcript?.version_number;
  const blocked = state.saving
    ? "Saving…"
    : state.pending
      ? listError
        ? "The confirmation was sent, but the list could not be reloaded to show it. Load the list of people again."
        : "Waiting for the list of people to show the confirmation…"
      : state.needsCheck
        ? "Check the transcript and the list shown above, then choose the button below to continue."
        : blockedReason || problem;
  return (
    <div role="group" aria-labelledby={headingId} className="mt-2 space-y-2 rounded-md border border-gray-300 p-2">
      <p id={headingId} className="text-xs font-medium text-gray-700">
        {reconfirm ? `Re-confirm ${person.name}` : `Confirm ${person.name}`}
      </p>
      {reconfirm && (
        <p className="text-xs text-orange-800">
          This person was confirmed against an earlier transcript version. Re-confirming replaces that
          earlier confirmation record with one against {versionText(transcript)}.
        </p>
      )}
      {person.origin === "EXTRACTED" && person.is_stale !== false && (
        <p className="text-xs text-yellow-800">
          This person was AI-extracted from an earlier transcript version. Confirming records your
          statement against the current version; it does not make the extraction current.
        </p>
      )}
      <p className="text-xs text-gray-800">{attestationText(transcript)}</p>
      <label className="block text-xs">
        <span className="mb-1 block font-medium text-gray-700">Your name or label (not verified)</span>
        <input
          type="text"
          value={state.label}
          onChange={(e) => onChange(person.id, e.target.value)}
          // Only the button confirms: Enter does nothing
          onKeyDown={(e) => {
            if (e.key === "Enter") e.preventDefault();
          }}
          readOnly={caseIsFinal || state.saving || state.pending !== null}
          aria-invalid={state.error?.field ? true : undefined}
          className={`input text-sm ${textClass}`}
          autoComplete="off"
        />
      </label>
      {blocked && !caseIsFinal && <p className="text-xs text-gray-700">{blocked}</p>}
      {state.error && (
        <p className="text-xs text-red-600" role="alert">
          {state.error.message}
        </p>
      )}
      {caseIsFinal && (
        <p className="text-xs text-red-600" role="alert">
          This case is approved. Nothing was confirmed.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {!caseIsFinal && state.needsCheck && (
          <button type="button" onClick={() => onAcknowledge(person.id)} className="btn btn-secondary text-xs">
            {state.needsCheck === "transcript"
              ? "I have checked the transcript shown above"
              : "I have checked the list"}
          </button>
        )}
        {!caseIsFinal && (
          <button
            type="button"
            onClick={() => onSubmit(person)}
            disabled={blocked !== null}
            className="btn btn-primary text-xs disabled:opacity-50"
          >
            {state.saving
              ? "Saving…"
              : `${reconfirm ? "Re-confirm" : "Confirm"} against ${version != null ? `version ${version}` : "the current version"}`}
          </button>
        )}
        <button
          type="button"
          onClick={() => onDiscard(person.id)}
          disabled={state.saving}
          className="btn btn-secondary text-xs disabled:opacity-50"
        >
          {caseIsFinal ? "Discard this label" : "Cancel"}
        </button>
      </div>
    </div>
  );
}

// Asks before removing a person. Same structure as the page's other
// confirmation dialogs; Cancel is the default (focused) choice.
function DeleteDialog({ person, onConfirm, onCancel }) {
  const titleId = useId();
  const messageId = useId();
  return (
    <div
      className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={messageId}
      onKeyDown={(e) => {
        if (e.key === "Escape") onCancel();
      }}
    >
      <div className="bg-white p-6 rounded-lg shadow-xl max-w-md mx-4">
        <h2 id={titleId} className="text-lg font-semibold text-gray-900 mb-2">
          Remove {person.name}?
        </h2>
        <div id={messageId} className="mb-5 space-y-2 text-sm text-gray-600">
          <p>
            This permanently removes the person record of {person.name}, all roles assigned to this
            person, and any confirmation record. This cannot be undone. The transcript and the extracted
            information are not changed.
          </p>
          {person.origin === "EXTRACTED" && (
            <p>Deleting this person may prevent them from being imported again from the same extraction.</p>
          )}
        </div>
        <div className="flex justify-end space-x-3">
          <button type="button" onClick={onConfirm} className="btn btn-secondary text-red-600">
            Delete
          </button>
          <button type="button" autoFocus onClick={onCancel} className="btn btn-primary">
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

function PersonRow({ person, transcript, textClass, caseIsFinal, controls }) {
  const labels = roleLabels(person.roles);
  const { busyRole, rolesPaused, roleFeedback, onToggleRole, edit, notice, listError } = controls;
  const deleting = controls.deleting;
  const confirmReasonId = useId();
  return (
    <li className="rounded-md border border-gray-200 p-3">
      <h4 className={`text-sm font-semibold text-gray-900 ${textClass}`}>{person.name}</h4>
      <div className="mt-1 space-y-1 text-xs text-gray-700">
        <OriginLine person={person} transcript={transcript} />
        <div className="flex flex-wrap items-center gap-1">
          <span>Roles:</span>
          {labels.length === 0 ? (
            <span className="italic text-gray-500">No role assigned</span>
          ) : (
            <ul className="flex flex-wrap gap-1" aria-label={`Roles of ${person.name}`}>
              {labels.map((label) => (
                <li key={label} className="rounded-md bg-gray-100 px-2 py-0.5 text-gray-800">
                  {label}
                </li>
              ))}
            </ul>
          )}
        </div>
        <ConfirmationLine person={person} transcript={transcript} textClass={textClass} />
        {controls.confirmNotice && (
          <p className="text-xs text-green-800" role="status">
            {controls.confirmNotice}
          </p>
        )}
        {controls.confirm ? (
          <ConfirmForm
            person={person}
            transcript={transcript}
            state={controls.confirm}
            caseIsFinal={caseIsFinal}
            blockedReason={controls.confirmReason}
            listError={listError}
            textClass={textClass}
            onChange={controls.onLabelChange}
            onSubmit={controls.onSubmitConfirm}
            onDiscard={controls.onDiscardConfirm}
            onAcknowledge={controls.onAcknowledgeConfirm}
          />
        ) : (
          !caseIsFinal &&
          person.is_confirmation_current !== true && (
            <div className="space-y-0.5">
              <button
                type="button"
                onClick={() => controls.onStartConfirm(person)}
                disabled={controls.confirmReason !== null || deleting}
                aria-describedby={controls.confirmReason ? confirmReasonId : undefined}
                className="text-xs text-primary-600 hover:text-primary-800 disabled:opacity-50"
              >
                {person.confirmed_against_transcript_id != null
                  ? `Re-confirm ${person.name} against the current transcript`
                  : `Confirm ${person.name}`}
              </button>
              {controls.confirmReason && (
                <p id={confirmReasonId} className="text-xs text-yellow-800">
                  {controls.confirmReason}
                </p>
              )}
            </div>
          )
        )}
        {!caseIsFinal && (
          <RoleControls
            person={person}
            busyRole={deleting ? "" : busyRole}
            pausedReason={rolesPaused}
            onToggleRole={onToggleRole}
            feedback={roleFeedback}
            textClass={textClass}
          />
        )}
        {notice && (
          <p className="text-xs text-green-800" role="status">
            {notice}
          </p>
        )}
        {edit ? (
          <RenameForm
            person={person}
            edit={edit}
            caseIsFinal={caseIsFinal}
            listError={listError}
            textClass={textClass}
            onChange={controls.onRenameChange}
            onSave={controls.onSaveRename}
            onDiscard={controls.onDiscardRename}
          />
        ) : (
          !caseIsFinal &&
          (person.origin === "OFFICER_ADDED" ? (
            <button
              type="button"
              onClick={() => controls.onStartRename(person)}
              className="text-xs text-primary-600 hover:text-primary-800"
            >
              Rename {person.name}
            </button>
          ) : (
            <p className="text-xs text-gray-500">
              The name of an AI-extracted person cannot be changed. To use another name, add the
              person under that name.
            </p>
          ))
        )}
        {!caseIsFinal && (
          <div>
            <button
              type="button"
              ref={(element) => controls.registerRemoveButton(person.id, element)}
              onClick={() => controls.onRequestDelete(person)}
              disabled={controls.deleteBlocked}
              className="text-xs text-red-700 underline hover:text-red-900 disabled:opacity-50"
            >
              {deleting ? "Removing…" : "Remove person"}
              <span className="sr-only"> ({person.name})</span>
            </button>
          </div>
        )}
      </div>
    </li>
  );
}

// Backend limit (PERSON_NAME_MAX_LENGTH in backend/schemas/schemas.py)
export const NAME_MAX_LENGTH = 255;

/**
 * Why a typed name would be refused, by the backend's own rules (trimmed;
 * not blank; no control characters; at most 255 characters), or null. The
 * backend checks again; this only saves a refused request.
 */
export function nameProblem(value) {
  const trimmed = typeof value === "string" ? value.trim() : "";
  if (trimmed === "") return "Enter a name.";
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return "The name must not contain control characters.";
  // Characters as the backend counts them (code points, not UTF-16 units)
  if ([...trimmed].length > NAME_MAX_LENGTH) {
    return `The name must be at most ${NAME_MAX_LENGTH} characters.`;
  }
  return null;
}

/**
 * Why importing is not possible now, or null. The backend decides what is
 * imported and refuses out-of-date information itself; this only explains
 * why the button is not offered.
 */
export function importBlockedReason({ caseIsFinal, transcript, entities, listReady, mismatch }) {
  if (caseIsFinal) return "This case is approved. People can no longer be imported.";
  if (!transcript) return "There is no transcript, so nothing has been extracted to import.";
  if (!entities) return "Extract the information from the transcript first.";
  if (entities.source_transcript_id === null || entities.source_transcript_id === undefined) {
    return "The source of the extracted information is unknown. Extract it again from the current transcript first.";
  }
  if (entities.is_stale !== false) {
    return "The extracted information comes from an earlier transcript version. Extract it again from the current transcript first.";
  }
  if (entities.source_transcript_id !== transcript.id) {
    return "The extracted information is not from the transcript version shown. Reload the case first.";
  }
  if (mismatch) return "Reload the case first: the list of people is from a different transcript version (see above).";
  if (!listReady) return "Wait until the list of people has been loaded.";
  return null;
}

const count = (value) => (Number.isInteger(value) && value >= 0 ? value : null);
const plural = (n, one, many) => (n === 1 ? one : many);

/** What an import did, in the server's own counts. */
export function importSummary(result) {
  const created = count(result?.created_count);
  const skipped = count(result?.skipped_count ?? 0);
  const unverified = count(result?.unverified_count ?? 0);
  if (!result || typeof result !== "object" || created === null || skipped === null || unverified === null) {
    return ["The import finished, but its result could not be read. The list of people has been reloaded."];
  }
  const lines = [];
  if (result.already_imported === true) {
    lines.push("People from this extraction were already imported. Nothing new was added.");
  } else if (created === 0) {
    lines.push("No people were imported.");
  } else {
    lines.push(`${created} ${plural(created, "person was", "people were")} imported as AI-extracted.`);
  }
  if (skipped > 0) {
    lines.push(
      `${skipped} ${plural(skipped, "entry", "entries")} in the extracted information ` +
        `${plural(skipped, "was not a usable name and was", "were not usable names and were")} skipped.`,
    );
  }
  if (unverified > 0) {
    lines.push(
      `${unverified} ${plural(unverified, "name", "names")} in the extracted information ` +
        `${plural(unverified, "is", "are")} not backed by the AI extraction (for example, typed or ` +
        `changed by an officer), so ${plural(unverified, "it was", "they were")} not imported as ` +
        'AI-extracted. If such a person belongs to this case, add them with "Add person".',
    );
  }
  lines.push("No role was assigned and nobody was confirmed.");
  return lines;
}

/**
 * Why an optional confirmation label would be refused (backend rules:
 * trimmed; blank means none; no control characters; at most 255
 * characters), or null.
 */
export function labelProblem(value) {
  const trimmed = typeof value === "string" ? value.trim() : "";
  if (trimmed === "") return null;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return "The label must not contain control characters.";
  if ([...trimmed].length > NAME_MAX_LENGTH) {
    return `The label must be at most ${NAME_MAX_LENGTH} characters.`;
  }
  return null;
}

/**
 * Why a person cannot be confirmed now, or null. The server picks the
 * current transcript version itself; this only refuses when the list and
 * the transcript on the page disagree. It cannot rule out a correction made
 * after this check and before the server stores the confirmation.
 */
export function confirmBlockedReason({ caseIsFinal, transcript, listReady, mismatch }) {
  if (caseIsFinal) return "This case is approved. Nobody can be confirmed.";
  if (!transcript) return "There is no transcript to confirm against.";
  if (mismatch) {
    return "The transcript changed since the list of people was loaded. Reload the case and check the transcript shown above before confirming.";
  }
  if (!listReady) return "Wait until the list of people has been loaded.";
  return null;
}

/**
 * @param {Object} props
 * @param {string} props.caseId
 * @param {Object|null} props.transcript - Current transcript version, as the case detail has it
 * @param {Object|null} props.entities - Stored extraction, as the case detail has it
 * @param {string} props.language - "hi" or "en"
 * @param {boolean} props.caseIsFinal - True once the case is approved
 * @param {Function} props.onRefresh - Reloads the case; resolves when done
 * @param {Function} props.onEditingChange - (hasUnsavedChanges) for the page's leave guard
 */
function PeoplePanel({
  caseId,
  transcript,
  entities,
  language,
  caseIsFinal,
  onRefresh,
  onEditingChange = () => {},
}) {
  const textClass = language === "hi" ? "font-hindi" : "";
  const importHeadingId = useId();
  const importReasonId = useId();
  const addHeadingId = useId();
  const addHelpId = useId();

  // { data, requestedFor, seq }: the server's answer, the transcript version
  // displayed when it was requested, and the request's sequence number
  const [list, setList] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null); // { status, message }
  const [reloading, setReloading] = useState(false);

  // Import: running, and the last outcome
  // { kind: "result", lines } | { kind: "error" | "uncertain", text }
  const [importing, setImporting] = useState(false);
  const [importFeedback, setImportFeedback] = useState(null);

  // Add: the typed name and what happened to the last attempt
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState(null);
  // Added on the server, waiting to appear in a list loaded afterwards:
  // { id, name, text, afterSeq }
  const [pendingAdded, setPendingAdded] = useState(null);
  // No answer to the last add: adding again waits for the officer
  const [addUncertain, setAddUncertain] = useState(false);
  const [addNotice, setAddNotice] = useState(null);

  // Roles: the role being saved per person, and the last outcome per person
  const [roleBusy, setRoleBusy] = useState({});
  const [roleFeedback, setRoleFeedback] = useState({});
  // Renames in progress, per person id:
  // { text, startName, saving, pending: { afterSeq, expect } | null, error }
  const [edits, setEdits] = useState({});
  const [renameNotices, setRenameNotices] = useState({});
  // Confirmations being prepared, per person id:
  // { label, startName, saving, pending: { afterSeq, expect, version } | null,
  //   error, needsCheck: null | "transcript" | "list" }
  const [confirms, setConfirms] = useState({});
  const [confirmNotices, setConfirmNotices] = useState({});
  // Removing: the person being asked about, the request running, the
  // person waiting to be gone from a reloaded list, and the last outcome
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const [deletePending, setDeletePending] = useState(null);
  const [deleteFeedback, setDeleteFeedback] = useState(null);

  // Only the latest request may change what is shown
  const sequence = useRef(0);
  const alive = useRef(true);
  const importRunning = useRef(false);
  const addRunning = useRef(false);
  const roleRunning = useRef(new Set());
  const renameRunning = useRef(new Set());
  const confirmRunning = useRef(new Set());
  const deleteRunning = useRef(false);
  const removeButtons = useRef(new Map());
  const headingRef = useRef(null);
  const displayedTranscriptId = transcript?.id ?? null;
  const displayedRef = useRef(displayedTranscriptId);
  displayedRef.current = displayedTranscriptId;
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;
  // Mismatches already answered with one automatic reload
  const autoReloaded = useRef(new Set());

  const load = useCallback(async () => {
    const request = ++sequence.current;
    const requestedFor = displayedRef.current;
    setLoading(true);
    try {
      const data = await getPeople(caseId);
      if (request !== sequence.current) return;
      if (!data || typeof data !== "object" || !Array.isArray(data.people)) {
        setError({ status: undefined, message: "The list of people could not be read." });
        return;
      }
      setList({ data, requestedFor, seq: request });
      setError(null);
    } catch (loadError) {
      if (request !== sequence.current) return;
      const status = loadError?.status ?? null;
      setError({ status, message: loadError?.message || "An unexpected error occurred" });
      // As in the other panels: the case itself may have changed or gone
      if (status === 400 || status === 404) await refreshRef.current?.();
    } finally {
      if (request === sequence.current) setLoading(false);
    }
  }, [caseId]);

  // Drop answers that arrive after the panel is gone
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      sequence.current += 1;
    };
  }, []);

  // Load on opening, and again whenever what the people's status depends on
  // changes: the transcript version (a correction), the extraction's source
  // (re-extraction or an entity save), and approval.
  const transcriptVersion = transcript?.version_number ?? null;
  const entitySource = entities?.source_transcript_id ?? null;
  const entityExtractedAt = entities?.extracted_at ?? null;
  const entityStale = entities?.is_stale ?? null;
  const entityUpdatedAt = entities?.updated_at ?? null;
  useEffect(() => {
    load();
  }, [
    load,
    displayedTranscriptId,
    transcriptVersion,
    entitySource,
    entityExtractedAt,
    entityStale,
    entityUpdatedAt,
    caseIsFinal,
  ]);

  const reloadAll = useCallback(async () => {
    setReloading(true);
    try {
      await refreshRef.current?.();
      await load();
    } finally {
      if (alive.current) setReloading(false);
    }
  }, [load]);

  // The list was loaded for the version on display, but the server named
  // another current version: the page and the list disagree.
  const settled = list !== null && list.requestedFor === displayedTranscriptId;
  const listTranscriptId = list?.data.current_transcript_id ?? null;
  const mismatch = settled && listTranscriptId !== displayedTranscriptId;
  const mismatchKey = mismatch ? `${listTranscriptId}|${displayedTranscriptId}` : null;

  // One automatic reload per mismatch; after that the officer reloads
  useEffect(() => {
    if (!mismatchKey || loading || autoReloaded.current.has(mismatchKey)) return;
    autoReloaded.current.add(mismatchKey);
    reloadAll();
  }, [mismatchKey, loading, reloadAll]);

  // A name typed but not added, or a rename typed but not saved
  const addDirty = name.trim() !== "";
  const renameDirty = Object.values(edits).some((edit) => edit.text.trim() !== edit.startName);
  // A typed confirmation label (an open form with no label loses nothing)
  const confirmDirty = Object.values(confirms).some((state) => state.label.trim() !== "");
  const hasUnsavedChanges = addDirty || renameDirty || confirmDirty;
  useEffect(() => {
    onEditingChange(hasUnsavedChanges);
  }, [hasUnsavedChanges, onEditingChange]);

  // The added person is in a list loaded after it was added: the typed
  // name has done its job. If it is not there (removed elsewhere meanwhile),
  // the text is kept.
  useEffect(() => {
    if (!pendingAdded || !list || list.seq < pendingAdded.afterSeq) return;
    if (list.data.people.some((p) => p.id === pendingAdded.id)) {
      setName((current) => (current === pendingAdded.text ? "" : current));
      setAddNotice(
        `${pendingAdded.name} was added as entered by an officer. No role was assigned and the ` +
          "person is not confirmed.",
      );
    } else {
      setAddNotice(
        "The person was added, but is not in the reloaded list (it may have been removed " +
          "elsewhere). Your text is kept.",
      );
    }
    setPendingAdded(null);
  }, [list, pendingAdded]);

  // After a refused or uncertain change: what the server now has. A 400 can
  // mean the case was approved, so the case is reloaded too.
  const reloadAfterFailure = async (status) => {
    if (status === 400 || status === 409) await refreshRef.current?.();
    await load();
  };

  const busy = loading || reloading;
  const importReason = importBlockedReason({
    caseIsFinal,
    transcript,
    entities,
    listReady: settled && error === null,
    mismatch,
  });
  // Read when the request is about to be sent, not from an older render
  const importReasonRef = useRef(importReason);
  importReasonRef.current = importReason;

  const handleImport = async () => {
    if (importRunning.current) return;
    const blocked = importReasonRef.current;
    if (blocked) {
      setImportFeedback({ kind: "error", text: blocked });
      return;
    }
    importRunning.current = true;
    setImporting(true);
    setImportFeedback(null);
    try {
      const result = await importExtractedPeople(caseId);
      if (!alive.current) return;
      setImportFeedback({ kind: "result", lines: importSummary(result) });
      await load();
    } catch (importError) {
      if (!alive.current) return;
      const status = importError?.status ?? null;
      if (status === null) {
        setImportFeedback({
          kind: "uncertain",
          text:
            "No answer was received, so it is not known whether any people were imported. The " +
            "list has been reloaded: check it before importing again. Nothing was resubmitted.",
        });
      } else {
        setImportFeedback({
          kind: "error",
          text: `Not imported: ${importError?.message || "An unexpected error occurred"}`,
        });
      }
      await reloadAfterFailure(status);
    } finally {
      importRunning.current = false;
      if (alive.current) setImporting(false);
    }
  };

  const typedProblem = nameProblem(name);
  const addReason = adding
    ? "Adding…"
    : pendingAdded
      ? "The person was added. Wait until the list of people shows them (load the list again if it failed)."
      : addUncertain
        ? "It is not known whether the last name was added. Check the list, then choose “I have checked the list”."
        : typedProblem;
  const addReasonRef = useRef(addReason);
  addReasonRef.current = addReason;

  const handleAdd = async (event) => {
    event.preventDefault();
    if (addRunning.current || caseIsFinal) return;
    const blocked = addReasonRef.current;
    if (blocked) {
      if (name.trim() !== "" || addUncertain || pendingAdded) setAddError({ message: blocked });
      return;
    }
    const text = name;
    addRunning.current = true;
    setAdding(true);
    setAddError(null);
    setAddNotice(null);
    try {
      const created = await addPerson(caseId, text.trim());
      if (!alive.current) return;
      if (!created || created.id === null || created.id === undefined) {
        // Something was stored, perhaps, but it cannot be identified
        setAddUncertain(true);
        setAddError({
          message:
            "The answer could not be read, so it is not known whether the person was added. The " +
            "list has been reloaded: check it before adding the person again. Nothing was resubmitted.",
        });
        await load();
        return;
      }
      setPendingAdded({
        id: created.id,
        name: typeof created.name === "string" ? created.name : text.trim(),
        text,
        afterSeq: sequence.current + 1,
      });
      await load();
    } catch (addFailure) {
      if (!alive.current) return;
      const status = addFailure?.status ?? null;
      if (status === null) {
        setAddUncertain(true);
        setAddError({
          message:
            "No answer was received, so it is not known whether the person was added. Your text is " +
            "kept. The list has been reloaded: check it before adding the person again. Nothing was " +
            "resubmitted.",
        });
        await load();
      } else if (status === 422) {
        const field = addFailure?.fieldErrors?.name;
        setAddError({
          message: field ? `Name: ${field}` : addFailure?.message || "The name was not accepted.",
          field: true,
        });
      } else {
        setAddError({
          message: `Not added: ${addFailure?.message || "An unexpected error occurred"}`,
        });
        await reloadAfterFailure(status);
      }
    } finally {
      addRunning.current = false;
      if (alive.current) setAdding(false);
    }
  };

  // ---- Roles: each change is sent at once; the server's list is the state ----

  // Role changes need a list the officer can trust
  const rolesPaused =
    error !== null ? "Role changes are paused until the list of people has been loaded again." : null;
  const rolesPausedRef = useRef(rolesPaused);
  rolesPausedRef.current = rolesPaused;

  const setFeedbackFor = (id, feedback) =>
    setRoleFeedback((current) => {
      const next = { ...current };
      if (feedback) next[id] = feedback;
      else delete next[id];
      return next;
    });

  const handleToggleRole = async (person, role, checked) => {
    const id = person.id;
    if (caseIsFinal || roleRunning.current.has(id) || rolesPausedRef.current) return;
    roleRunning.current.add(id);
    setRoleBusy((current) => ({ ...current, [id]: role }));
    setFeedbackFor(id, null);
    const label = ROLE_NAME[role] ?? role;
    const change = checked ? "assigned" : "removed";
    try {
      if (checked) await assignPersonRole(caseId, id, role);
      else await removePersonRole(caseId, id, role);
      if (!alive.current) return;
      setFeedbackFor(id, {
        kind: "status",
        text: `${label} ${change}. This does not confirm the person.`,
      });
      await load();
    } catch (roleError) {
      if (!alive.current) return;
      const status = roleError?.status ?? null;
      let text;
      if (status === null) {
        text =
          `No answer was received, so it is not known whether the role ${label} was ${change}. ` +
          "The list has been reloaded: check the role before changing it again. Nothing was resubmitted.";
      } else if (status === 422 && roleError?.fieldErrors?.role) {
        text = `Not changed. Role: ${roleError.fieldErrors.role}`;
      } else {
        text = `Not changed: ${roleError?.message || "An unexpected error occurred"}`;
      }
      setFeedbackFor(id, { kind: "alert", text });
      if (status === 400) await refreshRef.current?.();
      if (status !== 422) await load();
    } finally {
      roleRunning.current.delete(id);
      if (alive.current) {
        setRoleBusy((current) => {
          const next = { ...current };
          delete next[id];
          return next;
        });
      }
    }
  };

  // ---- Renaming officer-added people: explicit save only ----

  const editsRef = useRef(edits);
  editsRef.current = edits;

  const updateEdit = (id, patch) =>
    setEdits((current) => (current[id] ? { ...current, [id]: { ...current[id], ...patch } } : current));

  const startRename = (person) => {
    if (caseIsFinal || person.origin !== "OFFICER_ADDED") return;
    setRenameNotices((current) => {
      const next = { ...current };
      delete next[person.id];
      return next;
    });
    setEdits((current) =>
      current[person.id]
        ? current
        : {
            ...current,
            [person.id]: {
              text: person.name,
              startName: person.name,
              saving: false,
              pending: null,
              error: null,
            },
          },
    );
  };

  const changeRename = (id, text) =>
    setEdits((current) =>
      current[id] && !current[id].saving && !current[id].pending
        ? { ...current, [id]: { ...current[id], text, error: current[id].error?.field ? null : current[id].error } }
        : current,
    );

  const discardRename = (id) => {
    if (renameRunning.current.has(id)) return;
    setEdits((current) => {
      const next = { ...current };
      delete next[id];
      return next;
    });
  };

  const saveRename = async (person) => {
    const id = person.id;
    const edit = editsRef.current[id];
    if (!edit || caseIsFinal || renameRunning.current.has(id) || edit.pending) return;
    if (person.origin !== "OFFICER_ADDED") return;
    const trimmed = edit.text.trim();
    const problem = nameProblem(edit.text);
    if (problem || trimmed === person.name) {
      updateEdit(id, { error: { message: problem || "The name is unchanged. Nothing was sent." } });
      return;
    }
    renameRunning.current.add(id);
    updateEdit(id, { saving: true, error: null });
    try {
      const renamed = await renamePerson(caseId, id, trimmed);
      if (!alive.current) return;
      updateEdit(id, {
        saving: false,
        pending: {
          afterSeq: sequence.current + 1,
          expect: typeof renamed?.name === "string" ? renamed.name : trimmed,
        },
      });
      await load();
    } catch (renameError) {
      if (!alive.current) return;
      const status = renameError?.status ?? null;
      let failure;
      if (status === null) {
        failure = {
          message:
            "No answer was received, so it is not known whether the name was changed. Your text is " +
            "kept. The list has been reloaded: check the name before saving again. Nothing was " +
            "resubmitted.",
        };
      } else if (status === 422) {
        const field = renameError?.fieldErrors?.name;
        failure = {
          message: field ? `Name: ${field}` : renameError?.message || "The name was not accepted.",
          field: true,
        };
      } else {
        failure = { message: `Not renamed: ${renameError?.message || "An unexpected error occurred"}` };
      }
      updateEdit(id, { saving: false, error: failure });
      if (status === 400) await refreshRef.current?.();
      if (status !== 422) await load();
    } finally {
      renameRunning.current.delete(id);
    }
  };

  // A saved rename is finished once a list loaded afterwards shows the
  // server's new name. Until then (or if it shows something else) the
  // officer's text stays.
  useEffect(() => {
    if (!list) return;
    const waiting = Object.entries(edits).filter(
      ([, edit]) => edit.pending && list.seq >= edit.pending.afterSeq,
    );
    if (waiting.length === 0) return;
    const finished = {};
    const unexpected = {};
    for (const [id, edit] of waiting) {
      const now = list.data.people.find((p) => p.id === id);
      if (now && now.name === edit.pending.expect) finished[id] = true;
      else if (now) unexpected[id] = now.name;
    }
    setEdits((current) => {
      const next = { ...current };
      for (const [id] of waiting) {
        if (!next[id]) continue;
        if (finished[id]) delete next[id];
        else {
          next[id] = {
            ...next[id],
            pending: null,
            startName: unexpected[id] ?? next[id].startName,
            error:
              unexpected[id] !== undefined
                ? {
                    message:
                      `The list shows the name “${unexpected[id]}”, not the one you saved. Your text ` +
                      "is kept; nothing more was sent.",
                  }
                : next[id].error,
          };
        }
      }
      return next;
    });
    if (Object.keys(finished).length > 0) {
      setRenameNotices((current) => {
        const next = { ...current };
        for (const id of Object.keys(finished)) {
          next[id] =
            "Name changed. Any earlier confirmation of this person was removed; roles were not changed.";
        }
        return next;
      });
    }
  }, [list, edits]);

  // ---- Confirmation: an officer's statement, against the version shown ----

  const confirmReason = confirmBlockedReason({
    caseIsFinal,
    transcript,
    listReady: settled && error === null,
    mismatch,
  });
  const confirmReasonRef = useRef(confirmReason);
  confirmReasonRef.current = confirmReason;
  const listRef = useRef(list);
  listRef.current = list;
  const confirmsRef = useRef(confirms);
  confirmsRef.current = confirms;

  const updateConfirm = (id, patch) =>
    setConfirms((current) => (current[id] ? { ...current, [id]: { ...current[id], ...patch } } : current));

  const startConfirm = (person) => {
    if (caseIsFinal || person.is_confirmation_current === true) return;
    setConfirmNotices((current) => {
      const next = { ...current };
      delete next[person.id];
      return next;
    });
    setConfirms((current) =>
      current[person.id]
        ? current
        : {
            ...current,
            // The label starts empty: nothing is filled in from elsewhere
            [person.id]: { label: "", startName: person.name, saving: false, pending: null, error: null, needsCheck: null },
          },
    );
  };

  const changeLabel = (id, label) =>
    setConfirms((current) =>
      current[id] && !current[id].saving && !current[id].pending
        ? { ...current, [id]: { ...current[id], label, error: current[id].error?.field ? null : current[id].error } }
        : current,
    );

  const discardConfirm = (id) => {
    if (confirmRunning.current.has(id)) return;
    setConfirms((current) => {
      const next = { ...current };
      delete next[id];
      return next;
    });
  };

  const acknowledgeConfirm = (id) => updateConfirm(id, { needsCheck: null, error: null });

  const submitConfirm = async (person) => {
    const id = person.id;
    const state = confirmsRef.current[id];
    if (!state || caseIsFinal || confirmRunning.current.has(id) || state.pending || state.needsCheck) return;
    // Checked again now, against the latest list and the transcript on the page
    const latest = listRef.current;
    const blocked =
      confirmReasonRef.current ||
      (latest === null || (latest.data.current_transcript_id ?? null) !== displayedRef.current
        ? "The transcript changed since the list of people was loaded. Reload the case and check the transcript shown above before confirming."
        : null);
    if (blocked) {
      updateConfirm(id, { error: { message: blocked } });
      return;
    }
    const problem = labelProblem(state.label);
    if (problem) {
      updateConfirm(id, { error: { message: problem, field: true } });
      return;
    }
    const expect = displayedRef.current;
    const version = transcript?.version_number ?? null;
    confirmRunning.current.add(id);
    updateConfirm(id, { saving: true, error: null });
    try {
      await confirmPerson(caseId, id, state.label.trim() === "" ? null : state.label.trim());
      if (!alive.current) return;
      updateConfirm(id, { saving: false, pending: { afterSeq: sequence.current + 1, expect, version } });
      await load();
    } catch (confirmError) {
      if (!alive.current) return;
      const status = confirmError?.status ?? null;
      const message = confirmError?.message || "An unexpected error occurred";
      if (status === null) {
        updateConfirm(id, {
          saving: false,
          needsCheck: "list",
          error: {
            message:
              "No answer was received, so it is not known whether the confirmation was stored. Your " +
              "label is kept. The list has been reloaded: check it before confirming again. Nothing " +
              "was resubmitted.",
          },
        });
        await load();
      } else if (status === 409) {
        updateConfirm(id, {
          saving: false,
          needsCheck: "transcript",
          error: {
            message:
              `Not confirmed: ${message} The transcript may have changed. Check the transcript shown ` +
              "above before confirming again.",
          },
        });
        await refreshRef.current?.();
        await load();
      } else if (status === 422) {
        const field = confirmError?.fieldErrors?.confirmed_by_label;
        updateConfirm(id, {
          saving: false,
          error: { message: field ? `Label: ${field}` : `Not confirmed: ${message}`, field: true },
        });
      } else {
        updateConfirm(id, { saving: false, error: { message: `Not confirmed: ${message}` } });
        if (status === 400) await refreshRef.current?.();
        await load();
      }
    } finally {
      confirmRunning.current.delete(id);
    }
  };

  // A confirmation is shown as done only once a list loaded afterwards has
  // it, against the version that was on the page
  useEffect(() => {
    if (!list) return;
    const waiting = Object.entries(confirms).filter(
      ([, state]) => state.pending && list.seq >= state.pending.afterSeq,
    );
    if (waiting.length === 0) return;
    const done = {};
    const missing = {};
    for (const [id, state] of waiting) {
      const now = list.data.people.find((p) => p.id === id);
      if (!now) continue;
      if (now.confirmed_against_transcript_id === state.pending.expect && now.is_confirmation_current === true) {
        done[id] = state.pending.version;
      } else {
        missing[id] = true;
      }
    }
    setConfirms((current) => {
      const next = { ...current };
      for (const [id] of waiting) {
        if (!next[id]) continue;
        if (id in done) delete next[id];
        else if (missing[id]) {
          next[id] = {
            ...next[id],
            pending: null,
            needsCheck: "list",
            error: {
              message:
                "The reloaded list does not show this confirmation against the transcript version that " +
                "was shown. Your label is kept; nothing more was sent.",
            },
          };
        } else next[id] = { ...next[id], pending: null };
      }
      return next;
    });
    if (Object.keys(done).length > 0) {
      setConfirmNotices((current) => {
        const next = { ...current };
        for (const [id, version] of Object.entries(done)) {
          next[id] =
            `Confirmation recorded against ${version != null ? `transcript version ${version}` : "the current transcript version"}. ` +
            "It records your statement; it does not verify identity.";
        }
        return next;
      });
    }
  }, [list, confirms]);

  // ---- Removing a person: asked first, shown only from the server's list ----

  const requestDelete = (person) => {
    if (caseIsFinal || deleteRunning.current || deletePending) return;
    setDeleteFeedback(null);
    setDeleteTarget({ id: person.id, name: person.name, origin: person.origin });
  };

  const cancelDelete = () => {
    const target = deleteTarget;
    setDeleteTarget(null);
    if (target) removeButtons.current.get(target.id)?.focus();
  };

  const confirmDelete = async () => {
    const target = deleteTarget;
    setDeleteTarget(null);
    if (!target || caseIsFinal || deleteRunning.current) return;
    deleteRunning.current = true;
    setDeleting(target.id);
    setDeleteFeedback(null);
    headingRef.current?.focus();
    try {
      await deletePerson(caseId, target.id);
      if (!alive.current) return;
      setDeletePending({ id: target.id, name: target.name, afterSeq: sequence.current + 1 });
      await load();
    } catch (deleteError) {
      if (!alive.current) return;
      const status = deleteError?.status ?? null;
      if (status === null) {
        setDeleteFeedback({
          kind: "alert",
          text:
            `No answer was received, so it is not known whether ${target.name} was removed. The list ` +
            "has been reloaded: check it before trying again. Nothing was resubmitted.",
        });
        await load();
      } else if (status === 422) {
        setDeleteFeedback({ kind: "alert", text: `Not removed: the request was not accepted.` });
      } else {
        setDeleteFeedback({
          kind: "alert",
          text: `Not removed: ${deleteError?.message || "An unexpected error occurred"}`,
        });
        if (status === 400 || status === 409) await refreshRef.current?.();
        await load();
      }
    } finally {
      deleteRunning.current = false;
      if (alive.current) setDeleting(null);
    }
  };

  // Removed only once a list loaded afterwards no longer has the person
  useEffect(() => {
    if (!deletePending || !list || list.seq < deletePending.afterSeq) return;
    if (list.data.people.some((p) => p.id === deletePending.id)) {
      setDeleteFeedback({
        kind: "alert",
        text:
          `The server reported ${deletePending.name} as removed, but the reloaded list still shows ` +
          "this person. Nothing more was sent; check the list.",
      });
    } else {
      setDeleteFeedback({
        kind: "status",
        text: `${deletePending.name} was removed, together with their roles and any confirmation.`,
      });
    }
    setDeletePending(null);
  }, [list, deletePending]);

  const people = list?.data.people ?? [];
  const showAddForm = !caseIsFinal || addDirty;
  const listed = new Set(people.map((p) => p.id));
  // Renames and confirmations of people no longer in a list loaded for this page
  const orphanedEdits =
    list !== null && !loading ? Object.entries(edits).filter(([id]) => !listed.has(id)) : [];
  const orphanedConfirms =
    list !== null && !loading ? Object.entries(confirms).filter(([id]) => !listed.has(id)) : [];
  const deleteBlocked = deleting !== null || deletePending !== null;

  return (
    <div className="card">
      {deleteTarget && !caseIsFinal && (
        <DeleteDialog person={deleteTarget} onConfirm={confirmDelete} onCancel={cancelDelete} />
      )}

      <h3 ref={headingRef} tabIndex={-1} className="mb-3 text-lg font-semibold text-gray-900">
        People and Roles
      </h3>

      <div className="mb-3 space-y-1 text-xs text-gray-600">
        <p>AI extraction is not verification by an officer.</p>
        <p>{CONFIRMATION_NOTE}</p>
        <p className="font-medium text-gray-800">{FIR_SEPARATION_NOTE}</p>
      </div>

      {caseIsFinal && (
        <p className="mb-3 text-sm text-gray-700">
          This case is approved. The people below are shown read-only.
        </p>
      )}

      {busy && (
        <p className="mb-3 text-sm text-gray-600" role="status">
          {list === null ? "Loading people…" : "Updating the list of people…"}
        </p>
      )}

      {error && (
        <div className="mb-3 space-y-2 rounded-md border border-red-200 bg-red-50 p-3 text-sm" role="alert">
          {error.status === null ? (
            <p className="text-red-700">
              No answer was received, so the latest list of people could not be confirmed.
              {list !== null && " The list shown below may be out of date."}
            </p>
          ) : (
            <p className="text-red-700">
              The list of people could not be loaded: {error.message}
              {list !== null && " The list shown below may be out of date."}
            </p>
          )}
          <button
            type="button"
            onClick={load}
            disabled={busy}
            className="btn btn-secondary text-sm disabled:opacity-50"
          >
            Load the list of people again
          </button>
        </div>
      )}

      {mismatch && (
        <div className="mb-3 space-y-2 rounded-md border border-yellow-300 bg-yellow-50 p-3 text-sm" role="status">
          <p className="text-yellow-800">
            The transcript changed since this page was loaded: the list of people was checked against
            a different transcript version from the one shown above. Reload the case before relying on
            the confirmation status below. Even after reloading, the transcript can change again at
            any time.
          </p>
          <button
            type="button"
            onClick={reloadAll}
            disabled={busy}
            className="btn btn-secondary text-sm disabled:opacity-50"
          >
            Reload the case and the list of people
          </button>
        </div>
      )}

      {!caseIsFinal && (
        <section className="mb-4 space-y-2 border-t pt-3" aria-labelledby={importHeadingId}>
          <h4 id={importHeadingId} className="text-sm font-medium text-gray-700">
            Import from the extracted information
          </h4>
          <p className="text-xs text-gray-600">
            Creates a person for each name the AI extraction found in the current transcript version.
            Names typed or changed by an officer are not imported as AI-extracted. No role is assigned
            and nobody is confirmed.
          </p>
          {importReason && (
            <p id={importReasonId} className="text-xs text-yellow-800">
              {importReason}
            </p>
          )}
          <button
            type="button"
            onClick={handleImport}
            disabled={importing || importReason !== null}
            aria-describedby={importReason ? importReasonId : undefined}
            className="btn btn-secondary text-sm disabled:opacity-50"
          >
            {importing ? "Importing…" : "Import people from the extracted information"}
          </button>
          {importFeedback?.kind === "result" && (
            <div className="space-y-0.5 text-sm text-green-800" role="status">
              {importFeedback.lines.map((line) => (
                <p key={line}>{line}</p>
              ))}
            </div>
          )}
          {importFeedback && importFeedback.kind !== "result" && (
            <p
              className={`text-sm ${importFeedback.kind === "uncertain" ? "text-orange-700" : "text-red-600"}`}
              role="alert"
            >
              {importFeedback.text}
            </p>
          )}
        </section>
      )}

      {showAddForm && (
        <form className="mb-4 space-y-2 border-t pt-3" aria-labelledby={addHeadingId} onSubmit={handleAdd} noValidate>
          <h4 id={addHeadingId} className="text-sm font-medium text-gray-700">
            Add a person
          </h4>
          {caseIsFinal ? (
            <p className="text-sm text-red-600" role="alert">
              This case is approved. The name below was not added.
            </p>
          ) : (
            <p id={addHelpId} className="text-xs text-gray-600">
              Adds a person as entered by an officer. No role is assigned and the person is not
              confirmed.
            </p>
          )}
          <label className="block text-sm">
            <span className="mb-1 block font-medium text-gray-700">Name of the person</span>
            <input
              type="text"
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (addError?.field) setAddError(null);
              }}
              readOnly={caseIsFinal || adding || pendingAdded !== null}
              aria-invalid={addError?.field ? true : undefined}
              aria-describedby={caseIsFinal ? undefined : addHelpId}
              className={`input ${textClass}`}
              autoComplete="off"
            />
          </label>
          {name.trim() !== "" && typedProblem && !caseIsFinal && (
            <p className="text-xs text-red-600">{typedProblem}</p>
          )}
          {addError && (
            <p className="text-sm text-red-600" role="alert">
              {addError.message}
            </p>
          )}
          {addNotice && (
            <p className="text-sm text-green-800" role="status">
              {addNotice}
            </p>
          )}
          {pendingAdded && !busy && error && (
            <p className="text-sm text-orange-700" role="status">
              The person was added, but the list could not be reloaded to show it. Your text is kept;
              load the list of people again before adding anyone else.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {caseIsFinal ? (
              <button type="button" onClick={() => setName("")} className="btn btn-secondary text-sm">
                Discard this name
              </button>
            ) : (
              <button
                type="submit"
                disabled={addReason !== null}
                className="btn btn-primary text-sm disabled:opacity-50"
              >
                {adding ? "Adding…" : "Add person"}
              </button>
            )}
            {addUncertain && !caseIsFinal && (
              <button
                type="button"
                onClick={() => {
                  setAddUncertain(false);
                  setAddError(null);
                }}
                disabled={busy || adding}
                className="btn btn-secondary text-sm disabled:opacity-50"
              >
                I have checked the list
              </button>
            )}
          </div>
        </form>
      )}

      {deleteFeedback && (
        <p
          className={`mb-3 text-sm ${deleteFeedback.kind === "alert" ? "text-red-600" : "text-green-800"}`}
          role={deleteFeedback.kind === "alert" ? "alert" : "status"}
        >
          {deleteFeedback.text}
        </p>
      )}
      {deletePending && !busy && error && (
        <p className="mb-3 text-sm text-orange-700" role="status">
          {deletePending.name} was removed on the server, but the list could not be reloaded to show it.
          Load the list of people again.
        </p>
      )}

      {orphanedConfirms.map(([id, state]) => (
        <div key={`confirm-${id}`} className="mb-3 space-y-2 rounded-md border border-orange-300 bg-orange-50 p-3 text-sm" role="alert">
          <p className="text-orange-800">
            The person you were confirming (“{state.startName}”) is no longer in the list. Nothing was
            confirmed{state.label.trim() !== "" ? "; your label is kept below" : ""}.
          </p>
          {state.label.trim() !== "" && (
            <label className="block text-xs">
              <span className="mb-1 block font-medium text-gray-700">Unsaved label for “{state.startName}”</span>
              <input type="text" value={state.label} readOnly className={`input text-sm ${textClass}`} />
            </label>
          )}
          <button type="button" onClick={() => discardConfirm(id)} className="btn btn-secondary text-xs">
            Discard
          </button>
        </div>
      ))}

      {orphanedEdits.map(([id, edit]) => (
        <div key={id} className="mb-3 space-y-2 rounded-md border border-orange-300 bg-orange-50 p-3 text-sm" role="alert">
          <p className="text-orange-800">
            A person you were renaming (“{edit.startName}”) is no longer in the list. They may have been
            removed elsewhere. Your text is kept below; nothing more was sent.
          </p>
          <label className="block text-xs">
            <span className="mb-1 block font-medium text-gray-700">Unsaved name for “{edit.startName}”</span>
            <input type="text" value={edit.text} readOnly className={`input text-sm ${textClass}`} />
          </label>
          <button type="button" onClick={() => discardRename(id)} className="btn btn-secondary text-xs">
            Discard this text
          </button>
        </div>
      ))}

      {list !== null &&
        (people.length === 0 ? (
          <p className="text-sm text-gray-500">{EMPTY_MESSAGE}</p>
        ) : (
          <ul className="space-y-2" aria-label="People of this case">
            {people.map((person) => (
              <PersonRow
                key={person.id}
                person={person}
                transcript={transcript}
                textClass={textClass}
                caseIsFinal={caseIsFinal}
                controls={{
                  busyRole: roleBusy[person.id],
                  rolesPaused,
                  roleFeedback: roleFeedback[person.id],
                  onToggleRole: handleToggleRole,
                  edit: edits[person.id],
                  notice: renameNotices[person.id],
                  listError: error !== null,
                  onStartRename: startRename,
                  onRenameChange: changeRename,
                  onSaveRename: saveRename,
                  onDiscardRename: discardRename,
                  confirm: confirms[person.id],
                  confirmNotice: confirmNotices[person.id],
                  confirmReason,
                  onStartConfirm: startConfirm,
                  onLabelChange: changeLabel,
                  onSubmitConfirm: submitConfirm,
                  onDiscardConfirm: discardConfirm,
                  onAcknowledgeConfirm: acknowledgeConfirm,
                  deleting: deleting === person.id,
                  deleteBlocked,
                  onRequestDelete: requestDelete,
                  registerRemoveButton: (id, element) => {
                    if (element) removeButtons.current.set(id, element);
                    else removeButtons.current.delete(id);
                  },
                }}
              />
            ))}
          </ul>
        ))}
    </div>
  );
}

export default PeoplePanel;
