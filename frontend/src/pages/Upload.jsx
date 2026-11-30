/**
 * Upload Page Component (audio-first)
 * Uploads a recording as a new, unregistered case. The server stores it and
 * answers at once (202); the recording is then transcribed and the
 * information extracted in the background, and the case page, which opens
 * straight away, shows the progress. Generating the FIR draft stays the
 * officer's own action on the case page, as for a registered case
 * (components/AttachRecording.jsx).
 */

import { useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router-dom";
import useStore from "../store/useStore";
import { uploadAudio } from "../api/api";
// The same file check as attaching a recording to a registered case: the
// extensions the backend accepts, and its size limit
import { AUDIO_EXTENSIONS, checkAudioFile } from "../components/AttachRecording";
import RecordingDeclarations, {
  MAX_RECORDING_MINUTES,
  missingForUpload,
  uploadErrorMessage,
} from "../components/RecordingDeclarations";

export const QUEUED_NOTICE =
  "Recording uploaded. It is being transcribed in the background, and the information will be " +
  "extracted next; this page shows the progress. Check both when they are ready. The FIR draft " +
  "is generated only when you choose to.";

function Upload() {
  const navigate = useNavigate();
  const { setCurrentCase, setError, setSuccess, reset } = useStore();

  // Local state
  const [file, setFile] = useState(null);
  const [dragActive, setDragActive] = useState(false);
  // The officer's declarations: never assumed. A new case has no
  // registration, so there is no language to suggest.
  const [consent, setConsent] = useState(false);
  const [declaredLanguage, setDeclaredLanguage] = useState("");
  // Only the upload itself is waited for: nothing is transcribed meanwhile
  const [sending, setSending] = useState(false);
  // Set synchronously: a second press before the next render uploads nothing
  const uploading = useRef(false);

  // Handle file selection
  const handleFileSelect = useCallback(
    (selectedFile) => {
      if (!selectedFile) return;

      // By extension, as on the server (the browser's MIME type for the
      // same file differs between systems)
      const problem = checkAudioFile(selectedFile);
      if (problem) {
        setError(problem);
        return;
      }

      // Consent confirmed for one recording does not carry over to another
      if (file) setConsent(false);
      setFile(selectedFile);
    },
    [file, setError],
  );

  // Handle drag events
  const handleDrag = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  }, []);

  // Handle file drop
  const handleDrop = useCallback(
    (e) => {
      e.preventDefault();
      e.stopPropagation();
      setDragActive(false);

      if (e.dataTransfer.files && e.dataTransfer.files[0]) {
        handleFileSelect(e.dataTransfer.files[0]);
      }
    },
    [handleFileSelect],
  );

  // Handle file input change
  const handleChange = useCallback(
    (e) => {
      if (e.target.files && e.target.files[0]) {
        handleFileSelect(e.target.files[0]);
      }
    },
    [handleFileSelect],
  );

  // Upload, then open the case page as soon as the server has accepted the
  // recording (202). Transcription and extraction run in the background.
  const missing = missingForUpload({ file, consent, declaredLanguage });
  const ready = missing.length === 0;

  const handleUpload = async () => {
    if (!ready || uploading.current) return;
    uploading.current = true;
    setSending(true);

    try {
      const accepted = await uploadAudio(file, { consent, declaredLanguage });
      // Only an accepted, queued recording (202) opens a case page
      if (!accepted?.case_id) {
        throw new Error("The server did not confirm that the recording was stored.");
      }

      // The case page loads the case again; this is only what is known now
      setCurrentCase({
        id: accepted.case_id,
        status: "DRAFT",
        processing_status: accepted.processing_status,
      });
      setFile(null);
      setSuccess(QUEUED_NOTICE);
      navigate(`/review/${accepted.case_id}`);
    } catch (error) {
      // Nothing was accepted: the officer stays here and can try again
      setError(uploadErrorMessage(error));
    } finally {
      uploading.current = false;
      setSending(false);
    }
  };

  // Clear current file
  const handleClear = () => {
    setFile(null);
    setConsent(false);
    reset();
  };

  const [guideOpen, setGuideOpen] = useState(true);

  const recordingGuide = [
    {
      step: 1,
      field: "Your Full Name",
      hint: "State your complete name clearly.",
      en: '"My name is Ramesh Kumar Singh."',
      hi: '"मेरा नाम रमेश कुमार सिंह है।"',
    },
    {
      step: 2,
      field: "Your Address",
      hint: "Mention your full residential address.",
      en: '"I reside at 45, Sector 12, Noida, Uttar Pradesh."',
      hi: '"मैं 45, सेक्टर 12, नोएडा, उत्तर प्रदेश में रहता हूँ।"',
    },
    {
      step: 3,
      field: "Date & Time of Incident",
      hint: "Mention the exact date and time when the incident occurred.",
      en: '"The incident took place on 25th March 2026 at around 9 PM."',
      hi: '"यह घटना 25 मार्च 2026 को रात लगभग 9 बजे हुई।"',
    },
    {
      step: 4,
      field: "Location of Incident",
      hint: "Describe where the incident happened as precisely as possible.",
      en: '"It happened near MG Road, Gandhi Nagar, Delhi."',
      hi: '"यह घटना एमजी रोड, गांधी नगर, दिल्ली के पास हुई।"',
    },
    {
      step: 5,
      field: "Names of Accused Persons",
      hint: "Clearly name everyone involved on the other side.",
      en: '"The accused persons are Suresh Yadav and Mohan Lal."',
      hi: '"आरोपी का नाम सुरेश यादव और मोहन लाल है।"',
    },
    {
      step: 6,
      field: "Names of Witnesses",
      hint: "Mention anyone who witnessed the incident.",
      en: '"The witnesses are Priya Sharma and Ajay Verma."',
      hi: '"गवाहों के नाम प्रिया शर्मा और अजय वर्मा हैं।"',
    },
    {
      step: 7,
      field: "Description of Incident",
      hint: "Narrate what exactly happened — the sequence of events.",
      en: '"He forcefully entered my house, threatened me, and stole my laptop and ₹15,000 cash."',
      hi: '"उसने जबरदस्ती मेरे घर में घुसकर मुझे धमकाया और मेरा लैपटॉप एवं ₹15,000 नकद चुरा लिया।"',
    },
    {
      step: 8,
      field: "Police Station / Area",
      hint: "Name the police station jurisdiction where you are filing.",
      en: '"I am filing this complaint at Gandhi Nagar Police Station."',
      hi: '"मैं यह शिकायत गांधी नगर पुलिस स्टेशन में दर्ज करा रहा हूँ।"',
    },
  ];

  return (
    <div className="max-w-4xl mx-auto px-4 py-8">
      {/* Page Header */}
      <div className="text-center mb-8">
        <h1 className="text-3xl font-bold text-gray-900 mb-2">
          Upload Audio Recording
        </h1>
        <p className="text-gray-600">
          Upload a complaint audio recording in Hindi, English or mixed
          Hindi-English. It is opened
          as a new case at once, and transcribed and its information extracted
          in the background; you then check both and generate the FIR draft
          yourself. To register a case first, use New Case.
        </p>
      </div>

      {/* Recording Guide */}
      <div className="card mb-6 border-blue-200 bg-blue-50">
        <button
          className="w-full flex items-center justify-between text-left focus:outline-none"
          onClick={() => setGuideOpen((o) => !o)}
        >
          <div className="flex items-center space-x-3">
            <div className="w-9 h-9 bg-blue-100 rounded-full flex items-center justify-center flex-shrink-0">
              <svg
                className="w-5 h-5 text-blue-600"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z"
                />
              </svg>
            </div>
            <div>
              <h3 className="font-semibold text-gray-900 text-base">
                Recording Guide — Speak these details clearly
              </h3>
              <p className="text-xs text-gray-500">
                Follow this script while recording for best AI accuracy
              </p>
            </div>
          </div>
          <svg
            className={`w-5 h-5 text-gray-400 transition-transform duration-200 ${guideOpen ? "rotate-180" : ""}`}
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M19 9l-7 7-7-7"
            />
          </svg>
        </button>

        {guideOpen && (
          <div className="mt-5 space-y-3">
            {recordingGuide.map(({ step, field, hint, en, hi }) => (
              <div
                key={step}
                className="flex space-x-3 bg-white rounded-lg p-3 border border-blue-100 shadow-sm"
              >
                <div className="flex-shrink-0 w-7 h-7 rounded-full bg-blue-600 text-white text-sm font-bold flex items-center justify-center">
                  {step}
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center space-x-2 mb-0.5">
                    <span className="font-semibold text-gray-900 text-sm">
                      {field}
                    </span>
                    <span className="text-xs text-gray-400">— {hint}</span>
                  </div>
                  <p className="text-sm text-blue-700 font-medium">{en}</p>
                  <p className="text-sm text-orange-600 font-medium mt-0.5">
                    {hi}
                  </p>
                </div>
              </div>
            ))}
            <p className="text-xs text-gray-500 text-center pt-1">
              💡 Tip: Speak each point one at a time, clearly and at a normal
              pace for best transcription quality.
            </p>
          </div>
        )}
      </div>

      {/* Upload Area */}
      <div className="card mb-6">
        <div
          className={`upload-zone ${dragActive ? "upload-zone-active" : ""}`}
          onDragEnter={handleDrag}
          onDragLeave={handleDrag}
          onDragOver={handleDrag}
          onDrop={handleDrop}
        >
          <input
            type="file"
            id="audio-upload"
            accept={AUDIO_EXTENSIONS.join(",")}
            onChange={handleChange}
            className="hidden"
          />

          {file ? (
            <div className="space-y-4">
              <div className="flex items-center justify-center space-x-3">
                <svg
                  className="w-12 h-12 text-green-500"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"
                  />
                </svg>
                <div className="text-left">
                  <p className="font-medium text-gray-900">{file.name}</p>
                  <p className="text-sm text-gray-500">
                    {(file.size / (1024 * 1024)).toFixed(2)} MB
                  </p>
                </div>
              </div>

              <div className="flex items-center justify-center space-x-3">
                <button
                  onClick={() =>
                    document.getElementById("audio-upload").click()
                  }
                  className="btn btn-secondary"
                >
                  Change File
                </button>
                <button
                  onClick={handleClear}
                  className="btn btn-secondary text-red-600 hover:bg-red-50"
                >
                  Remove
                </button>
              </div>
            </div>
          ) : (
            <label htmlFor="audio-upload" className="cursor-pointer">
              <div className="space-y-4">
                <svg
                  className="w-16 h-16 mx-auto text-gray-400"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z"
                  />
                </svg>
                <div>
                  <p className="text-lg font-medium text-gray-700">
                    Drop your audio file here
                  </p>
                  <p className="text-gray-500">
                    or{" "}
                    <span className="text-primary-600 font-medium">
                      browse files
                    </span>
                  </p>
                </div>
                <p className="text-sm text-gray-400">
                  Supported: {AUDIO_EXTENSIONS.join(", ")} (max 50MB)
                </p>
                <p className="text-sm text-gray-400">
                  Recordings up to {MAX_RECORDING_MINUTES} minutes long
                </p>
              </div>
            </label>
          )}
        </div>

        {/* Only the upload is waited for: transcription is not happening here */}
        {sending && (
          <div className="mt-6 flex items-center justify-center gap-3" role="status" aria-live="polite">
            <div className="loading-spinner w-5 h-5" aria-hidden="true" />
            <span className="text-sm text-gray-700">
              Uploading the recording… The case page opens as soon as it is stored.
            </span>
          </div>
        )}

        <div className="mt-6 border-t border-gray-100 pt-6">
          <RecordingDeclarations
            idPrefix="upload"
            consent={consent}
            onConsentChange={setConsent}
            declaredLanguage={declaredLanguage}
            onLanguageChange={setDeclaredLanguage}
            disabled={sending}
          />
        </div>

        {/* Upload Button: enabled once the recording and both declarations are given */}
        {!sending && (
          <div className="mt-6 text-center">
            <button
              onClick={handleUpload}
              disabled={!ready}
              aria-describedby={ready ? undefined : "upload-missing"}
              className="btn btn-primary px-8 py-3 text-lg disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Upload recording
            </button>
            {!ready && (
              <p id="upload-missing" className="mt-2 text-sm text-gray-600">
                Before uploading: {missing.join("; ")}.
              </p>
            )}
          </div>
        )}
      </div>

      {/* Language Support Info */}
      <div className="grid md:grid-cols-2 gap-4 mb-6">
        <div className="card bg-orange-50 border-orange-200">
          <div className="flex items-center space-x-3">
            <div className="w-10 h-10 bg-orange-100 rounded-full flex items-center justify-center">
              <span className="text-lg">हि</span>
            </div>
            <div>
              <h3 className="font-medium text-gray-900">Hindi Support</h3>
              <p className="text-sm text-gray-600">
                Full support for Hindi audio recordings and FIR generation in
                Devanagari script
              </p>
            </div>
          </div>
        </div>

        <div className="card bg-purple-50 border-purple-200">
          <div className="flex items-center space-x-3">
            <div className="w-10 h-10 bg-purple-100 rounded-full flex items-center justify-center">
              <span className="text-lg">En</span>
            </div>
            <div>
              <h3 className="font-medium text-gray-900">English Support</h3>
              <p className="text-sm text-gray-600">
                Full support for English audio recordings and formal FIR
                generation
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* Info Box */}
      <div className="card bg-blue-50 border-blue-200">
        <h3 className="font-medium text-gray-900 mb-2">How it works</h3>
        <ol className="list-decimal list-inside space-y-2 text-sm text-gray-600">
          <li>Upload an audio recording of the complaint (Hindi, English or mixed, up to {MAX_RECORDING_MINUTES} minutes), confirm the complainant&apos;s consent and declare its language; the case page opens at once</li>
          <li>In the background, speech recognition transcribes it in the declared language (by the Deepgram speech-to-text service, when the administrator has enabled it; the recording is then sent to Deepgram), then persons, locations and dates are extracted; the case page shows the progress</li>
          <li>On the case page, check and correct the transcript</li>
          <li>Check the extracted information: it is a suggestion, not a finding</li>
          <li>Generate the FIR draft when you choose to, then review, edit and approve it</li>
          <li>Download the final FIR as PDF</li>
        </ol>
      </div>
    </div>
  );
}

export default Upload;
