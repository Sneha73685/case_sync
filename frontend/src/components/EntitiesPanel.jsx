/**
 * Entities Panel
 *
 * Shows the information extracted from a transcript version, where it came
 * from, and lets an officer correct the names, locations and dates.
 *
 * Rules:
 * - Extraction is automatic: it is never presented as verified. Editing does
 *   not change the extraction's source, and nothing can tell which values an
 *   officer changed; a value is only "In AI output" or not
 *   (utils/entityProvenance.js).
 * - Information from an earlier (or unknown) transcript version is kept but
 *   read-only: it is extracted again, never edited.
 * - The incident statement is read-only: its wording is corrected through
 *   the transcript.
 * - Edits start from the values stored when "Edit" was pressed. If the stored
 *   values change meanwhile, the officer's text is kept and nothing is saved
 *   until they choose explicitly.
 */

import { useEffect, useState } from "react";
import { updateEntities } from "../api/api";
import {
  IN_AI_OUTPUT,
  NOT_IN_AI_OUTPUT,
  describeSpans,
  incidentComparison,
  valueProvenance,
} from "../utils/entityProvenance";
import { displayTimestamp } from "../utils/timestamps";

export const EDITABLE_CATEGORIES = [
  { key: "person_names", title: "Person Names" },
  { key: "locations", title: "Locations" },
  { key: "dates", title: "Dates/Times" },
];

export const EDITING_NOTE =
  "Editing does not change the extraction's source or make values independently verified. " +
  "The FIR draft is not updated automatically; regenerate it to use these changes.";

const listOf = (value) => (Array.isArray(value) ? value : []);

// Stored values as editor text: one value per line
const toLines = (values) => listOf(values).join("\n");

// Editor text as values: each line trimmed, blank lines dropped, duplicates
// and commas inside a value kept
export const fromLines = (text) =>
  text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line !== "");

const sameList = (a, b) => a.length === b.length && a.every((value, i) => value === b[i]);

// What the editor compares against: the stored values and their identity
const snapshotOf = (entities) => ({
  values: Object.fromEntries(EDITABLE_CATEGORIES.map(({ key }) => [key, listOf(entities?.[key])])),
  extractedAt: entities?.extracted_at ?? null,
  source: entities?.source_transcript_id ?? null,
});

const sameSnapshot = (a, b) =>
  a.extractedAt === b.extractedAt &&
  a.source === b.source &&
  EDITABLE_CATEGORIES.every(({ key }) => sameList(a.values[key], b.values[key]));

function ValueList({ values, indicators, textClass }) {
  if (values.length === 0) {
    return <span className="text-sm text-gray-400 italic">No items extracted</span>;
  }
  return (
    <ul className="flex flex-wrap gap-1">
      {values.map((value, index) => (
        <li
          key={index}
          className={`inline-flex items-center gap-1 rounded-md bg-gray-100 px-2 py-1 text-xs text-gray-700 ${textClass}`}
        >
          <span>{value}</span>
          {indicators && (
            <span
              className={`text-[10px] ${indicators[index] ? "text-blue-700" : "text-orange-700"}`}
            >
              ({indicators[index] ? IN_AI_OUTPUT : NOT_IN_AI_OUTPUT})
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function ExtractionDetails({ rawEntities }) {
  const [open, setOpen] = useState(false);
  const spans = describeSpans(rawEntities);
  return (
    <div className="mt-4">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="text-sm text-primary-600 hover:text-primary-800"
      >
        {open ? "Hide extraction details" : "Show extraction details"}
      </button>
      {open && (
        <div className="mt-2 text-xs text-gray-600">
          <p className="mb-1">
            What the automatic extraction found, as recorded. A model score is the model's own
            confidence in its label; it is not a measure of accuracy or of legal reliability.
          </p>
          {spans.length === 0 ? (
            <p className="italic">No extraction details are recorded.</p>
          ) : (
            <table className="w-full text-left" aria-label="Extraction details">
              <thead>
                <tr>
                  <th className="pr-2">Text</th>
                  <th className="pr-2">Category</th>
                  <th className="pr-2">Source</th>
                  <th className="pr-2">Model score</th>
                  <th>Used</th>
                </tr>
              </thead>
              <tbody>
                {spans.map((span, index) => (
                  <tr key={index}>
                    <td className="pr-2">{span.text}</td>
                    <td className="pr-2">{span.category}</td>
                    <td className="pr-2">{span.source === "regex" ? "pattern" : span.source}</td>
                    <td className="pr-2">{span.score === null ? "—" : span.score.toFixed(2)}</td>
                    <td>{span.promoted === null ? "—" : span.promoted ? "yes" : "no"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * @param {Object} props
 * @param {string} props.caseId
 * @param {Object} props.entities - Stored extraction (EntityResponse)
 * @param {Object|null} props.transcript - Current transcript version
 * @param {string} props.language
 * @param {boolean} props.caseIsFinal
 * @param {Function} props.onSaved - (entityResponse) stores the server's answer
 * @param {Function} props.onRefresh - Reloads the case
 * @param {Function} props.onEditingChange - (hasUnsavedChanges) for the page's guard
 * @param {Function} props.formatDate
 * @param {React.ReactNode} [props.staleAction] - The re-extraction control
 * @param {string|null} [props.blockedReason] - Why the information cannot be
 *   edited or saved for now (for example while the case is being processed),
 *   or null. An edit already open is kept; it can be saved afterwards.
 */
function EntitiesPanel({
  caseId,
  entities,
  transcript,
  language,
  caseIsFinal,
  onSaved,
  onRefresh,
  onEditingChange = () => {},
  formatDate = displayTimestamp,
  staleAction = null,
  blockedReason = null,
}) {
  const textClass = language === "hi" ? "font-hindi" : "";
  const stale = entities.is_stale !== false;
  const sourceKnown = entities.source_transcript_id != null;
  const canEdit = !caseIsFinal && !stale;

  const [editing, setEditing] = useState(false);
  const [start, setStart] = useState(null); // snapshot when editing started (or reconciled)
  const [draft, setDraft] = useState({}); // category -> editor text
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState(null);

  const latest = snapshotOf(entities);
  const changedCategories = editing
    ? EDITABLE_CATEGORIES.map(({ key }) => key).filter(
        (key) => !sameList(fromLines(draft[key] ?? ""), start.values[key]),
      )
    : [];
  const hasUnsavedChanges =
    editing && EDITABLE_CATEGORIES.some(({ key }) => (draft[key] ?? "") !== toLines(start.values[key]));
  // The stored information changed after editing started
  const conflict = editing && !sameSnapshot(start, latest);

  useEffect(() => {
    onEditingChange(hasUnsavedChanges);
  }, [hasUnsavedChanges, onEditingChange]);

  const startEditing = () => {
    const snapshot = snapshotOf(entities);
    setStart(snapshot);
    setDraft(Object.fromEntries(EDITABLE_CATEGORIES.map(({ key }) => [key, toLines(snapshot.values[key])])));
    setError(null);
    setFieldErrors({});
    setUncertain(false);
    setNotice(null);
    setEditing(true);
  };

  const discard = () => {
    setEditing(false);
    setError(null);
    setFieldErrors({});
    setUncertain(false);
  };

  // Keep the officer's text and compare it with the latest stored values
  const reconcile = () => {
    setStart(snapshotOf(entities));
    setUncertain(false);
    setError(null);
  };

  const saveBlockedReason = !canEdit
    ? "This information can no longer be edited."
    : blockedReason
      ? blockedReason
      : conflict
        ? "The stored information changed while you were editing. Choose how to continue before saving."
        : changedCategories.length === 0
          ? "Nothing has been changed."
          : null;

  const handleSave = async () => {
    if (saveBlockedReason || saving) return;
    const payload = Object.fromEntries(changedCategories.map((key) => [key, fromLines(draft[key])]));
    setSaving(true);
    setError(null);
    setFieldErrors({});
    setUncertain(false);
    try {
      const saved = await updateEntities(caseId, payload);
      onSaved(saved);
      setEditing(false);
      setNotice(`Saved. ${EDITING_NOTE}`);
    } catch (saveError) {
      // The officer's text stays in the editor in every case
      setError(saveError.message);
      setFieldErrors(saveError.fieldErrors || {});
      if (saveError.status === null || saveError.status === undefined) {
        setUncertain(true);
        await onRefresh();
      } else if (saveError.status === 400 || saveError.status === 404) {
        await onRefresh();
      }
    } finally {
      setSaving(false);
    }
  };

  const indicators = editing ? null : valueProvenance(entities, transcript);
  const incident = incidentComparison(entities, transcript);

  return (
    <div>
      {/* Record provenance */}
      <div className="mb-3 text-xs text-gray-600" data-testid="entity-provenance">
        {sourceKnown ? (
          <p>
            Automatically extracted from transcript version{" "}
            {entities.source_version_number ?? "(number unknown)"} on{" "}
            {formatDate(entities.extracted_at)}
            {stale ? " — not the current version" : " — the current version"}.
          </p>
        ) : (
          <p>Source unknown: the transcript version this was extracted from was not recorded.</p>
        )}
        <p>Automatic extraction is not verification by an officer.</p>
      </div>

      {stale && (
        <div className="mb-4 rounded-md border border-yellow-300 bg-yellow-50 p-3 text-sm" role="note">
          <p className="text-yellow-800">
            This information is kept, but it comes from an earlier transcript version (or its source
            is unknown). It cannot be edited; extract it again from the current transcript.
          </p>
          {staleAction}
        </div>
      )}

      {notice && (
        <p className="mb-3 text-sm text-green-700" role="status">
          {notice}
        </p>
      )}

      {!editing &&
        EDITABLE_CATEGORIES.map(({ key, title }) => (
          <div key={key} className="mb-4">
            <h4 className="mb-2 text-sm font-medium text-gray-700">{title}</h4>
            <ValueList values={listOf(entities[key])} indicators={indicators?.[key]} textClass={textClass} />
          </div>
        ))}

      {editing && (
        <div className="space-y-3">
          {!canEdit && (
            <p className="text-sm text-red-600" role="alert">
              This information can no longer be edited. Your changes below were not saved.
            </p>
          )}
          {conflict && canEdit && (
            <div className="rounded-md border border-orange-300 bg-orange-50 p-2 text-sm" role="alert">
              <p className="text-orange-800">
                The stored information changed while you were editing. Your changes are kept below and
                nothing was saved. Compare them with the latest stored values, then either discard
                your changes or continue editing against the latest values.
              </p>
              {EDITABLE_CATEGORIES.map(({ key, title }) => (
                <p key={key} className="mt-1 text-xs text-gray-700">
                  Latest {title.toLowerCase()}: {latest.values[key].join(" · ") || "none"}
                </p>
              ))}
              <div className="mt-2 flex space-x-2">
                <button type="button" onClick={reconcile} className="btn btn-secondary text-xs py-1">
                  Continue editing against the latest values
                </button>
                <button type="button" onClick={discard} className="btn btn-secondary text-xs py-1">
                  Discard my changes
                </button>
              </div>
            </div>
          )}
          {uncertain && (
            <p className="text-sm text-orange-700" role="alert">
              No answer was received, so it is not known whether your changes were saved. They are kept
              and nothing will be resubmitted. The case has been reloaded: check the stored values
              before saving again.
            </p>
          )}
          {error && !uncertain && (
            <p className="text-sm text-red-600" role="alert">
              Not saved: {error}
            </p>
          )}
          <p className="text-xs text-gray-600">One value per line. {EDITING_NOTE}</p>
          {EDITABLE_CATEGORIES.map(({ key, title }) => (
            <div key={key}>
              <label className="block text-sm">
                <span className="mb-1 block font-medium text-gray-700">{title}</span>
                <textarea
                  value={draft[key] ?? ""}
                  onChange={(e) => setDraft((current) => ({ ...current, [key]: e.target.value }))}
                  readOnly={!canEdit}
                  rows={Math.max(2, (draft[key] ?? "").split("\n").length)}
                  className={`textarea text-sm ${textClass}`}
                />
              </label>
              {fieldErrors[key] && <p className="text-xs text-red-600">{fieldErrors[key]}</p>}
            </div>
          ))}
          {saveBlockedReason && canEdit && !conflict && (
            <p className="text-xs text-gray-600" role="status">
              {saveBlockedReason}
            </p>
          )}
          <div className="flex space-x-2">
            {canEdit && (
              <button
                type="button"
                onClick={handleSave}
                disabled={saving || saveBlockedReason !== null}
                className="btn btn-primary text-sm disabled:opacity-50"
              >
                {saving ? "Saving…" : "Save changes"}
              </button>
            )}
            <button type="button" onClick={discard} disabled={saving} className="btn btn-secondary text-sm">
              {canEdit ? "Cancel" : "Close and discard my changes"}
            </button>
          </div>
        </div>
      )}

      {!editing && canEdit && blockedReason && (
        <p className="mb-4 text-sm text-gray-500">{blockedReason}</p>
      )}

      {!editing && canEdit && !blockedReason && (
        <button
          type="button"
          onClick={startEditing}
          className="mb-4 text-sm text-primary-600 hover:text-primary-800"
        >
          Edit extracted information
        </button>
      )}

      {/* Incident statement: read-only */}
      <div className="border-t pt-4">
        <h4 className="mb-2 text-sm font-medium text-gray-700">Incident Statement</h4>
        <p className={`text-sm text-gray-600 whitespace-pre-wrap ${textClass}`}>
          {entities.incident || "No incident statement extracted"}
        </p>
        <p className="mt-1 text-xs text-gray-500" data-testid="incident-comparison">
          {incident === "same"
            ? `Same as the text of transcript version ${entities.source_version_number}.`
            : incident === "masked"
              ? `Same as transcript version ${entities.source_version_number}, except Aadhaar-like numbers, which are masked.`
              : incident === "different"
                ? `Differs from the text of transcript version ${entities.source_version_number}.`
                : "Cannot be compared: the transcript version it was extracted from is not the one shown."}{" "}
          The statement is not edited here; correct its wording through the transcript.
        </p>
      </div>

      <ExtractionDetails rawEntities={entities.raw_entities} />
    </div>
  );
}

export default EntitiesPanel;
