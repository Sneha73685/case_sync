/**
 * Attach the complaint recording to a case that has none (a case registered
 * without audio). The server stores it and answers at once (202); it is then
 * transcribed and the information extracted in the background, and the case
 * page shows the progress (components/ProcessingStatus.jsx). Generating the
 * FIR draft stays a separate, explicit action.
 */

import { useState } from "react";
import useStore from "../store/useStore";
import { uploadAudioToCase } from "../api/api";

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
 */
function AttachRecording({ caseId, onRefresh }) {
  const setSuccess = useStore((state) => state.setSuccess);
  const setError = useStore((state) => state.setError);

  const [file, setFile] = useState(null);
  const [fileError, setFileError] = useState(null);
  const [uploadError, setUploadError] = useState(null);
  const [uploading, setUploading] = useState(false);

  const handleSelect = (event) => {
    const selected = event.target.files?.[0] || null;
    setUploadError(null);
    const problem = selected ? checkAudioFile(selected) : null;
    setFileError(problem);
    setFile(problem ? null : selected);
  };

  const handleUpload = async () => {
    if (!file || uploading) return;
    setUploading(true);
    setUploadError(null);

    try {
      // 202: stored and queued. Reloading the case shows it as queued, and
      // the case page follows the processing from there.
      await uploadAudioToCase(caseId, file);
      await onRefresh();
      setSuccess(ATTACHED_NOTICE);
    } catch (error) {
      // The server may have stored the recording although the answer did
      // not arrive (for example after a timeout): reload the case first and
      // report what is actually stored.
      const detail = await onRefresh();
      if (detail?.transcript || detail?.case?.processing_status) {
        setSuccess(
          "The recording was stored, although the server's answer did not arrive. This page shows how its processing is going.",
        );
      } else {
        setUploadError(error.message);
        setError(error.message);
      }
    } finally {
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
          WAV, MP3, M4A, WebM, OGG, FLAC or MP4, up to 50MB.
        </p>
      </div>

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
        disabled={!file || uploading}
        className="btn btn-primary disabled:opacity-50"
      >
        {uploading
          ? "Uploading the recording…"
          : uploadError
            ? "Retry attaching recording"
            : "Attach recording"}
      </button>
    </div>
  );
}

export default AttachRecording;
