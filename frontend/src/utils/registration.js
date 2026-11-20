/**
 * Case registration: field definitions, validation and request payloads.
 *
 * The rules mirror the backend exactly (backend/schemas/schemas.py,
 * _RegistrationFields). Nothing here is stricter than the server: the server
 * remains the authority, and anything it still refuses is shown next to the
 * field it names.
 */

// Maximum lengths, as REGISTRATION_MAX_LENGTHS in the backend
export const MAX_LENGTHS = {
  official_fir_number: 64,
  police_station: 255,
  district: 255,
  complainant_name: 255,
  complainant_address: 1000,
  complainant_phone: 20,
  incident_location: 1000,
  incident_description: 10000,
  registering_officer_label: 255,
};

export const REQUIRED_FIELDS = ["complainant_name", "police_station"];

// Every registration field the form edits, in display order (also the order
// in which the first invalid field is looked for)
export const FIELD_GROUPS = [
  {
    title: "Police station details",
    fields: [
      "police_station",
      "district",
      "official_fir_number",
      "registering_officer_label",
    ],
  },
  {
    title: "Complainant details",
    fields: ["complainant_name", "complainant_phone", "complainant_address"],
  },
  {
    title: "Incident details",
    fields: [
      "incident_date",
      "incident_time",
      "incident_location",
      "incident_description",
    ],
  },
];

export const REGISTRATION_FIELDS = FIELD_GROUPS.flatMap((group) => group.fields);

export const FIELD_LABELS = {
  police_station: "Police station",
  district: "District",
  official_fir_number: "Official FIR number",
  registering_officer_label: "Registering officer",
  complainant_name: "Complainant name",
  complainant_phone: "Phone number",
  complainant_address: "Address",
  incident_date: "Date of incident",
  incident_time: "Time of incident",
  incident_location: "Place of incident",
  incident_description: "Description of incident",
  language: "Statement language",
};

// Same pattern as PHONE_PATTERN in the backend (matched against the whole value)
export const PHONE_PATTERN = /^\+?[0-9](?:[0-9 -]*[0-9])?$/;
const DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const TIME_PATTERN = /^(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?$/;

// The characters Python's str.strip() removes. JavaScript's trim() uses a
// different set (it strips U+FEFF but not U+001C-U+001F or U+0085), so it
// would not give the value the server stores.
const PY_WHITESPACE =
  "\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
const PY_STRIP = new RegExp(`^[${PY_WHITESPACE}]+|[${PY_WHITESPACE}]+$`, "g");

export const pyStrip = (value) => value.replace(PY_STRIP, "");

// Length as Python counts it (code points, not UTF-16 units)
const pyLength = (value) => [...value].length;

/** A real calendar date in YYYY-MM-DD form (years 0001-9999). */
export function isValidDate(value) {
  const match = DATE_PATTERN.exec(value);
  if (!match) return false;
  const [year, month, day] = match.slice(1).map(Number);
  if (year < 1 || month < 1 || month > 12 || day < 1) return false;
  const date = new Date(Date.UTC(2000, 0, 1));
  date.setUTCFullYear(year, month - 1, day);
  return date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

/** A clock time HH:MM, HH:MM:SS or HH:MM:SS.ffffff, without a timezone. */
export function isValidTime(value) {
  const match = TIME_PATTERN.exec(value);
  if (!match) return false;
  const [hour, minute, second = "0"] = match.slice(1);
  return Number(hour) < 24 && Number(minute) < 60 && Number(second) < 60;
}

const MESSAGES = {
  required: "This field is required.",
  length: (limit) => `Must be at most ${limit.toLocaleString("en-IN")} characters.`,
  phone:
    "Use digits only, with an optional leading + and spaces or hyphens between digits.",
  date: "Enter a valid date (YYYY-MM-DD).",
  time: "Enter a valid time (HH:MM or HH:MM:SS).",
};

/**
 * Check form values (strings, "" when empty) the way the server would.
 * Returns { field: message } for every invalid field; empty when valid.
 * Blank optional fields are valid: they mean "not given".
 */
export function validateRegistration(values) {
  const errors = {};

  for (const field of REGISTRATION_FIELDS) {
    const raw = values[field] ?? "";

    if (field === "incident_date" || field === "incident_time") {
      // Sent as entered, never trimmed (the server does not trim them)
      if (raw === "") continue;
      const valid = field === "incident_date" ? isValidDate(raw) : isValidTime(raw);
      if (!valid) errors[field] = MESSAGES[field === "incident_date" ? "date" : "time"];
      continue;
    }

    const value = pyStrip(raw);
    if (value === "") {
      if (REQUIRED_FIELDS.includes(field)) errors[field] = MESSAGES.required;
      continue;
    }
    if (pyLength(value) > MAX_LENGTHS[field]) {
      errors[field] = MESSAGES.length(MAX_LENGTHS[field]);
      continue;
    }
    if (field === "complainant_phone" && !PHONE_PATTERN.test(value)) {
      errors[field] = MESSAGES.phone;
    }
  }

  return errors;
}

// One field's value as it is sent: trimmed text, or null when blank
function normalise(field, raw) {
  const value =
    field === "incident_date" || field === "incident_time"
      ? (raw ?? "")
      : pyStrip(raw ?? "");
  return value === "" ? null : value;
}

/**
 * Body of POST /api/review/cases. Blank optional fields are left out.
 */
export function buildCreatePayload(values) {
  const payload = { language: values.language === "hi" ? "hi" : "en" };
  for (const field of REGISTRATION_FIELDS) {
    const value = normalise(field, values[field]);
    if (value !== null) payload[field] = value;
  }
  return payload;
}

/**
 * Body of PATCH /api/review/case/{id}: only the fields that differ from the
 * values the form started with. An optional field that was emptied is sent
 * as null, which clears it. Language is never sent (it cannot be changed).
 */
export function buildUpdatePayload(initialValues, values) {
  const payload = {};
  for (const field of REGISTRATION_FIELDS) {
    const before = normalise(field, initialValues[field]);
    const after = normalise(field, values[field]);
    if (before !== after) payload[field] = after;
  }
  return payload;
}

/** Empty form values for a new registration. */
export function emptyRegistrationValues() {
  const values = { language: "en" };
  for (const field of REGISTRATION_FIELDS) values[field] = "";
  return values;
}

/**
 * Form values for a stored case. A stored time "14:30:00" is shown as
 * "14:30", which is the same time.
 */
export function registrationValuesFromCase(caseData) {
  const values = {};
  for (const field of REGISTRATION_FIELDS) {
    const stored = caseData?.[field];
    values[field] = stored == null ? "" : String(stored);
  }
  values.incident_time = values.incident_time.replace(/^(\d{2}:\d{2}):00$/, "$1");
  return values;
}

/** True when any field differs from the values the form started with. */
export function hasRegistrationChanges(initialValues, values) {
  return [...REGISTRATION_FIELDS, "language"].some(
    (field) => (initialValues[field] ?? "") !== (values[field] ?? ""),
  );
}

/**
 * Optional values for POST /api/fir/generate/{id} taken from a registered
 * case. The endpoint accepts only these three; values not recorded are left
 * out, so the draft falls back to its usual content for them.
 */
export function firGenerationOverrides(caseData) {
  if (!caseData?.registered_at) return {};
  const overrides = {};
  for (const field of ["complainant_name", "complainant_address", "police_station"]) {
    if (caseData[field]) overrides[field] = caseData[field];
  }
  return overrides;
}
