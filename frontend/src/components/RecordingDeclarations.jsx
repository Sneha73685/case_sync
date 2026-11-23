/**
 * The officer's declarations required with every recording upload (C7): that
 * the complainant consented to the recording, and the language it is in.
 * Shared by a new upload (pages/Upload.jsx) and attaching a recording to a
 * registered case (components/AttachRecording.jsx).
 *
 * The declared language is the officer's statement about the recording. It
 * is separate from the language detected by speech recognition and from the
 * language that selects the FIR template (the case's `language`).
 */

// The values the server accepts for declared_language (hi, en, mixed)
export const DECLARED_LANGUAGE_OPTIONS = Object.freeze([
  { value: "hi", label: "Hindi" },
  { value: "en", label: "English" },
  { value: "mixed", label: "Mixed Hindi-English" },
]);

export const MAX_RECORDING_MINUTES = 10; // the server's MAX_AUDIO_DURATION_SECONDS

export const CONSENT_STATEMENT =
  "I confirm that the person whose statement is recorded has been informed and has " +
  "consented to the recording and its use for preparing the FIR.";

export const CONSENT_PURPOSE =
  "A recording is accepted only with this confirmation. CaseSync stores it with your " +
  "name and the time, so the case shows who confirmed consent and when.";

/**
 * The declared language suggested by a case's registration language: only
 * "hi". The registration form starts at English and the server defaults to
 * English when no language is sent, so a stored "en" cannot be told apart
 * from a language nobody chose; "hi" is stored only when it was chosen.
 * Anything else (English, missing, unknown) suggests nothing, and "mixed"
 * is never suggested: the officer must choose.
 */
export function declaredLanguageFromRegistration(language) {
  return language === "hi" ? "hi" : "";
}

export const isDeclaredLanguage = (value) =>
  DECLARED_LANGUAGE_OPTIONS.some((option) => option.value === value);

/** What is still missing before a recording can be uploaded, as short phrases. */
export function missingForUpload({ file, consent, declaredLanguage }) {
  const missing = [];
  if (!file) missing.push("choose a recording");
  if (consent !== true) missing.push("confirm the recording consent");
  if (!isDeclaredLanguage(declaredLanguage)) missing.push("choose the language of the recording");
  return missing;
}

// axios's own text for a response without a readable message
const isGenericMessage = (message) =>
  !message || /^Request failed with status code \d+$/.test(message);

/**
 * The text shown for a failed upload. Only the server's own message (as
 * read by api.js) or a fixed text is shown, never a raw exception.
 */
export function uploadErrorMessage(error) {
  const message = typeof error?.message === "string" ? error.message.trim() : "";
  if (error?.status === 413) {
    return isGenericMessage(message)
      ? "The file is too large to upload. Maximum size: 50MB. Nothing was stored."
      : message;
  }
  if (error?.status === 422) {
    return isGenericMessage(message)
      ? `The recording was not accepted. Use an undamaged audio file in a supported format, at most ${MAX_RECORDING_MINUTES} minutes long. Nothing was stored.`
      : `The recording was not accepted: ${message}`;
  }
  return message || "The recording could not be uploaded.";
}

/**
 * @param {string} idPrefix - Makes the field ids unique on the page
 * @param {boolean} consent
 * @param {Function} onConsentChange - Called with the new boolean
 * @param {string} declaredLanguage - "", "hi", "en" or "mixed"
 * @param {Function} onLanguageChange - Called with the new value
 * @param {boolean} prefilled - The language was suggested from the registration
 * @param {boolean} disabled
 */
function RecordingDeclarations({
  idPrefix,
  consent,
  onConsentChange,
  declaredLanguage,
  onLanguageChange,
  prefilled = false,
  disabled = false,
}) {
  const consentId = `${idPrefix}-consent`;
  const languageId = `${idPrefix}-declared-language`;

  return (
    <fieldset className="space-y-4 text-left" disabled={disabled}>
      <legend className="sr-only">Recording declarations</legend>

      <div>
        <label htmlFor={languageId} className="block text-sm font-medium text-gray-700 mb-1">
          Language of the recording <span aria-hidden="true">*</span>
        </label>
        <select
          id={languageId}
          name="declared_language"
          value={declaredLanguage}
          onChange={(event) => onLanguageChange(event.target.value)}
          required
          aria-describedby={`${languageId}-hint`}
          className="input"
        >
          <option value="" disabled>
            Choose the language…
          </option>
          {DECLARED_LANGUAGE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <p id={`${languageId}-hint`} className="mt-1 text-xs text-gray-500">
          {prefilled
            ? "Suggested from the language recorded at registration. Change it if the statement is in another language or mixes Hindi and English."
            : "The language the statement is spoken in, as you know it. Speech recognition detects the language separately."}
        </p>
      </div>

      <div>
        <div className="flex items-start gap-2">
          <input
            id={consentId}
            type="checkbox"
            name="consent"
            checked={consent}
            onChange={(event) => onConsentChange(event.target.checked)}
            required
            aria-describedby={`${consentId}-purpose`}
            className="mt-1 h-4 w-4 flex-shrink-0"
          />
          <label htmlFor={consentId} className="text-sm text-gray-800">
            {CONSENT_STATEMENT}
          </label>
        </div>
        <p id={`${consentId}-purpose`} className="mt-1 ml-6 text-xs text-gray-500">
          {CONSENT_PURPOSE}
        </p>
      </div>
    </fieldset>
  );
}

export default RecordingDeclarations;
