/**
 * Registration details of a registered case, with an editor that is offered
 * only while the registration can still be changed (no FIR draft yet, case
 * not approved). Shown only for cases that were registered: a case created
 * by the audio-first upload has no registration and none is inferred.
 */

import { useEffect, useState } from "react";
import useStore from "../store/useStore";
import { updateRegistration } from "../api/api";
import RegistrationFields, { fieldId, incompleteDateTimeErrors } from "./RegistrationFields";
import {
  FIELD_GROUPS,
  FIELD_LABELS,
  REGISTRATION_FIELDS,
  buildUpdatePayload,
  hasRegistrationChanges,
  registrationValuesFromCase,
  validateRegistration,
} from "../utils/registration";

function displayValue(field, value) {
  if (value == null || value === "") return null;
  if (field === "incident_time") return String(value).replace(/^(\d{2}:\d{2}):00$/, "$1");
  return String(value);
}

/**
 * @param {Object} caseData - The case as returned by the server
 * @param {boolean} canEdit - The registration may still be changed
 * @param {string} lockedReason - Why it cannot be changed (when !canEdit)
 * @param {Function} onRefresh - Reloads the case
 * @param {Function} onEditingChange - (hasUnsavedChanges) for the page's leave guard
 * @param {Function} formatDate - The page's date formatter
 */
function RegistrationCard({ caseData, canEdit, lockedReason, onRefresh, onEditingChange, formatDate }) {
  const setSuccess = useStore((state) => state.setSuccess);
  const setError = useStore((state) => state.setError);

  const [editing, setEditing] = useState(false);
  const [initialValues, setInitialValues] = useState(null);
  const [values, setValues] = useState(null);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [saving, setSaving] = useState(false);
  // Field to focus once the form has re-rendered (its inputs are disabled
  // while saving and cannot take focus until then)
  const [focusRequest, setFocusRequest] = useState(null);

  useEffect(() => {
    if (focusRequest) document.getElementById(fieldId(focusRequest.field))?.focus();
  }, [focusRequest]);

  const stopEditing = () => {
    setEditing(false);
    setErrors({});
    setFormError(null);
    onEditingChange(false);
  };

  const startEditing = () => {
    const start = registrationValuesFromCase(caseData);
    setInitialValues(start);
    setValues(start);
    setErrors({});
    setFormError(null);
    setEditing(true);
  };

  const handleChange = (field, value) => {
    const next = { ...values, [field]: value };
    setValues(next);
    onEditingChange(hasRegistrationChanges(initialValues, next));
    if (errors[field]) {
      const rest = { ...errors };
      delete rest[field];
      setErrors(rest);
    }
  };

  const focusFirst = (found) => {
    const field = REGISTRATION_FIELDS.find((name) => found[name]);
    if (field) setFocusRequest({ field });
  };

  const handleSave = async (event) => {
    event.preventDefault();
    if (saving) return;

    const clientErrors = {
      ...validateRegistration(values),
      ...incompleteDateTimeErrors(),
    };
    setErrors(clientErrors);
    if (Object.keys(clientErrors).length > 0) {
      setFormError("Please correct the highlighted fields.");
      focusFirst(clientErrors);
      return;
    }

    const changes = buildUpdatePayload(initialValues, values);
    if (Object.keys(changes).length === 0) {
      stopEditing();
      return;
    }

    setSaving(true);
    setFormError(null);
    try {
      await updateRegistration(caseData.id, changes);
      stopEditing();
      await onRefresh();
      setSuccess("Registration details updated.");
    } catch (error) {
      const serverErrors = {};
      for (const [field, message] of Object.entries(error.fieldErrors || {})) {
        if (REGISTRATION_FIELDS.includes(field)) serverErrors[field] = message;
      }
      setErrors(serverErrors);
      if (Object.keys(serverErrors).length > 0) {
        setFormError("Nothing was saved. Please correct the highlighted fields.");
        focusFirst(serverErrors);
      } else {
        // Refused for the state of the case (an FIR draft now exists, or it
        // was approved): show the case as it is stored. The typed values
        // stay in the editor.
        setFormError(`Nothing was saved. ${error.message}`);
        setError(error.message);
        if (error.status === 400 || error.status === 409) await onRefresh();
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="card">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-lg font-semibold text-gray-900">Registration</h3>
        {!editing && canEdit && (
          <button
            onClick={startEditing}
            aria-label="Edit registration"
            className="text-sm text-primary-600 hover:text-primary-800"
          >
            Edit
          </button>
        )}
      </div>

      {editing ? (
        <form onSubmit={handleSave} noValidate>
          {!canEdit && lockedReason && (
            <p className="mb-3 text-sm text-yellow-700" role="status">
              {lockedReason}
            </p>
          )}
          <RegistrationFields
            values={values}
            errors={errors}
            onChange={handleChange}
            disabled={saving}
            framed={false}
          />
          {formError && (
            <p className="mt-3 text-sm text-red-600" role="alert">
              {formError}
            </p>
          )}
          <div className="mt-4 flex space-x-2">
            <button type="submit" disabled={saving} className="btn btn-primary disabled:opacity-50">
              {saving ? "Saving…" : "Save registration"}
            </button>
            <button type="button" onClick={stopEditing} disabled={saving} className="btn btn-secondary">
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <>
          <dl className="space-y-3 text-sm">
            {FIELD_GROUPS.flatMap((group) => group.fields).map((field) => {
              const value = displayValue(field, caseData[field]);
              return (
                <div key={field}>
                  <dt className="font-medium text-gray-700">{FIELD_LABELS[field]}</dt>
                  <dd
                    className={`whitespace-pre-wrap break-words ${
                      value ? "text-gray-900" : "text-gray-400 italic"
                    } ${caseData.language === "hi" ? "font-hindi" : ""}`}
                  >
                    {value ?? "Not recorded"}
                  </dd>
                </div>
              );
            })}
          </dl>
          <p className="mt-4 text-xs text-gray-500">
            Registered: {formatDate(caseData.registered_at)}
          </p>
          {!canEdit && lockedReason && (
            <p className="mt-2 text-xs text-gray-500">{lockedReason}</p>
          )}
        </>
      )}
    </div>
  );
}

export default RegistrationCard;
