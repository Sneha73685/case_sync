/**
 * Register Case Page
 * Registers a case from the officer's entries, without audio. The recording
 * is attached afterwards on the case page.
 */

import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import useStore from "../store/useStore";
import { registerCase } from "../api/api";
import RegistrationFields, {
  fieldId,
  incompleteDateTimeErrors,
} from "../components/RegistrationFields";
import {
  useUnsavedChangesGuard,
  UnsavedChangesDialog,
} from "../components/UnsavedChanges";
import {
  REGISTRATION_FIELDS,
  buildCreatePayload,
  emptyRegistrationValues,
  hasRegistrationChanges,
  validateRegistration,
} from "../utils/registration";

const INITIAL_VALUES = emptyRegistrationValues();
const FIELD_ORDER = [...REGISTRATION_FIELDS, "language"];

// The first field (in form order) that has an error
const firstInvalid = (errors) => FIELD_ORDER.find((field) => errors[field]) ?? null;

function Register() {
  const navigate = useNavigate();
  const setSuccess = useStore((state) => state.setSuccess);

  const [values, setValues] = useState(INITIAL_VALUES);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  // Set synchronously, so a second click before the next render is ignored
  const submittingRef = useRef(false);
  // Field to focus once the form has re-rendered (its inputs are disabled
  // while submitting and cannot take focus until then)
  const [focusRequest, setFocusRequest] = useState(null);

  useEffect(() => {
    if (focusRequest) document.getElementById(fieldId(focusRequest.field))?.focus();
  }, [focusRequest]);

  const focusFirstInvalid = (errors) => {
    const field = firstInvalid(errors);
    if (field) setFocusRequest({ field });
  };

  const dirty = hasRegistrationChanges(INITIAL_VALUES, values);
  const { blocker, allowNavigation } = useUnsavedChangesGuard(dirty);

  const handleChange = (field, value) => {
    setValues((current) => ({ ...current, [field]: value }));
    // A corrected field no longer shows its old error
    setErrors((current) => {
      if (!current[field]) return current;
      const next = { ...current };
      delete next[field];
      return next;
    });
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submittingRef.current) return;

    const clientErrors = {
      ...validateRegistration(values),
      ...incompleteDateTimeErrors(),
    };
    setErrors(clientErrors);
    if (Object.keys(clientErrors).length > 0) {
      setFormError("Please correct the highlighted fields.");
      focusFirstInvalid(clientErrors);
      return;
    }

    submittingRef.current = true;
    setSubmitting(true);
    setFormError(null);

    try {
      const created = await registerCase(buildCreatePayload(values));
      setSuccess(
        "Case registered. Attach the complaint recording to continue.",
      );
      // The form has been saved: leaving it is not a loss. replace: the
      // Back button does not return to a filled-in form.
      allowNavigation();
      navigate(`/review/${created.id}`, { replace: true });
    } catch (error) {
      submittingRef.current = false;
      setSubmitting(false);

      const serverErrors = {};
      for (const [field, message] of Object.entries(error.fieldErrors || {})) {
        if (FIELD_ORDER.includes(field)) serverErrors[field] = message;
      }
      setErrors(serverErrors);

      if (Object.keys(serverErrors).length > 0) {
        setFormError(
          "The case was not registered. Please correct the highlighted fields.",
        );
        focusFirstInvalid(serverErrors);
      } else {
        setFormError(`The case was not registered. ${error.message}`);
      }
    }
  };

  return (
    <div className="max-w-4xl mx-auto px-4 py-8">
      <UnsavedChangesDialog
        blocker={blocker}
        message="This registration has not been saved. If you leave this page, what you entered will be lost."
      />

      <div className="mb-8">
        <h1 className="text-3xl font-bold text-gray-900 mb-2">Register a New Case</h1>
        <p className="text-gray-600">
          Enter the details known at registration. Only the police station and
          the complainant&apos;s name are required. You will attach the
          complaint recording on the next page.
        </p>
      </div>

      <form onSubmit={handleSubmit} noValidate aria-describedby="registration-status">
        <RegistrationFields
          values={values}
          errors={errors}
          onChange={handleChange}
          includeLanguage
          disabled={submitting}
        />

        <div className="mt-6 flex flex-wrap items-center justify-between gap-4">
          <div id="registration-status" role="alert" className="text-sm text-red-600">
            {formError}
          </div>
          <div className="flex items-center space-x-3 ml-auto">
            <Link to="/dashboard" className="btn btn-secondary">
              Cancel
            </Link>
            <button
              type="submit"
              disabled={submitting}
              className="btn btn-primary disabled:opacity-50"
            >
              {submitting ? "Registering…" : "Register case"}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

export default Register;
