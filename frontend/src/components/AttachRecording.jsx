/**
 * Attach the complaint recording to a case that has none (a case registered
 * without audio). The server stores it and answers at once (202); it is then
 * transcribed and the information extracted in the background, and the case
 * page shows the progress (components/ProcessingStatus.jsx). Generating the
 * FIR draft stays a separate, explicit action.
 */

import { useRef, useState } from "react";
import useStore from "../store/useStore";
import { uploadAudioToCase } from "../api/api";
import RecordingDeclarations, {
  MAX_RECORDING_MINUTES,
  declaredLanguageFromRegistration,
  missingForUpload,
  uploadErrorMessage,
} from "./RecordingDeclarations";

// The extensions the backend accepts (upload.py, _validated_audio). The
// check is by extension, as on the server; the browser's MIME type for the
// same file differs between systems.
export const AUDIO_EXTENSIONS = [".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac", ".mp4"];
const MAX_SIZE_BYTES = 50 * 1024 * 1024; // the server's default MAX_UPLOAD_SIZE

export function checkAudioFile(file) {
  if (!file?.name) return "The file has no name.";
  const dot = file.name.lastIndexOf(".");
  const extension = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!AUDIO_EXTENSIONS.includes(extension)) {
    return `Unsupported file format. Allowed: ${AUDIO_EXTENSIONS.join(", ")}`;
  }
  if (file.size > MAX_SIZE_BYTES) return "File too large. Maximum size: 50MB";
  return null;
}

export const ATTACHED_NOTICE =
  "Recording attached. It is being transcribed in the background, and the information will " +
  "be extracted next. This page shows the progress.";

/**
 * @param {string} caseId - Case UUID
 * @param {Function} onRefresh - Reloads the case; resolves to the case detail, or null
 * @param {string|null} registeredLanguage - The case's registration language
 *   (only "hi" suggests the declared language: a stored "en" may be the
 *   registration default rather than a choice; anything else suggests none)
 */
function AttachRecording({ caseId, onRefresh, registeredLanguage = null }) {
  const setSuccess = useStore((state) => state.setSuccess);
  const setError = useStore((state) => state.setError);

  const [file, setFile] = useState(null);
  const [fileError, setFileError] = useState(null);
  const [uploadError, setUploadError] = useState(null);
  const [uploading, setUploading] = useState(false);
  // Set synchronously: a second press before the next render uploads nothing
  const sending = useRef(false);
  // The officer's declarations. Consent is never assumed; the language is
  // suggested only when the registration shows it was chosen (Hindi).
  const suggestedLanguage = declaredLanguageFromRegistration(registeredLanguage);
  const [consent, setConsent] = useState(false);
  const [declaredLanguage, setDeclaredLanguage] = useState(suggestedLanguage);

  const missing = missingForUpload({ file, consent, declaredLanguage });
  const ready = missing.length === 0;

  const handleSelect = (event) => {
    const selected = event.target.files?.[0] || null;
    setUploadError(null);
    const problem = selected ? checkAudioFile(selected) : null;
    setFileError(problem);
    // Consent confirmed for one recording does not carry over to another
    if (file) setConsent(false);
    setFile(problem ? null : selected);
  };

  const handleUpload = async () => {
    if (!ready || sending.current) return;
    sending.current = true;
    setUploading(true);
    setUploadError(null);

    try {
      // 202: stored and queued. Reloading the case shows it as queued, and
      // the case page follows the processing from there.
      await uploadAudioToCase(caseId, file, { consent, declaredLanguage });
      await onRefresh();
      setSuccess(ATTACHED_NOTICE);
    } catch (error) {
      // The server may have stored the recording although the answer did
      // not arrive (a timeout or a server error): reload the case first and
      // report what is actually stored. A refusal (4xx) stored nothing.
      const detail = await onRefresh();
      const answerLost = error?.status == null || error.status >= 500;
      const processing = detail?.case?.processing_status;
      // A case whose earlier recording was lost is "failed" before and
      // after a refused attempt: that is not a stored recording
      const lostBefore =
        processing === "failed" && detail?.case?.processing_error_code === "audio_missing";
      if (answerLost && (detail?.transcript || (processing && !lostBefore))) {
        setSuccess(
          "The recording was stored, although the server's answer did not arrive. This page shows how its processing is going.",
        );
      } else {
        const message = uploadErrorMessage(error);
        setUploadError(message);
        setError(message);
      }
    } finally {
      sending.current = false;
      setUploading(false);
    }
  };

  return (
    <div className="space-y-3">
      <p className="text-sm text-gray-600">
        No recording has been attached to this case yet. Attach the complaint
        recording to transcribe it. A case has one recording, and it cannot be
        replaced once attached.
      </p>

      <div>
        <label htmlFor="attach-recording" className="block text-sm font-medium text-gray-700 mb-1">
          Complaint recording
        </label>
        <input
          id="attach-recording"
          type="file"
          accept={AUDIO_EXTENSIONS.join(",")}
          onChange={handleSelect}
          disabled={uploading}
          aria-describedby="attach-recording-hint"
          className="block w-full text-sm text-gray-700 file:mr-3 file:rounded-md file:border file:border-gray-300 file:bg-white file:px-3 file:py-1 file:text-sm file:font-medium file:text-gray-700 hover:file:bg-gray-50"
        />
        <p id="attach-recording-hint" className="mt-1 text-xs text-gray-500">
          WAV, MP3, M4A, WebM, OGG, FLAC or MP4, up to 50MB and {MAX_RECORDING_MINUTES} minutes.
        </p>
      </div>

      <RecordingDeclarations
        idPrefix="attach"
        consent={consent}
        onConsentChange={setConsent}
        declaredLanguage={declaredLanguage}
        onLanguageChange={setDeclaredLanguage}
        prefilled={suggestedLanguage !== "" && declaredLanguage === suggestedLanguage}
        disabled={uploading}
      />

      {fileError && (
        <p className="text-sm text-red-600" role="alert">
          {fileError}
        </p>
      )}
      {uploadError && (
        <p className="text-sm text-red-600" role="alert">
          Attaching the recording failed: {uploadError}
        </p>
      )}

      <button
        onClick={handleUpload}
        disabled={!ready || uploading}
        aria-describedby={ready || uploading ? undefined : "attach-missing"}
        className="btn btn-primary disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {uploading
          ? "Uploading the recording…"
          : uploadError
            ? "Retry attaching recording"
            : "Attach recording"}
      </button>
      {!ready && !uploading && (
        <p id="attach-missing" className="text-sm text-gray-600">
          Before attaching: {missing.join("; ")}.
        </p>
      )}
    </div>
  );
}

export default AttachRecording;
