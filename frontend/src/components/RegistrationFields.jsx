/**
 * The registration form fields, in three groups. Used by the registration
 * page and by the registration editor on the case page.
 */

import { FIELD_GROUPS, FIELD_LABELS, MAX_LENGTHS, REQUIRED_FIELDS } from "../utils/registration";

// Element id of a field's input (used for labels and to focus it)
export const fieldId = (field) => `registration-${field}`;

/**
 * Date and time inputs that hold a partly typed value. The browser reports
 * such a field's value as "" (badInput), which would otherwise be sent as
 * "not given" and lose what the officer typed. Returns { field: message }.
 */
export function incompleteDateTimeErrors() {
  const errors = {};
  for (const field of ["incident_date", "incident_time"]) {
    if (document.getElementById(fieldId(field))?.validity?.badInput) {
      errors[field] =
        field === "incident_date"
          ? "The date is incomplete. Complete it or clear it."
          : "The time is incomplete. Complete it or clear it.";
    }
  }
  return errors;
}

const HINTS = {
  official_fir_number:
    "Only if an FIR number has already been issued. CaseSync never generates one.",
  registering_officer_label:
    "Free text for the record. It is not verified and does not identify anyone in the system.",
  complainant_phone: "Digits, with an optional leading + and spaces or hyphens.",
  incident_description:
    "As recorded by the officer. It is kept separately from any transcript.",
  language:
    "Provisional. Replaced by the language detected when the recording is attached.",
};

const TEXTAREA_FIELDS = new Set([
  "complainant_address",
  "incident_location",
  "incident_description",
]);

const INPUT_TYPES = {
  complainant_phone: "tel",
  incident_date: "date",
  incident_time: "time",
};

function Field({ field, value, error, onChange, disabled }) {
  const id = fieldId(field);
  const required = REQUIRED_FIELDS.includes(field);
  const hint = HINTS[field];
  const limit = MAX_LENGTHS[field];
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`]
    .filter(Boolean)
    .join(" ");

  const common = {
    id,
    name: field,
    value,
    disabled,
    onChange: (event) => onChange(field, event.target.value),
    "aria-invalid": error ? "true" : undefined,
    "aria-required": required ? "true" : undefined,
    "aria-describedby": describedBy || undefined,
    className: `${TEXTAREA_FIELDS.has(field) ? "textarea" : "input"} ${
      error ? "border-red-500" : ""
    } ${field === "incident_description" ? "h-32" : TEXTAREA_FIELDS.has(field) ? "h-20" : ""}`,
  };

  return (
    <div className={TEXTAREA_FIELDS.has(field) ? "md:col-span-2" : ""}>
      <label htmlFor={id} className="block text-sm font-medium text-gray-700 mb-1">
        {FIELD_LABELS[field]}
        {required ? (
          <span className="text-red-600"> (required)</span>
        ) : (
          <span className="font-normal text-gray-400"> (optional)</span>
        )}
      </label>
      {TEXTAREA_FIELDS.has(field) ? (
        <textarea {...common} />
      ) : (
        <input type={INPUT_TYPES[field] || "text"} {...common} />
      )}
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-xs text-gray-500">
          {hint}
          {field === "incident_description" &&
            ` Up to ${limit.toLocaleString("en-IN")} characters.`}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1 text-sm text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}

/**
 * @param {Object} values - Form values (strings)
 * @param {Object} errors - { field: message }
 * @param {Function} onChange - (field, value)
 * @param {boolean} includeLanguage - Show the provisional language (new cases only)
 * @param {boolean} disabled - Disable every input (while saving)
 * @param {boolean} framed - Each group in its own card (false inside a card)
 */
function RegistrationFields({
  values,
  errors,
  onChange,
  includeLanguage,
  disabled,
  framed = true,
}) {
  return (
    <div className="space-y-6">
      {FIELD_GROUPS.map((group) => (
        <fieldset key={group.title} className={framed ? "card" : ""} disabled={disabled}>
          <legend className="sr-only">{group.title}</legend>
          <h2
            className={`font-semibold text-gray-900 mb-4 ${framed ? "text-lg" : "text-base"}`}
            aria-hidden="true"
          >
            {group.title}
          </h2>
          <div className="grid md:grid-cols-2 gap-4">
            {group.fields.map((field) => (
              <Field
                key={field}
                field={field}
                value={values[field] ?? ""}
                error={errors[field]}
                onChange={onChange}
                disabled={disabled}
              />
            ))}
            {includeLanguage && group.title === "Complainant details" && (
              <div>
                <label
                  htmlFor={fieldId("language")}
                  className="block text-sm font-medium text-gray-700 mb-1"
                >
                  {FIELD_LABELS.language}
                </label>
                <select
                  id={fieldId("language")}
                  name="language"
                  value={values.language}
                  onChange={(event) => onChange("language", event.target.value)}
                  aria-describedby={`${fieldId("language")}-hint ${
                    errors.language ? `${fieldId("language")}-error` : ""
                  }`.trim()}
                  className="input"
                >
                  <option value="en">English</option>
                  <option value="hi">Hindi</option>
                </select>
                <p id={`${fieldId("language")}-hint`} className="mt-1 text-xs text-gray-500">
                  {HINTS.language}
                </p>
                {errors.language && (
                  <p id={`${fieldId("language")}-error`} className="mt-1 text-sm text-red-600">
                    {errors.language}
                  </p>
                )}
              </div>
            )}
          </div>
        </fieldset>
      ))}
    </div>
  );
}

export default RegistrationFields;
