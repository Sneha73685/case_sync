/**
 * Upload Page Component (audio-first)
 * Uploads a recording as a new, unregistered case and transcribes it.
 * Nothing more happens automatically: extracting the information and
 * generating the FIR draft are the officer's own actions on the case page,
 * as for a registered case (components/AttachRecording.jsx).
 */

import { useState, useCallback, useRef } from "react";
import { useNavigate } from "react-router-dom";
import useStore from "../store/useStore";
import { uploadAudio } from "../api/api";
// The same file check as attaching a recording to a registered case: the
// extensions the backend accepts, and its size limit
import { AUDIO_EXTENSIONS, checkAudioFile } from "../components/AttachRecording";

export const TRANSCRIBED_NOTICE =
  "Recording uploaded and transcribed. Check the transcript on this page, then extract the " +
  "information and generate the FIR draft yourself: neither has been done.";

function Upload() {
  const navigate = useNavigate();
  const {
    setCurrentCase,
    setTranscript,
    setLoading,
    setError,
    setSuccess,
    setCurrentStep,
    reset,
  } = useStore();

  // Local state
  const [file, setFile] = useState(null);
  const [dragActive, setDragActive] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [transcriptResult, setTranscriptResult] = useState(null);
  const [processing, setProcessing] = useState(false);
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

      setFile(selectedFile);
      setTranscriptResult(null);
    },
    [setError],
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

  // Upload and transcribe. Nothing else is started from here.
  const handleUpload = async () => {
    if (!file || uploading.current) return;
    uploading.current = true;

    setProcessing(true);
    setLoading(true);
    setUploadProgress(0);

    // Set once the audio is stored and transcribed. From then on the case
    // exists, so a later failure must not lead to a second upload.
    let createdCaseId = null;

    try {
      setUploadProgress(25);
      const uploadResult = await uploadAudio(file);
      createdCaseId = uploadResult.case_id;

      setUploadProgress(75);
      setTranscriptResult(uploadResult);

      // Store case and transcript data (the case page loads both again)
      setCurrentCase({
        id: uploadResult.case_id,
        language: uploadResult.detected_language,
        status: "DRAFT",
      });

      setTranscript({
        text: uploadResult.transcript,
        audio_filename: uploadResult.audio_filename,
      });

      setUploadProgress(100);
      setCurrentStep(2); // Transcribed: the officer checks it next
      setFile(null);
      setSuccess(TRANSCRIBED_NOTICE);
      navigate(`/review/${uploadResult.case_id}`);
    } catch (error) {
      if (createdCaseId) {
        // The recording was saved and transcribed; only a later step failed.
        // Continue on the case page. The message travels with the
        // navigation: the case page shows it once the case has been loaded.
        setFile(null);
        navigate(`/review/${createdCaseId}`, {
          state: {
            notice: `${error.message} The recording was saved and transcribed. You can continue from this case without uploading it again.`,
          },
        });
      } else {
        setError(error.message);
      }
    } finally {
      uploading.current = false;
      setProcessing(false);
      setLoading(false);
    }
  };

  // Clear current file
  const handleClear = () => {
    setFile(null);
    setTranscriptResult(null);
    setUploadProgress(0);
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
          Upload a complaint audio recording in Hindi or English. It is
          transcribed and opened as a new case; you then check the transcript,
          extract the information and generate the FIR draft yourself. To
          register a case first, use New Case.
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
              </div>
            </label>
          )}
        </div>

        {/* Progress Bar */}
        {processing && (
          <div className="mt-6">
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm font-medium text-gray-700">
                Processing...
              </span>
              <span className="text-sm text-gray-500">{uploadProgress}%</span>
            </div>
            <div className="w-full bg-gray-200 rounded-full h-2.5">
              <div
                className="bg-primary-600 h-2.5 rounded-full transition-all duration-300"
                style={{ width: `${uploadProgress}%` }}
              ></div>
            </div>
            <div className="mt-2 text-sm text-gray-500 text-center">
              {uploadProgress < 100 && "Uploading and transcribing audio… this can take a few minutes"}
              {uploadProgress === 100 && "Transcribed."}
            </div>
          </div>
        )}

        {/* Upload Button */}
        {file && !processing && (
          <div className="mt-6 text-center">
            <button
              onClick={handleUpload}
              className="btn btn-primary px-8 py-3 text-lg"
            >
              Upload and Transcribe
            </button>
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
          <li>Upload an audio recording of the complaint (Hindi or English)</li>
          <li>AI transcribes the audio using Deepgram speech recognition</li>
          <li>On the case page, check and correct the transcript</li>
          <li>Extract persons, locations and dates when you choose to, and check them</li>
          <li>Generate the FIR draft when you choose to, then review, edit and approve it</li>
          <li>Download the final FIR as PDF</li>
        </ol>
      </div>
    </div>
  );
}

export default Upload;
