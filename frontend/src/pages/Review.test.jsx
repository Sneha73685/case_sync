import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Review from "./Review";

const DRAFT_NOTE =
  "Changes to extracted information do not automatically update an existing FIR draft. Regenerate the draft to incorporate the latest information, then review it again.";
import useStore from "../store/useStore";
import useAuth from "../store/useAuth";
import {
  extractEntities,
  generateFIR,
  getCaseDetail,
  getPeople,
  regenerateFIR,
  updateCaseStatus,
  getFieldReview,
  updateEntities,
  updateRegistration,
  updateTranscript,
  uploadAudioToCase,
  getProcessingStatus,
  retryProcessing,
  createTranscriptRevision,
  getExtractionStaleness,
  getTranscriptSegments,
  getTranscriptVersions,
} from "../api/api";
import { renderRoute } from "../test/renderRoute";
import { localDisplay } from "../test/timezone";
import { CONSENT_STATEMENT } from "../components/RecordingDeclarations";

vi.mock("../api/api", () => ({
  getCaseDetail: vi.fn(),
  updateFIRDraft: vi.fn(),
  updateCaseStatus: vi.fn(),
  updateEntities: vi.fn(),
  extractEntities: vi.fn(),
  generateFIR: vi.fn(),
  downloadPDF: vi.fn(),
  uploadAudioToCase: vi.fn(),
  getProcessingStatus: vi.fn(),
  retryProcessing: vi.fn(),
  updateRegistration: vi.fn(),
  regenerateFIR: vi.fn(),
  updateTranscript: vi.fn(),
  getTranscriptVersions: vi.fn(),
  getTranscriptSegments: vi.fn(),
  createTranscriptRevision: vi.fn(),
  getExtractionStaleness: vi.fn(),
  caseAudioUrl: (caseId) => `/api/cases/${caseId}/audio`,
  getPeople: vi.fn(),
  // Field review (C12): tested in components/FieldReviewPanel.test.jsx;
  // here the fields are not yet extracted unless a test says otherwise
  getFieldReview: vi.fn(),
  recordFieldDecision: vi.fn(),
  reextractFields: vi.fn(),
  getApprovalPreview: vi.fn(),
  approveFields: vi.fn(),
}));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const STAMP = "2026-11-17T10:00:00Z"; // API contract: ISO 8601 UTC with "Z"

const registeredCase = (overrides = {}) => ({
  id: CASE_ID,
  language: "en",
  status: "DRAFT",
  created_at: STAMP,
  updated_at: STAMP,
  official_fir_number: null,
  police_station: "Civil Lines",
  district: "Prayagraj",
  complainant_name: "Asha Verma",
  complainant_address: "12 Park Road",
  complainant_phone: null,
  incident_date: "2026-03-25",
  incident_time: "21:30:00",
  incident_location: null,
  incident_description: "Officer's account of the incident",
  registering_officer_label: null,
  registered_at: STAMP,
  ...overrides,
});

const legacyCase = () =>
  registeredCase({
    police_station: null, district: null, complainant_name: null, complainant_address: null,
    incident_date: null, incident_time: null, incident_description: null, registered_at: null,
  });

const transcript = { id: "t1", case_id: CASE_ID, text: "Recorded statement", created_at: STAMP };
const entities = {
  id: "e1", case_id: CASE_ID, person_names: ["Asha"], locations: [], dates: [],
  incident: "Theft", created_at: STAMP, updated_at: STAMP,
};
const draft = (status = "DRAFT") => ({
  id: "f1", case_id: CASE_ID, content: "FIR text", status, officer_notes: null,
  reviewed_by: null, approved_by: null, created_at: STAMP, updated_at: STAMP,
});

const detail = (caseData, parts = {}) => ({
  case: caseData,
  transcript: null,
  entities: null,
  fir_draft: null,
  ...parts,
});

const openReview = () => {
  const user = userEvent.setup();
  const view = renderRoute("/review/:caseId", <Review />, { at: `/review/${CASE_ID}` });
  return { user, ...view };
};

const audio = (name = "statement.flac") => new File(["sound"], name, { type: "" });
const attachButton = () => screen.getByRole("button", { name: "Attach recording" });
const consentBox = () => screen.getByRole("checkbox", { name: CONSENT_STATEMENT });
const languageSelect = () => screen.getByRole("combobox", { name: /Language of the recording/ });

// By default the server agrees with the page: no people, and the current
// transcript version is the one the page shows
const peopleAsShown = () => ({
  case_id: CASE_ID,
  current_transcript_id: useStore.getState().transcript?.id ?? null,
  people: [],
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getPeople).mockImplementation(async () => peopleAsShown());
  vi.mocked(getFieldReview).mockResolvedValue({
    case_id: CASE_ID, state: "no_extraction", message: null, approved: false, locked: false,
    processing: false, transcript_id: null, transcript_version: null, extractor_version: null,
    catalogue_version: "iif-i-51-v1", sections: [], required_field_ids: [], unassigned_mentions: [],
    people: [], approval: { ready: false, blocked_by: ["no_extraction"], undecided: [], needs_review: [],
      content_sha256: null }, snapshot: null,
  });
  // Transcript workspace (TranscriptView): the version the page shows is
  // the only one, without timed segments, and nothing is out of date
  vi.mocked(getTranscriptVersions).mockImplementation(async () => {
    const current = useStore.getState().transcript;
    return {
      case_id: CASE_ID,
      current_version: current?.version_number ?? 1,
      total: 1,
      versions: current ? [current] : [],
    };
  });
  vi.mocked(getTranscriptSegments).mockResolvedValue({
    case_id: CASE_ID, version_number: 1, current_version: 1, origin: "ASR_ORIGINAL",
    derived: false, segments: [],
  });
  vi.mocked(getExtractionStaleness).mockResolvedValue({
    case_id: CASE_ID, current_version: 1, stale: false,
    entities: { exists: false, source_version: null, stale: false },
    fir_draft: { exists: false, source_version: null, stale: false },
    people: { exists: false, source_version: null, stale: false },
  });
});

describe("Attach Recording panel", () => {
  it("is shown for a registered case without a transcript", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    expect(await screen.findByLabelText("Complaint recording")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Attach recording" }).disabled).toBe(true);
  });

  it("is not shown once a transcript exists", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(), { transcript }));
    openReview();
    expect(await screen.findByText("Recorded statement")).toBeTruthy();
    expect(screen.queryByLabelText("Complaint recording")).toBeNull();
  });

  it("is not shown for an approved case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase({ status: "APPROVED" })));
    openReview();
    expect(await screen.findByText("No transcript available")).toBeTruthy();
    expect(screen.queryByLabelText("Complaint recording")).toBeNull();
  });

  it("accepts the extensions the server accepts, including .flac", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    // Like a user choosing "All files" in the file dialog
    const user = userEvent.setup({ applyAccept: false });
    const input = await screen.findByLabelText("Complaint recording");

    await user.upload(input, audio("statement.txt"));
    expect(screen.getByText(/Unsupported file format/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Attach recording" }).disabled).toBe(true);

    await user.upload(input, audio("Statement.FLAC"));
    expect(screen.queryByText(/Unsupported file format/)).toBeNull();
    // Still waits for the consent
    expect(attachButton().disabled).toBe(true);
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    expect(screen.getByRole("button", { name: "Attach recording" }).disabled).toBe(false);
  });

  it("uploads to the case (202), reloads it and shows it queued for processing", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase()))
      .mockResolvedValue(detail(registeredCase({ processing_status: "queued" })));
    vi.mocked(uploadAudioToCase).mockResolvedValue({
      success: true, message: "", case_id: CASE_ID, processing_status: "queued",
    });
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(screen.getByRole("button", { name: "Attach recording" }));

    expect(await screen.findByText(/Processing the recording: Waiting to start/)).toBeTruthy();
    expect(uploadAudioToCase).toHaveBeenCalledWith(
      CASE_ID, expect.any(File), { consent: true, declaredLanguage: "en" },
    );
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    expect(useStore.getState().successMessage).toMatch(/being transcribed in the background/);
    // Never claims that the transcription is done
    expect(useStore.getState().successMessage).not.toMatch(/attached and transcribed/);
    // The form is gone: the recording is stored and waits to be processed
    expect(screen.queryByLabelText("Complaint recording")).toBeNull();
    expect(screen.getByText(/Its transcript appears here when transcription has finished/)).toBeTruthy();
    expect(extractEntities).not.toHaveBeenCalled();
    expect(generateFIR).not.toHaveBeenCalled();
  });

  it("reloads the case before reporting a failed upload", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("Speech-to-text is not configured on the server."), { status: 503 }),
    );
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(screen.getByRole("button", { name: "Attach recording" }));

    expect(await screen.findByText(/Attaching the recording failed: Speech-to-text/)).toBeTruthy();
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    // The reload happened before the failure was shown
    expect(vi.mocked(getCaseDetail).mock.invocationCallOrder[1]).toBeGreaterThan(
      vi.mocked(uploadAudioToCase).mock.invocationCallOrder[0],
    );
    expect(useStore.getState().error).toMatch(/Speech-to-text/);
    expect(screen.getByRole("button", { name: "Retry attaching recording" })).toBeTruthy();
  });

  it("reports the stored recording when only the answer was lost", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase()))
      .mockResolvedValue(detail(registeredCase({ processing_status: "transcribing" })));
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("timeout of 300000ms exceeded"), { status: null }),
    );
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(screen.getByRole("button", { name: "Attach recording" }));

    expect(await screen.findByText(/Processing the recording: Transcribing/)).toBeTruthy();
    expect(useStore.getState().error).toBeNull();
    expect(useStore.getState().successMessage).toMatch(/The recording was stored/);
  });
});

describe("Attach Recording declarations", () => {
  const openAttach = async (caseOverrides = {}) => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(caseOverrides)));
    const view = openReview();
    await screen.findByLabelText("Complaint recording");
    return view;
  };

  it("shows the consent unchecked by default and the 10-minute limit", async () => {
    await openAttach();
    expect(consentBox().checked).toBe(false);
    expect(document.body.textContent).toMatch(/up to 50MB and 10 minutes/);
  });

  it("suggests Hindi when Hindi was chosen at registration", async () => {
    const { user } = await openAttach({ language: "hi" });
    expect(languageSelect().value).toBe("hi");
    expect(screen.getByText(/Suggested from the language recorded at registration/)).toBeTruthy();

    // Only the consent is then missing
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.click(consentBox());
    expect(attachButton().disabled).toBe(false);
  });

  it.each([
    // The registration form starts at English and the server defaults to
    // English, so a stored "en" does not show that anyone chose it
    ["English, which may be the registration default", "en"],
    ["an unknown value", "fr"],
    ["a missing value", null],
    ["mixed, which is never assumed", "mixed"],
  ])("requires an explicit choice for %s", async (_name, registered) => {
    const { user } = await openAttach({ language: registered });
    expect(languageSelect().value).toBe("");
    expect(screen.queryByText(/Suggested from the language recorded at registration/)).toBeNull();

    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.click(consentBox());
    expect(attachButton().disabled).toBe(true);
    expect(screen.getByText(/Before attaching: choose the language of the recording\./)).toBeTruthy();

    await user.selectOptions(languageSelect(), "mixed");
    expect(attachButton().disabled).toBe(false);
  });

  it("does not suggest a language for a case created by an audio upload", async () => {
    // No registered_at: the stored language may have been detected
    await openAttach({ language: "hi", registered_at: null });
    expect(languageSelect().value).toBe("");
  });

  it("submits English only after the officer chooses it", async () => {
    vi.mocked(uploadAudioToCase).mockResolvedValue({
      success: true, message: "", case_id: CASE_ID, processing_status: "queued",
    });
    const { user } = await openAttach({ language: "en" });
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.click(consentBox());
    expect(attachButton().disabled).toBe(true);

    await user.selectOptions(languageSelect(), "en");
    await user.click(attachButton());
    await waitFor(() => expect(uploadAudioToCase).toHaveBeenCalledWith(
      CASE_ID, expect.any(File), { consent: true, declaredLanguage: "en" },
    ));
  });

  it("does not suggest a language once the case was processed", async () => {
    // The case language may then be the detected one, not the registered one
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase({
      language: "hi", processing_status: "failed", processing_error_code: "audio_missing",
    })));
    vi.mocked(getProcessingStatus).mockResolvedValue({
      case_id: CASE_ID, processing_status: "failed", processing_error_code: "audio_missing",
      processing_error_message: "The stored recording of this case could not be found.",
      processing_attempts: 1, processing_updated_at: STAMP,
    });
    openReview();
    await screen.findByLabelText("Complaint recording");
    expect(languageSelect().value).toBe("");
  });

  it("cannot attach without consent", async () => {
    const { user } = await openAttach();
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");

    expect(attachButton().disabled).toBe(true);
    expect(screen.getByText(/Before attaching: confirm the recording consent\./)).toBeTruthy();
    await user.click(attachButton());
    expect(uploadAudioToCase).not.toHaveBeenCalled();
  });

  it("submits the language the officer changed it to", async () => {
    vi.mocked(uploadAudioToCase).mockResolvedValue({
      success: true, message: "", case_id: CASE_ID, processing_status: "queued",
    });
    const { user } = await openAttach({ language: "hi" });
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "mixed");
    await user.click(consentBox());
    await user.click(attachButton());

    await waitFor(() => expect(uploadAudioToCase).toHaveBeenCalledWith(
      CASE_ID, expect.any(File), { consent: true, declaredLanguage: "mixed" },
    ));
  });

  it.each([
    [413, "Request failed with status code 413", "The file is too large to upload. Maximum size: 50MB. Nothing was stored."],
    [422, "The recording is damaged or cannot be read. Nothing was stored.",
      "The recording was not accepted: The recording is damaged or cannot be read. Nothing was stored."],
  ])("explains a refused upload (%s) without reporting success", async (status, message, shown) => {
    vi.mocked(uploadAudioToCase).mockRejectedValue(Object.assign(new Error(message), { status }));
    const { user } = await openAttach();
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(attachButton());

    expect(await screen.findByText(`Attaching the recording failed: ${shown}`)).toBeTruthy();
    expect(useStore.getState().error).toBe(shown);
    expect(useStore.getState().successMessage).toBeNull();
  });

  it("reports a refusal, not a stored recording, for a case whose recording was lost", async () => {
    // Failed with audio_missing before and after the refused attempt
    const lost = registeredCase({ processing_status: "failed", processing_error_code: "audio_missing" });
    vi.mocked(getCaseDetail).mockResolvedValue(detail(lost));
    vi.mocked(getProcessingStatus).mockResolvedValue({
      case_id: CASE_ID, processing_status: "failed", processing_error_code: "audio_missing",
      processing_error_message: "The stored recording of this case could not be found.",
      processing_attempts: 1, processing_updated_at: STAMP,
    });
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("The file is empty. Nothing was stored."), { status: 422 }),
    );
    const { user } = openReview();
    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(attachButton());

    expect(await screen.findByText(/Attaching the recording failed: The recording was not accepted/)).toBeTruthy();
    expect(useStore.getState().successMessage).toBeNull();
  });

  it("does not report success when the session has ended (401)", async () => {
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("Authentication required."), { status: 401 }),
    );
    const { user } = await openAttach();
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    await user.click(attachButton());

    expect(await screen.findByText("Attaching the recording failed: Authentication required.")).toBeTruthy();
    expect(useStore.getState().successMessage).toBeNull();
  });

  it("attaches once however often the button is pressed", async () => {
    let resolve;
    vi.mocked(uploadAudioToCase).mockReturnValue(new Promise((res) => { resolve = res; }));
    const { user } = await openAttach();
    await user.upload(screen.getByLabelText("Complaint recording"), audio());
    await user.selectOptions(languageSelect(), "en");
    await user.click(consentBox());
    const button = attachButton();
    const onClick = button[Object.keys(button).find((key) => key.startsWith("__reactProps"))].onClick;

    await act(async () => {
      onClick();
      onClick();
    });
    expect(screen.getByRole("button", { name: "Uploading the recording…" }).disabled).toBe(true);
    await act(async () => resolve({ success: true, message: "", case_id: CASE_ID, processing_status: "queued" }));
    expect(uploadAudioToCase).toHaveBeenCalledTimes(1);
  });
});

describe("timestamps on the case page", () => {
  it("shows created, registered and extraction times in the viewer's timezone", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(
      registeredCase({ created_at: "2026-11-17T09:10:00Z", registered_at: "2026-11-17T09:12:00Z" }),
      {
        transcript,
        entities: {
          ...entities,
          source_transcript_id: "t1", source_version_number: 1, is_stale: false,
          extracted_at: "2026-11-17T20:15:00", // legacy value without an offset: UTC
        },
      },
    ));
    openReview();
    expect(await screen.findByText(`Created: ${localDisplay(2026, 11, 17, 9, 10)}`)).toBeTruthy();
    expect(screen.getByText(`Registered: ${localDisplay(2026, 11, 17, 9, 12)}`)).toBeTruthy();
    expect(screen.getByTestId("entity-provenance").textContent)
      .toContain(`on ${localDisplay(2026, 11, 17, 20, 15)} — the current version`);
    // Officer-entered incident date and time are shown as entered, never converted
    expect(screen.getByText("2026-03-25")).toBeTruthy();
    expect(screen.getByText("21:30")).toBeTruthy();
  });
});

describe("Registration card", () => {
  it("shows the registration of a registered case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    expect(await screen.findByText("Registration")).toBeTruthy();
    expect(screen.getByText("Asha Verma")).toBeTruthy();
    expect(screen.getByText("21:30")).toBeTruthy();
    expect(screen.getAllByText("Not recorded").length).toBeGreaterThan(0);
  });

  it("is not shown for a case created by audio upload", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(legacyCase(), { transcript }));
    openReview();
    await screen.findByText("Recorded statement");
    expect(screen.queryByText("Registration")).toBeNull();
  });

  it("can be edited before an FIR draft exists, sending only the changes", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase()))
      .mockResolvedValue(detail(registeredCase({ district: null, complainant_phone: "+91 98765 43210" })));
    vi.mocked(updateRegistration).mockResolvedValue(registeredCase());
    const { user } = openReview();

    await user.click(await screen.findByRole("button", { name: "Edit registration" }));
    // The language cannot be changed after registration
    expect(screen.queryByLabelText(/Statement language/)).toBeNull();
    await user.clear(screen.getByLabelText(/District/));
    await user.type(screen.getByLabelText(/Phone number/), "+91 98765 43210");
    await user.click(screen.getByRole("button", { name: "Save registration" }));

    await waitFor(() =>
      expect(updateRegistration).toHaveBeenCalledWith(CASE_ID, {
        district: null,
        complainant_phone: "+91 98765 43210",
      }),
    );
    expect(await screen.findByText("+91 98765 43210")).toBeTruthy();
    expect(useStore.getState().successMessage).toBe("Registration details updated.");
  });

  it("validates before saving and does not send a required field cleared", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit registration" }));
    await user.clear(screen.getByLabelText(/Complainant name/));
    await user.click(screen.getByRole("button", { name: "Save registration" }));

    expect(updateRegistration).not.toHaveBeenCalled();
    expect(screen.getByText("This field is required.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText(/Complainant name/));
  });

  it.each([
    ["an FIR draft exists", { transcript, entities, fir_draft: draft() }, {}],
    ["the case is approved", {}, { status: "APPROVED" }],
  ])("cannot be edited once %s", async (_, parts, caseOverrides) => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(caseOverrides), parts));
    openReview();
    expect(await screen.findByText("Registration")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit registration" })).toBeNull();
    expect(screen.getByText(/can no longer be changed/)).toBeTruthy();
  });

  it("shows a refusal from the server and reloads the case", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase()))
      .mockResolvedValue(detail(registeredCase(), { transcript, entities, fir_draft: draft() }));
    vi.mocked(updateRegistration).mockRejectedValue(
      Object.assign(new Error("An FIR draft already exists for this case."), {
        status: 409,
        fieldErrors: {},
      }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit registration" }));
    await user.type(screen.getByLabelText(/District/), " East");
    await user.click(screen.getByRole("button", { name: "Save registration" }));

    expect(await screen.findByText(/Nothing was saved. An FIR draft already exists/)).toBeTruthy();
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    // The typed value is kept
    expect(screen.getByLabelText(/District/).value).toBe("Prayagraj East");
  });

  it("asks before leaving with unsaved registration changes", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit registration" }));
    await user.type(screen.getByLabelText(/District/), "X");
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(screen.getByRole("alertdialog").textContent).toMatch(/registration details have not been saved/);
  });
});

describe("FIR generation", () => {
  it("passes the registered complainant and station", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(), { transcript, entities }));
    vi.mocked(generateFIR).mockResolvedValue({});
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Generate FIR draft" }));

    await waitFor(() =>
      expect(generateFIR).toHaveBeenCalledWith(CASE_ID, {
        complainant_name: "Asha Verma",
        complainant_address: "12 Park Road",
        police_station: "Civil Lines",
      }),
    );
  });

  it("passes nothing extra for a case created by audio upload", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(legacyCase(), { transcript, entities }));
    vi.mocked(generateFIR).mockResolvedValue({});
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Generate FIR draft" }));
    await waitFor(() => expect(generateFIR).toHaveBeenCalledWith(CASE_ID, {}));
  });
});

describe("existing review guards", () => {
  it("still holds back leaving with unsaved FIR text", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript, entities, fir_draft: draft() }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " more");
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(screen.getByRole("alertdialog").textContent).toMatch(/changes to the FIR text/);
  });
});


// ============== Transcript panel and recovery after a correction ==============

const versioned = (number = 1, overrides = {}) => ({
  ...transcript,
  id: `t${number}`,
  text: `Recorded statement v${number}`,
  version_number: number,
  origin: number === 1 ? "ASR_ORIGINAL" : "HUMAN_CORRECTION",
  is_current: true,
  ...overrides,
});
const staleEntities = { ...entities, is_stale: true };
const currentEntities = { ...entities, is_stale: false };
const staleDraft = { ...draft(), is_stale: true };
const currentDraft = { ...draft(), is_stale: false };

describe("Transcript panel on the review page", () => {
  it("replaces the old transcript card", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(), { transcript: versioned(1) }));
    openReview();
    expect(await screen.findByText("Viewing Version 1 — Original (current version)")).toBeTruthy();
    expect(screen.getByText(/Automatic transcription — not independently verified/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Correct transcript" })).toBeTruthy();
    expect(screen.getAllByRole("heading", { name: "Transcript" })).toHaveLength(1);
  });

  it("still offers Attach Recording, not corrections, without a transcript", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    expect(await screen.findByLabelText("Complaint recording")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Correct transcript" })).toBeNull();
  });

  it("is read-only for an approved case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), { transcript: versioned(1), fir_draft: draft("APPROVED") }),
    );
    openReview();
    expect(await screen.findByText("Viewing Version 1 — Original (current version)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Correct transcript" })).toBeNull();
  });

  it("holds back leaving with an unsaved transcript correction", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase(), { transcript: versioned(1) }));
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(screen.getByRole("alertdialog").textContent).toMatch(/transcript correction has not been saved/);
  });

  it("does not save a correction while the FIR editor holds unsaved text", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " more");
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");

    expect(screen.getByRole("button", { name: "Save as new version" }).disabled).toBe(true);
    // The transcript panel's own reason (the regeneration block shows a similar one)
    expect(screen.getByText(/FIR text first: saving a correction reloads the case/)).toBeTruthy();
    expect(updateTranscript).not.toHaveBeenCalled();
  });

  it("saves a correction and redoes nothing automatically", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(
        detail(registeredCase(), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
      )
      .mockResolvedValue(
        detail(registeredCase(), { transcript: versioned(2), entities: staleEntities, fir_draft: staleDraft }),
      );
    vi.mocked(createTranscriptRevision).mockResolvedValue({ ...versioned(2), version_created: true });
    vi.mocked(getExtractionStaleness)
      .mockResolvedValueOnce({
        case_id: CASE_ID, current_version: 1, stale: false,
        entities: { exists: true, source_version: 1, stale: false },
        fir_draft: { exists: true, source_version: 1, stale: false },
        people: { exists: false, source_version: null, stale: false },
      })
      .mockResolvedValue({
        case_id: CASE_ID, current_version: 2, stale: true,
        entities: { exists: true, source_version: 1, stale: true },
        fir_draft: { exists: true, source_version: 1, stale: true },
        people: { exists: false, source_version: null, stale: false },
      });
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");
    // A reason is required before anything can be saved
    expect(screen.getByRole("button", { name: "Save as new version" }).disabled).toBe(true);
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "Misheard word");
    await user.click(screen.getByRole("button", { name: "Save as new version" }));

    expect(await screen.findByText(/Version 2 saved\. Version 1 and every earlier version are unchanged/)).toBeTruthy();
    expect(createTranscriptRevision).toHaveBeenCalledWith(CASE_ID, {
      baseVersion: 1, reason: "Misheard word", authorLabel: null,
      text: "Recorded statement v1 corrected",
    });
    expect(updateTranscript).not.toHaveBeenCalled();
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    expect(await screen.findByText("Viewing Version 2 — Officer correction (current version)")).toBeTruthy();
    // Now out of date, and offered to the officer, but nothing was run
    expect(await screen.findByText("Transcript changed — re-run extraction")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Extract again from the current transcript" })).toBeTruthy();
    expect(extractEntities).not.toHaveBeenCalled();
    expect(regenerateFIR).not.toHaveBeenCalled();
    expect(generateFIR).not.toHaveBeenCalled();
  });
});

describe("Recovery after a transcript correction", () => {
  it("offers extracting again for out-of-date information, and reloads after it", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase(), { transcript: versioned(2), entities: staleEntities }))
      .mockResolvedValue(detail(registeredCase(), { transcript: versioned(2), entities: currentEntities }));
    vi.mocked(extractEntities).mockResolvedValue({});
    const { user } = openReview();

    const button = await screen.findByRole("button", { name: "Extract again from the current transcript" });
    expect(screen.getByText(/replaces this information,\s+including any edits/)).toBeTruthy();
    await user.click(button);
    await user.click(screen.getByRole("button", { name: "Replace and extract again" }));

    await waitFor(() => expect(extractEntities).toHaveBeenCalledWith(CASE_ID));
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("button", { name: "Extract again from the current transcript" })).toBeNull();
    expect(regenerateFIR).not.toHaveBeenCalled();
  });

  it("does not offer extracting again for current information", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentEntities }),
    );
    openReview();
    await screen.findByText("Viewing Version 1 — Original (current version)");
    expect(screen.queryByRole("button", { name: "Extract again from the current transcript" })).toBeNull();
  });

  it("does not offer regenerating while the information is itself out of date", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(2), entities: staleEntities, fir_draft: staleDraft }),
    );
    openReview();
    const button = await screen.findByRole("button", { name: "Regenerate FIR draft" });
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/Extract the information again from the current transcript\s+first/)).toBeTruthy();
  });

  it("regenerates an out-of-date draft from current information, and reloads after it", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(
        detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: staleDraft }),
      )
      .mockResolvedValue(
        detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: currentDraft }),
      );
    vi.mocked(regenerateFIR).mockResolvedValue({ status: "DRAFT" });
    const { user } = openReview();

    const button = await screen.findByRole("button", { name: "Regenerate FIR draft" });
    expect(button.disabled).toBe(false);
    expect(screen.getByText(/replaces the draft text, including any edits/)).toBeTruthy();
    await user.click(button);
    await user.click(screen.getByRole("button", { name: "Replace and regenerate" }));

    await waitFor(() =>
      expect(regenerateFIR).toHaveBeenCalledWith(CASE_ID, {
        complainant_name: "Asha Verma",
        complainant_address: "12 Park Road",
        police_station: "Civil Lines",
      }),
    );
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    // The success message goes to the shared store (shown by the app layout)
    await waitFor(() =>
      expect(useStore.getState().successMessage).toMatch(/FIR draft regenerated from the current information/),
    );
    // The draft is current now: regeneration stays offered (Step 6), but no
    // longer as a required step for an out-of-date draft
    expect(screen.queryByText(/This draft was generated from an earlier transcript version/)).toBeNull();
    expect(regenerateFIR).toHaveBeenCalledTimes(1);
    expect(generateFIR).not.toHaveBeenCalled();
  });

  it("does not regenerate while the FIR editor holds unsaved text", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: staleDraft }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " more");
    expect(screen.getByRole("button", { name: "Regenerate FIR draft" }).disabled).toBe(true);
  });

  it("shows a refused regeneration and reloads the case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: staleDraft }),
    );
    vi.mocked(regenerateFIR).mockRejectedValue(
      Object.assign(new Error("Re-extract it from the current transcript."), { status: 409 }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Regenerate FIR draft" }));
    await user.click(screen.getByRole("button", { name: "Replace and regenerate" }));
    expect((await screen.findByText(/Regeneration failed: Re-extract it/)).getAttribute("role")).toBe("alert");
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
  });

  it("offers no recovery for a current draft or an approved case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), {
        transcript: versioned(2), entities: staleEntities, fir_draft: { ...draft("APPROVED"), is_stale: true },
      }),
    );
    openReview();
    await screen.findByText("Viewing Version 2 — Officer correction (current version)");
    expect(screen.queryByRole("button", { name: "Regenerate FIR draft" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Extract again from the current transcript" })).toBeNull();
  });
});


// ============== Confirmation before replacing data, and stale drafts ==============

const RECOVERY = {
  extract: {
    open: "Extract again from the current transcript",
    confirm: "Replace and extract again",
    title: "Replace extracted information?",
    message: "Extracting information again will replace the currently stored extracted information, "
      + "including any manual corrections. This action cannot be undone. Do you want to continue?",
    api: () => extractEntities,
    caseDetail: () =>
      detail(registeredCase(), { transcript: versioned(2), entities: staleEntities }),
  },
  regenerate: {
    open: "Regenerate FIR draft",
    confirm: "Replace and regenerate",
    title: "Replace FIR draft?",
    message: "Regenerating this draft will replace its existing contents, including any manual edits. "
      + "The new draft will return to DRAFT status and must be reviewed again. Do you want to continue?",
    api: () => regenerateFIR,
    caseDetail: () =>
      detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: staleDraft }),
  },
};

describe.each(Object.entries(RECOVERY))("confirming %s", (_name, action) => {
  beforeEach(() => {
    vi.mocked(getCaseDetail).mockResolvedValue(action.caseDetail());
  });

  it("asks first, with the exact wording, and sends nothing before confirming", async () => {
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: action.open }));

    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByRole("heading", { name: action.title })).toBeTruthy();
    expect(within(dialog).getByText(action.message)).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(document.activeElement.textContent).toBe("Cancel");
    expect(action.api()).not.toHaveBeenCalled();
    // The warning beside the action stays
    expect(screen.getByText(/including any edits made to it/)).toBeTruthy();
  });

  it("sends nothing when cancelled", async () => {
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: action.open }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(action.api()).not.toHaveBeenCalled();
    expect(getCaseDetail).toHaveBeenCalledTimes(1);
  });

  it("sends exactly one request when confirmed", async () => {
    vi.mocked(action.api()).mockResolvedValue({});
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: action.open }));
    await user.click(screen.getByRole("button", { name: action.confirm }));

    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    expect(action.api()).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("does not send a second request for repeated clicks while running", async () => {
    let finish;
    vi.mocked(action.api()).mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const { user } = openReview();
    const button = await screen.findByRole("button", { name: action.open });
    await user.click(button);
    await user.click(screen.getByRole("button", { name: action.confirm }));

    // Running: the action is disabled and cannot be confirmed again
    await waitFor(() => expect(action.api()).toHaveBeenCalledTimes(1));
    const running = screen.getAllByRole("button").find((b) => b.disabled && /…/.test(b.textContent));
    expect(running).toBeTruthy();
    await user.click(running);
    expect(screen.queryByRole("alertdialog")).toBeNull();

    finish({});
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    expect(action.api()).toHaveBeenCalledTimes(1);
  });
});

it("ignores a second confirmation arriving before the page re-renders", async () => {
  // Two confirm clicks dispatched together: the synchronous guard starts one run
  vi.mocked(getCaseDetail).mockResolvedValue(RECOVERY.extract.caseDetail());
  let finish;
  vi.mocked(extractEntities).mockReturnValue(new Promise((resolve) => (finish = resolve)));
  const { user } = openReview();
  await user.click(await screen.findByRole("button", { name: RECOVERY.extract.open }));
  const confirm = screen.getByRole("button", { name: RECOVERY.extract.confirm });
  confirm.click();
  confirm.click();

  await waitFor(() => expect(extractEntities).toHaveBeenCalledTimes(1));
  finish({});
  await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
  expect(extractEntities).toHaveBeenCalledTimes(1);
});

it("does not extract again while the FIR editor holds unsaved text", async () => {
  vi.mocked(getCaseDetail).mockResolvedValue(
    detail(registeredCase(), { transcript: versioned(2), entities: staleEntities, fir_draft: currentDraft }),
  );
  const { user } = openReview();
  await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
  await user.type(screen.getByDisplayValue("FIR text"), " more");

  expect(screen.getByRole("button", { name: RECOVERY.extract.open }).disabled).toBe(true);
  expect(screen.getAllByText("Save or cancel your changes to the FIR text first.").length).toBeGreaterThan(0);
});

describe("review actions for an out-of-date draft", () => {
  it("cannot mark a stale DRAFT as reviewed", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(2), entities: currentEntities, fir_draft: staleDraft }),
    );
    openReview();
    expect(
      await screen.findByText(/must be regenerated from the current transcript\s+before it can be reviewed or approved/),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Mark as Reviewed" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve FIR" })).toBeNull();
    // Regeneration stays available with current information
    expect(screen.getByRole("button", { name: "Regenerate FIR draft" }).disabled).toBe(false);
  });

  it("cannot approve a stale REVIEWED draft, but can still return or reject it", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "REVIEWED" }), {
        transcript: versioned(1), entities: currentEntities, fir_draft: { ...draft("REVIEWED"), is_stale: true },
      }),
    );
    openReview();
    await screen.findByText(/before it can be reviewed or approved/);
    expect(screen.queryByRole("button", { name: "Approve FIR" })).toBeNull();
    expect(screen.getByRole("button", { name: "Return to Draft" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reject FIR" })).toBeTruthy();
  });

  it.each([
    ["DRAFT", ["Mark as Reviewed"]],
    // The draft is no longer approved here (M5): field review approves
    ["REVIEWED", ["Return to Draft", "Reject FIR"]],
  ])("keeps the actions of a current %s draft unchanged", async (status, buttons) => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status }), {
        transcript: versioned(1), entities: currentEntities, fir_draft: { ...draft(status), is_stale: false },
      }),
    );
    openReview();
    for (const name of buttons) expect(await screen.findByRole("button", { name })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve FIR" })).toBeNull();
    if (status === "REVIEWED") expect(screen.getByTestId("approval-moved").textContent).toMatch(/field review/);
    expect(screen.queryByText(/before it can be reviewed or approved/)).toBeNull();
    // Step 6: a current draft can be regenerated (after confirmation), never as a stale-draft step
    expect(screen.getByRole("button", { name: "Regenerate FIR draft" }).disabled).toBe(false);
    // The regeneration reminder for a current draft (exact approved wording)
    expect(screen.getByText(DRAFT_NOTE).getAttribute("role")).toBe("note");
    expect(screen.queryByText(/This draft was generated from an earlier transcript version/)).toBeNull();
  });

  it("still marks a current draft as reviewed", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
    );
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Mark as Reviewed" }));
    await waitFor(() =>
      expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REVIEWED", ""),
    );
  });
});

// ============== Entities panel (Step 6) ==============

const TEXT_V1 = "Recorded statement v1";
const currentWithProvenance = (overrides = {}) => ({
  ...entities,
  person_names: ["Asha"],
  raw_entities: [],
  source_transcript_id: "t1",
  source_version_number: 1,
  extracted_at: STAMP,
  is_stale: false,
  incident: TEXT_V1,
  ...overrides,
});

describe("Entities panel on the review page", () => {
  it("replaces the old entity lists", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    openReview();
    expect(await screen.findByTestId("entity-provenance")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit extracted information" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Incident Statement" })).toBeTruthy();
    // The old comma-separated editor and its per-list Edit buttons are gone
    expect(screen.queryByPlaceholderText("Comma-separated values")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Incident Summary" })).toBeNull();
  });

  it("still runs the first extraction directly, without a confirmation", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase(), { transcript: versioned(1) }))
      .mockResolvedValue(detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }));
    vi.mocked(extractEntities).mockResolvedValue({});
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Extract information" }));

    await waitFor(() => expect(extractEntities).toHaveBeenCalledWith(CASE_ID));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(await screen.findByRole("button", { name: "Edit extracted information" })).toBeTruthy();
  });

  it("holds back leaving with unsaved entity edits", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Edit extracted information" }));
    await user.type(screen.getByLabelText("Locations"), "Civil Lines");
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(screen.getByRole("alertdialog").textContent).toMatch(/changes to the extracted information have not been saved/);
  });

  it("cannot be edited or regenerated in a final case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), {
        transcript: versioned(1), entities: currentWithProvenance(), fir_draft: { ...draft("APPROVED"), is_stale: false },
      }),
    );
    openReview();
    await screen.findByTestId("entity-provenance");
    expect(screen.queryByRole("button", { name: "Edit extracted information" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Regenerate FIR draft" })).toBeNull();
  });
});

describe("Re-extraction while edits are unsaved", () => {
  it("is blocked when entity edits are kept across a correction that made the information stale", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }))
      .mockResolvedValue(
        detail(registeredCase(), { transcript: versioned(2), entities: currentWithProvenance({ is_stale: true }) }),
      );
    vi.mocked(createTranscriptRevision).mockResolvedValue({ ...versioned(2), version_created: true });
    const { user } = openReview();

    await user.click(await screen.findByRole("button", { name: "Edit extracted information" }));
    await user.type(screen.getByLabelText("Locations"), "Civil Lines");
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "Misheard word");
    await user.click(screen.getByRole("button", { name: "Save as new version" }));
    await screen.findByText(/Version 2 saved\. Version 1/);

    // The entity edits are kept (now read-only) and block extracting again
    expect(screen.getByLabelText("Locations").value).toBe("Civil Lines");
    const button = screen.getByRole("button", { name: "Extract again from the current transcript" });
    expect(button.disabled).toBe(true);
    expect(screen.getByText("Save or cancel your changes to the extracted information first.")).toBeTruthy();
    await user.click(button);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(extractEntities).not.toHaveBeenCalled();
  });

  it("is refused at confirmation if FIR text became unsaved after the dialog opened", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), {
        transcript: versioned(2), entities: currentWithProvenance({ is_stale: true }), fir_draft: currentDraft,
      }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Extract again from the current transcript" }));
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    // Edits made while the dialog is open (not possible by pointer in a browser,
    // but the action path must not rely on that)
    await user.click(screen.getByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " more");
    await user.click(screen.getByRole("button", { name: "Replace and extract again" }));

    expect(extractEntities).not.toHaveBeenCalled();
    expect(useStore.getState().error).toBe("Save or cancel your changes to the FIR text first.");
    expect(screen.getByDisplayValue("FIR text more")).toBeTruthy();
  });
});

describe("Regenerating after editing the extracted information", () => {
  it("offers regeneration of a current draft, only after confirmation and never automatically", async () => {
    const before = detail(registeredCase(), {
      transcript: versioned(1), entities: currentWithProvenance(), fir_draft: currentDraft,
    });
    vi.mocked(getCaseDetail).mockResolvedValue(before);
    vi.mocked(updateEntities).mockResolvedValue(currentWithProvenance({ locations: ["Lakeview Gate"] }));
    vi.mocked(regenerateFIR).mockResolvedValue({ status: "DRAFT" });
    const { user } = openReview();

    await user.click(await screen.findByRole("button", { name: "Edit extracted information" }));
    await user.type(screen.getByLabelText("Locations"), "Lakeview Gate");
    // Unsaved entity edits block regeneration
    expect(screen.getByRole("button", { name: "Regenerate FIR draft" }).disabled).toBe(true);
    expect(screen.getByText("Save or cancel your changes to the extracted information first.")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Lakeview Gate");
    expect(updateEntities).toHaveBeenCalledWith(CASE_ID, { locations: ["Lakeview Gate"] });
    expect(regenerateFIR).not.toHaveBeenCalled();

    const regenerate = screen.getByRole("button", { name: "Regenerate FIR draft" });
    expect(regenerate.disabled).toBe(false);
    await user.click(regenerate);
    expect(within(screen.getByRole("alertdialog")).getByText(/including any manual edits/)).toBeTruthy();
    expect(regenerateFIR).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Replace and regenerate" }));

    await waitFor(() => expect(regenerateFIR).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    expect(useStore.getState().successMessage).toMatch(/must be reviewed before approval/);
  });

  it("is not offered for a current draft while the information is out of date", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), {
        transcript: versioned(2), entities: currentWithProvenance({ is_stale: true }), fir_draft: currentDraft,
      }),
    );
    openReview();
    await screen.findByTestId("entity-provenance");
    expect(screen.queryByRole("button", { name: "Regenerate FIR draft" })).toBeNull();
    expect(regenerateFIR).not.toHaveBeenCalled();
  });
});

// ============== People panel (Step 7, read-only) ==============

const peoplePanel = async () =>
  (await screen.findByRole("heading", { name: "People and Roles" })).closest(".card");

const extractedPerson = (overrides = {}) => ({
  id: "p1", case_id: CASE_ID, name: "Asha", origin: "EXTRACTED", extracted_from_transcript_id: "t1",
  roles: ["COMPLAINANT"], confirmed_against_transcript_id: null, confirmed_at: null,
  confirmed_by_label: null, confirmed_by_identity_assurance: null, is_confirmation_current: false,
  is_stale: false, created_at: STAMP, updated_at: STAMP, ...overrides,
});

describe("People panel on the review page", () => {
  it("is shown below the extracted entities and loads the case's people", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    vi.mocked(getPeople).mockResolvedValue({
      case_id: CASE_ID, current_transcript_id: "t1", people: [extractedPerson()],
    });
    openReview();
    const panel = await peoplePanel();

    const entitiesHeading = screen.getByRole("heading", { name: "Extracted Entities" });
    const officerHeading = screen.getByRole("heading", { name: "Officer Details" });
    const FOLLOWING = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(entitiesHeading.compareDocumentPosition(panel) & FOLLOWING).toBeTruthy();
    expect(panel.compareDocumentPosition(officerHeading) & FOLLOWING).toBeTruthy();

    expect(getPeople).toHaveBeenCalledWith(CASE_ID);
    expect(await within(panel).findByRole("heading", { name: "Asha" })).toBeTruthy();
    expect(panel.textContent).toContain("AI-extracted from the current transcript version (version 1).");
    expect(panel.textContent).toContain("Complainant");
    // Import, add, and for the person: confirm and remove (an extracted
    // person has no rename); nothing is confirmed or removed by itself
    expect(within(panel).queryAllByRole("button").map((button) => button.textContent)).toEqual([
      "Import people from the extracted information", "Add person", "Confirm Asha", "Remove person (Asha)",
    ]);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(within(panel).getAllByRole("checkbox").map((box) => box.checked)).toEqual([
      true, false, false, false, false, false,
    ]);
  });

  it("is shown, with its empty state, for a case without a transcript", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    const panel = await peoplePanel();
    expect(
      await within(panel).findByText("No people yet. Import them from the extracted information, or add a person."),
    ).toBeTruthy();
    expect(screen.getByLabelText("Complaint recording")).toBeTruthy();
  });

  it("loads the people again after a transcript correction, without extra case reloads", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(
        detail(registeredCase(), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
      )
      .mockResolvedValue(
        detail(registeredCase(), { transcript: versioned(2), entities: staleEntities, fir_draft: staleDraft }),
      );
    vi.mocked(getPeople).mockImplementation(async () => ({
      ...peopleAsShown(),
      people: [extractedPerson({ is_stale: useStore.getState().transcript?.id !== "t1" })],
    }));
    vi.mocked(createTranscriptRevision).mockResolvedValue({ ...versioned(2), version_created: true });
    const { user } = openReview();
    const panel = await peoplePanel();
    await within(panel).findByText(/AI-extracted from the current transcript version/);

    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "Misheard word");
    await user.click(screen.getByRole("button", { name: "Save as new version" }));

    expect(await within(panel).findByText(/AI-extracted from an earlier transcript version/)).toBeTruthy();
    expect(getPeople).toHaveBeenCalledTimes(2);
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    expect(within(panel).queryByText(/The transcript changed since/)).toBeNull();
  });

  it("loads the people again after extracting again", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase(), { transcript: versioned(2), entities: staleEntities }))
      .mockResolvedValue(detail(registeredCase(), { transcript: versioned(2), entities: currentEntities }));
    vi.mocked(extractEntities).mockResolvedValue({});
    const { user } = openReview();
    await peoplePanel();
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(1));

    await user.click(await screen.findByRole("button", { name: "Extract again from the current transcript" }));
    await user.click(screen.getByRole("button", { name: "Replace and extract again" }));

    await waitFor(() => expect(extractEntities).toHaveBeenCalledWith(CASE_ID));
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
  });

  it("warns when the people were checked against another version, and reloads the case once", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    vi.mocked(getPeople).mockResolvedValue({ case_id: CASE_ID, current_transcript_id: "t2", people: [] });
    openReview();
    const panel = await peoplePanel();

    expect(await within(panel).findByText(/The transcript changed since this page was loaded/)).toBeTruthy();
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
  });

  it("is read-only in a final case", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), {
        transcript: versioned(1), entities: currentWithProvenance(), fir_draft: { ...draft("APPROVED"), is_stale: false },
      }),
    );
    vi.mocked(getPeople).mockResolvedValue({
      case_id: CASE_ID, current_transcript_id: "t1", people: [extractedPerson()],
    });
    openReview();
    const panel = await peoplePanel();
    expect(await within(panel).findByRole("heading", { name: "Asha" })).toBeTruthy();
    expect(within(panel).getByText("This case is approved. The people below are shown read-only.")).toBeTruthy();
    expect(within(panel).queryAllByRole("button")).toHaveLength(0);
  });

  it("holds back leaving with a typed name that has not been added", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    const { user } = openReview();
    await peoplePanel();
    await user.type(screen.getByLabelText("Name of the person"), "Meera Iyer");
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(screen.getByRole("alertdialog").textContent).toMatch(
      /A name you typed under People and Roles has not been saved/,
    );
    await user.click(screen.getByRole("button", { name: "Stay and keep editing" }));
    expect(screen.getByLabelText("Name of the person").value).toBe("Meera Iyer");
  });

  it("does not hold back leaving the page with an empty name field", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }),
    );
    const { user } = openReview();
    await peoplePanel();
    await user.click(screen.getByRole("link", { name: "← Back to Dashboard" }));
    expect(await screen.findByText("Dashboard page")).toBeTruthy();
  });
});

// ============== Rendering hygiene ==============

describe("left column", () => {
  it("gives every panel its own key (no duplicate-key warning)", async () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      vi.mocked(getCaseDetail).mockResolvedValue(
        detail(registeredCase(), {
          transcript: versioned(1), entities: currentWithProvenance(), fir_draft: currentDraft,
        }),
      );
      openReview();
      // Registration card, transcript, entities and people all rendered together
      await screen.findByRole("heading", { name: "People and Roles" });
      expect(await screen.findByText("Viewing Version 1 — Original (current version)")).toBeTruthy();
      expect(screen.getByTestId("entity-provenance")).toBeTruthy();
      expect(screen.getAllByRole("heading").some((h) => /Registration/i.test(h.textContent))).toBe(true);

      const duplicateKeys = errors.mock.calls.filter((args) =>
        args.some((arg) => typeof arg === "string" && arg.includes("same key")),
      );
      expect(duplicateKeys).toEqual([]);
    } finally {
      errors.mockRestore();
    }
  });
});


// ============== Final corrections: status guard, re-extraction, draft reminder ==============

// The click handler itself, as React holds it: used only to show that the
// handler refuses even when the disabled button would not let it run
const reactOnClick = (element) =>
  element[Object.keys(element).find((key) => key.startsWith("__reactProps"))].onClick;
const isDisabled = (element) => element.matches(":disabled");
const withDraft = (status = "DRAFT") =>
  detail(registeredCase(), {
    transcript: versioned(1), entities: currentWithProvenance(), fir_draft: { ...draft(status), is_stale: false },
  });

const MAKE_DIRTY = {
  "FIR text": async (user) => {
    await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " more");
    return () => expect(screen.getByDisplayValue("FIR text more")).toBeTruthy();
  },
  "transcript correction": async (user) => {
    await user.click(await screen.findByRole("button", { name: "Correct transcript" }));
    await user.type(screen.getByLabelText("Corrected transcript text"), " corrected");
    return () => expect(screen.getByLabelText("Corrected transcript text").value).toMatch(/ corrected$/);
  },
  "extracted information": async (user) => {
    await user.click(await screen.findByRole("button", { name: "Edit extracted information" }));
    await user.type(screen.getByLabelText("Locations"), "Civil Lines");
    return () => expect(screen.getByLabelText("Locations").value).toBe("Civil Lines");
  },
  "people and roles": async (user) => {
    await user.type(await screen.findByLabelText("Name of the person"), "Meera Iyer");
    return () => expect(screen.getByLabelText("Name of the person").value).toBe("Meera Iyer");
  },
};

describe("status changes while anything is unsaved", () => {
  it.each(Object.keys(MAKE_DIRTY))("are blocked by unsaved %s, in the buttons and the handler", async (panel) => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft());
    const { user } = openReview();
    const stillThere = await MAKE_DIRTY[panel](user);

    const button = screen.getByRole("button", { name: "Mark as Reviewed" });
    expect(isDisabled(button)).toBe(true);
    const reason =
      `Save or discard your unsaved changes first (${panel}). The status cannot be changed while changes are outstanding.`;
    expect(screen.getByText(reason).getAttribute("role")).toBe("status");

    await act(async () => reactOnClick(button)());
    expect(updateCaseStatus).not.toHaveBeenCalled();
    expect(useStore.getState().error).toBe(reason);
    // Nothing typed was discarded
    stillThere();
  });

  it("are blocked by unsaved registration details", async () => {
    // The registration can be edited only before a draft exists; an open
    // edit stays open (and unsaved) when the draft is then generated
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase(), { transcript: versioned(1), entities: currentWithProvenance() }))
      .mockResolvedValue(withDraft());
    vi.mocked(generateFIR).mockResolvedValue({});
    const { user } = openReview();
    // Filled in, so that only the unsaved registration can stop the change
    await user.click(await screen.findByRole("button", { name: "Edit registration" }));
    await user.type(screen.getByLabelText(/Phone number/), "+91 98765 43210");
    await user.click(screen.getByRole("button", { name: "Generate FIR draft" }));

    const button = await screen.findByRole("button", { name: "Mark as Reviewed" });
    expect(isDisabled(button)).toBe(true);
    const reason =
      "Save or discard your unsaved changes first (registration details). The status cannot be changed while changes are outstanding.";
    expect(screen.getByText(reason)).toBeTruthy();
    await act(async () => reactOnClick(button)());
    expect(updateCaseStatus).not.toHaveBeenCalled();
    expect(useStore.getState().error).toBe(reason);
    expect(screen.getByLabelText(/Phone number/).value).toBe("+91 98765 43210");
  });

  it("block rejection too, naming every panel with unsaved changes", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft("REVIEWED"));
    const { user } = openReview();
    await MAKE_DIRTY["people and roles"](user);
    await MAKE_DIRTY["transcript correction"](user);

    const reject = screen.getByRole("button", { name: "Reject FIR" });
    expect(isDisabled(reject)).toBe(true);
    expect(
      screen.getAllByText(/unsaved changes first \(transcript correction, people and roles\)/).length,
    ).toBeGreaterThan(0);
    await act(async () => reactOnClick(reject)());
    expect(updateCaseStatus).not.toHaveBeenCalled();
  });

  it("are available again once the change is discarded, and work as before", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft());
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();
    await MAKE_DIRTY["people and roles"](user);
    expect(isDisabled(screen.getByRole("button", { name: "Mark as Reviewed" }))).toBe(true);

    await user.clear(screen.getByLabelText("Name of the person"));
    const button = screen.getByRole("button", { name: "Mark as Reviewed" });
    expect(isDisabled(button)).toBe(false);
    expect(screen.queryByText(/Save or discard your unsaved changes first/)).toBeNull();
    await user.click(button);
    await waitFor(() =>
      expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REVIEWED", ""),
    );
  });

  it("are available with nothing unsaved", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft("REVIEWED"));
    openReview();
    for (const name of ["Return to Draft", "Reject FIR"]) {
      expect(isDisabled(await screen.findByRole("button", { name }))).toBe(false);
    }
    expect(screen.queryByText(/Save or discard your unsaved changes first/)).toBeNull();
  });
});

describe("re-extraction and people", () => {
  it("explains that people are kept, may become out of date, and may be duplicated by a new import", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(2), entities: staleEntities }),
    );
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Extract again from the current transcript" }));

    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "People already added to this case, and their roles, are kept.",
      "People imported from the earlier extraction may then be shown as from an earlier transcript version.",
      "Importing people from the new extraction may add further records with the same names.",
      "You can review the list and remove duplicate records yourself under People and Roles.",
    ]);
    // Read as part of the dialog's description
    expect(document.getElementById(dialog.getAttribute("aria-describedby")).textContent).toContain(
      "remove duplicate records yourself",
    );
    expect(extractEntities).not.toHaveBeenCalled();
  });

  it("is not shown in the regeneration dialog", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft());
    const { user } = openReview();
    await user.click(await screen.findByRole("button", { name: "Regenerate FIR draft" }));
    expect(within(screen.getByRole("alertdialog")).queryByText(/People already added/)).toBeNull();
  });
});

describe("draft reminder after editing the extracted information", () => {
  const SAVED_HERE = "You saved changes to the extracted information on this page.";

  it("is shown prominently beside the status actions after a save, until the draft is regenerated", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft());
    vi.mocked(updateEntities).mockResolvedValue(currentWithProvenance({ locations: ["Lakeview Gate"], updated_at: "2026-11-18T10:00:00Z" }));
    vi.mocked(regenerateFIR).mockResolvedValue({});
    const { user } = openReview();

    await screen.findByRole("button", { name: "Mark as Reviewed" });
    expect(screen.queryByText(new RegExp(SAVED_HERE))).toBeNull();

    await user.click(screen.getByRole("button", { name: "Edit extracted information" }));
    await user.type(screen.getByLabelText("Locations"), "Lakeview Gate");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    const reminder = await screen.findByText(new RegExp(SAVED_HERE));
    expect(reminder.textContent).toBe(`${SAVED_HERE} ${DRAFT_NOTE}`);
    expect(reminder.closest("[role=status]")).toBeTruthy();
    // Not an automatic update, and the status is not blocked by a saved change
    expect(regenerateFIR).not.toHaveBeenCalled();
    expect(isDisabled(screen.getByRole("button", { name: "Mark as Reviewed" }))).toBe(false);

    await user.click(screen.getByRole("button", { name: "Regenerate FIR draft" }));
    await user.click(screen.getByRole("button", { name: "Replace and regenerate" }));
    await waitFor(() => expect(regenerateFIR).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByText(new RegExp(SAVED_HERE))).toBeNull());
  });

  it("is not shown when nothing was saved on this page, and claims nothing about earlier edits", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft());
    openReview();
    await screen.findByRole("button", { name: "Mark as Reviewed" });
    expect(screen.queryByText(new RegExp(SAVED_HERE))).toBeNull();
    // The general reminder is always beside the regeneration action
    expect(screen.getByText(DRAFT_NOTE).getAttribute("role")).toBe("note");
    expect(screen.queryByText(/outdated|is out of date because/i)).toBeNull();
  });
});

// ============== Officer attribution (rejected_by) ==============

describe("officer attribution on the FIR draft", () => {
  // A current draft in the given status, with the given officer names
  const attributed = (status, names = {}) =>
    detail(registeredCase({ status }), {
      transcript: versioned(1),
      entities: currentEntities,
      fir_draft: { ...currentDraft, status, rejected_by: null, ...names },
    });

  it("names the rejecting officer of a rejected draft, separately from the reviewer", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      attributed("REJECTED", { reviewed_by: "Officer A", rejected_by: "Officer B" }),
    );
    openReview();
    expect(await screen.findByText("Rejected by: Officer B")).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer A")).toBeTruthy();
    // The reviewer is never shown as the rejecting officer
    expect(screen.queryByText("Rejected by: Officer A")).toBeNull();
    expect(screen.queryByText(/Approved by:/)).toBeNull();
  });

  it("says the rejecting officer was not recorded, and never names the reviewer instead", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      attributed("REJECTED", { reviewed_by: "Officer A", rejected_by: null }),
    );
    openReview();
    expect(await screen.findByText("Rejected by: Not recorded")).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer A")).toBeTruthy();
    expect(screen.queryByText("Rejected by: Officer A")).toBeNull();
  });

  it("says not recorded for a rejected draft from before rejection attribution existed", async () => {
    const { rejected_by: _omitted, ...older } = attributed("REJECTED", { reviewed_by: "Officer A" })
      .fir_draft;
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "REJECTED" }), {
        transcript: versioned(1), entities: currentEntities, fir_draft: older,
      }),
    );
    openReview();
    expect(await screen.findByText("Rejected by: Not recorded")).toBeTruthy();
  });

  it("shows the reviewer of a reviewed draft and nothing about a rejection", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(attributed("REVIEWED", { reviewed_by: "Officer A" }));
    openReview();
    expect(await screen.findByText("Reviewed by: Officer A")).toBeTruthy();
    expect(screen.queryByText(/rejected by/i)).toBeNull();
    expect(screen.queryByText(/Approved by:/)).toBeNull();
  });

  it("shows the reviewer and the approver of an approved draft", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      attributed("APPROVED", { reviewed_by: "Officer A", approved_by: "Officer G" }),
    );
    openReview();
    expect(await screen.findByText("Approved by: Officer G")).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer A")).toBeTruthy();
    expect(screen.queryByText(/rejected by/i)).toBeNull();
  });

  it("keeps an earlier rejection visible, as earlier, after the draft is edited and reviewed again", async () => {
    // Rejected by B, then edited: back in DRAFT, the reviewer cleared, the rejection kept
    vi.mocked(getCaseDetail).mockResolvedValueOnce(
      attributed("DRAFT", { reviewed_by: null, rejected_by: "Officer B" }),
    );
    vi.mocked(getCaseDetail).mockResolvedValue(
      attributed("REVIEWED", { reviewed_by: "Officer C", rejected_by: "Officer B" }),
    );
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();

    expect(await screen.findByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.queryByText(/Reviewed by:/)).toBeNull();
    expect(screen.queryByText(/^Rejected by:/)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Mark as Reviewed" }));

    expect(await screen.findByText("Reviewed by: Officer C")).toBeTruthy();
    expect(screen.getByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.queryByText(/^Rejected by:/)).toBeNull();
    expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REVIEWED", "");
  });

  it("keeps an earlier rejection visible on an approved draft", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      attributed("APPROVED", { reviewed_by: "Officer C", approved_by: "Officer G", rejected_by: "Officer B" }),
    );
    openReview();
    expect(await screen.findByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer C")).toBeTruthy();
    expect(screen.getByText("Approved by: Officer G")).toBeTruthy();
    expect(screen.queryByText(/^Rejected by:/)).toBeNull();
  });
});

// ============== Rejection reason (rejection_reason) ==============

describe("rejection reason on the FIR draft", () => {
  const R1 = "Rejected: the place of the incident is incomplete.";
  const R2 = "Rejected: the time of the incident was not checked.";

  // A current draft in the given status, with the given draft fields
  const withDraft = (status, fields = {}) =>
    detail(registeredCase({ status }), {
      transcript: versioned(1),
      entities: currentEntities,
      fir_draft: { ...currentDraft, status, rejected_by: null, rejection_reason: null, ...fields },
    });

  it("shows the reason of the current rejection", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("REJECTED", { reviewed_by: "Officer A", rejected_by: "Officer B", rejection_reason: R1 }),
    );
    openReview();
    expect(await screen.findByText(`Rejection reason: ${R1}`)).toBeTruthy();
    expect(screen.getByText("Rejected by: Officer B")).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer A")).toBeTruthy();
    expect(screen.queryByText(/Previous rejection reason/)).toBeNull();
  });

  it("says not recorded when the current rejection gave no reason", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("REJECTED", { reviewed_by: "Officer A", rejected_by: "Officer B" }),
    );
    openReview();
    expect(await screen.findByText("Rejection reason: Not recorded")).toBeTruthy();
    expect(screen.getByText("Rejected by: Officer B")).toBeTruthy();
  });

  it("shows an earlier rejection reason, as earlier, on a draft back in DRAFT", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("DRAFT", { rejected_by: "Officer B", rejection_reason: R1 }),
    );
    openReview();
    expect(await screen.findByText(`Previous rejection reason: ${R1}`)).toBeTruthy();
    expect(screen.getByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.queryByText(/^Rejection reason:/)).toBeNull();
    expect(screen.queryByText(/^Rejected by:/)).toBeNull();
  });

  it("shows an earlier rejection reason on a draft reviewed again", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("REVIEWED", { reviewed_by: "Officer C", rejected_by: "Officer B", rejection_reason: R1 }),
    );
    openReview();
    expect(await screen.findByText(`Previous rejection reason: ${R1}`)).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer C")).toBeTruthy();
    expect(screen.getByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.queryByText(/^Rejection reason:/)).toBeNull();
  });

  it("shows an earlier rejection reason on an approved draft, not the approval note", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("APPROVED", {
        reviewed_by: "Officer C", approved_by: "Officer D", rejected_by: "Officer B",
        rejection_reason: R1, officer_notes: "Approved after the place was completed.",
      }),
    );
    openReview();
    expect(await screen.findByText(`Previous rejection reason: ${R1}`)).toBeTruthy();
    expect(screen.getByText("Reviewed by: Officer C")).toBeTruthy();
    expect(screen.getByText("Approved by: Officer D")).toBeTruthy();
    expect(screen.getByText("Previously rejected by: Officer B")).toBeTruthy();
    expect(screen.queryByText(/rejection reason: Approved after/i)).toBeNull();
  });

  it("never shows the general officer notes as a rejection reason", async () => {
    // A rejection without a reason, whose draft has general notes
    vi.mocked(getCaseDetail).mockResolvedValueOnce(
      withDraft("REJECTED", { rejected_by: "Officer B", officer_notes: "General note, not a reason." }),
    );
    // A draft never rejected, with general notes
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("APPROVED", {
        reviewed_by: "Officer C", approved_by: "Officer D", officer_notes: "General note, not a reason.",
      }),
    );
    const first = openReview();
    expect(await screen.findByText("Rejection reason: Not recorded")).toBeTruthy();
    expect(screen.queryByText(/reason: General note/)).toBeNull();
    first.unmount();

    openReview();
    expect(await screen.findByText("Approved by: Officer D")).toBeTruthy();
    expect(screen.queryByText(/rejection reason/i)).toBeNull();
    expect(screen.queryByText(/rejected by/i)).toBeNull();
  });

  it("shows the latest reason after a second rejection, never the earlier one", async () => {
    // Reviewed again after an earlier rejection (R1 by Officer B) ...
    vi.mocked(getCaseDetail).mockResolvedValueOnce(
      withDraft("REVIEWED", { reviewed_by: "Officer C", rejected_by: "Officer B", rejection_reason: R1 }),
    );
    // ... then rejected again, with R2, by Officer E
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft("REJECTED", { reviewed_by: "Officer C", rejected_by: "Officer E", rejection_reason: R2 }),
    );
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();
    expect(await screen.findByText(`Previous rejection reason: ${R1}`)).toBeTruthy();

    await user.type(screen.getByPlaceholderText("Add any notes..."), R2);
    await user.click(screen.getByRole("button", { name: "Reject FIR" }));

    expect(await screen.findByText(`Rejection reason: ${R2}`)).toBeTruthy();
    expect(screen.getByText("Rejected by: Officer E")).toBeTruthy();
    expect(screen.queryByText(new RegExp(R1.replace(/[.]/g, "\\.")))).toBeNull();
    expect(screen.queryByText(/Previous rejection reason/)).toBeNull();
    expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REJECTED", R2);
  });
});

// ============== Extraction review warnings ==============

describe("Extraction review warnings on the review page", () => {
  const WORDING = "पहले 5000 और फिर 3000 रुपए debit हुए, total 9000";
  const warning = {
    entity_group: "REVIEW_WARNING", word: WORDING, start: 0, end: WORDING.length, score: null,
    source: "rule", warning: "amount_total_mismatch", status: "mismatch", transaction: "outflow",
    components: [
      { word: "5000", start: 5, end: 9, normalized: 5000, approximate: false },
      { word: "3000", start: 18, end: 22, normalized: 3000, approximate: false },
    ],
    calculated_sum: 8000,
    stated_total: { word: "9000", start: 44, end: 48, normalized: 9000, approximate: false },
    discrepancy: 1000, approximate: false, currency: "INR", review: "officer_review_required",
  };
  const unverifiable = {
    ...warning, warning: "amount_total_unverifiable", status: "unverifiable",
    components: [{ word: "दो तीन हज़ार", start: 0, end: 11, normalized: null, approximate: false }, warning.components[1]],
    calculated_sum: null, discrepancy: null,
  };
  const withWarnings = (raw, status = "DRAFT") =>
    detail(registeredCase({ status }), {
      transcript: versioned(1),
      entities: { ...currentEntities, raw_entities: raw },
      fir_draft: { ...draft(status), is_stale: false },
    });

  it("shows a mismatch apart from the FIR draft, leaving the draft text as it is", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withWarnings([warning]));
    openReview();
    const section = await screen.findByRole("region", { name: "Extraction review warnings" });
    expect(within(section).getByText("Officer verification required")).toBeTruthy();
    expect(within(section).getByText("Stated total does not match the amounts")).toBeTruthy();
    expect(within(section).getByText("₹8,000")).toBeTruthy();
    expect(within(section).getByText(/\+₹1,000/)).toBeTruthy();
    // Not inside the FIR draft card, and the draft text is unchanged
    const draftCard = screen.getByRole("heading", { name: "FIR Draft" }).closest(".card");
    expect(draftCard.contains(section)).toBe(false);
    expect(within(draftCard).getByText("FIR text")).toBeTruthy();
    expect(within(draftCard).queryByText(/Stated total/)).toBeNull();
  });

  it("shows an unverifiable total", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withWarnings([unverifiable]));
    openReview();
    const section = await screen.findByRole("region", { name: "Extraction review warnings" });
    expect(within(section).getByText("Stated total could not be checked")).toBeTruthy();
    expect(within(section).getByText(/दो तीन हज़ार/)).toBeTruthy();
    expect(within(section).getAllByText("not available").length).toBe(2);
  });

  it("shows no warning section when there are no warnings", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withWarnings([]));
    openReview();
    await screen.findByRole("heading", { name: "FIR Draft" });
    await screen.findByRole("button", { name: "Mark as Reviewed" });
    expect(screen.queryByText("Extraction review warnings")).toBeNull();
    expect(screen.queryByText("Officer verification required")).toBeNull();
  });

  it("keeps the draft review workflow unchanged (approval is field review)", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withWarnings([warning], "REVIEWED"));
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();
    await screen.findByRole("region", { name: "Extraction review warnings" });
    for (const name of ["Return to Draft", "Reject FIR"]) {
      expect(screen.getByRole("button", { name }).disabled).toBe(false);
    }
    expect(screen.queryByRole("button", { name: "Approve FIR" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Reject FIR" }));
    await waitFor(() =>
      expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REJECTED", ""),
    );
    // The draft route is never asked to approve
    expect(updateCaseStatus).not.toHaveBeenCalledWith(CASE_ID, "APPROVED", expect.anything());
    // Nothing else is sent: no entity, transcript or draft update
    expect(updateEntities).not.toHaveBeenCalled();
    expect(updateTranscript).not.toHaveBeenCalled();
  });
});

// ============== Signed-in officer (server-side identity) ==============

describe("the signed-in officer", () => {
  const OFFICER = {
    id: "0f000000-0000-0000-0000-000000000001",
    badge_id: "MH-1234",
    name: "Asha Inspector",
    police_station: "Lakeview P.S.",
  };
  const withDraft = (fields) =>
    detail(registeredCase({ status: fields.status ?? "DRAFT" }), {
      transcript: versioned(1),
      entities: currentEntities,
      fir_draft: { ...currentDraft, ...fields },
    });

  beforeEach(() => {
    useAuth.setState({ status: "authenticated", officer: OFFICER });
  });

  it("shows the signed-in officer instead of a name field, and sends no name", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft({}));
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();

    expect(await screen.findByTestId("acting-officer")).toHaveProperty(
      "textContent", "Asha Inspector (MH-1234)",
    );
    expect(screen.queryByPlaceholderText("Enter your name")).toBeNull();
    expect(screen.queryByLabelText(/Officer Name/i)).toBeNull();

    await user.type(screen.getByPlaceholderText("Add any notes..."), "Checked.");
    await user.click(screen.getByRole("button", { name: "Mark as Reviewed" }));

    await waitFor(() =>
      expect(updateCaseStatus).toHaveBeenCalledWith(CASE_ID, "REVIEWED", "Checked."),
    );
    // Three arguments only: case, status and notes. No officer name.
    expect(vi.mocked(updateCaseStatus).mock.calls[0]).toHaveLength(3);
  });

  it("no longer asks for a name before a status change", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(withDraft({}));
    vi.mocked(updateCaseStatus).mockResolvedValue({});
    const { user } = openReview();

    await user.click(await screen.findByRole("button", { name: "Mark as Reviewed" }));

    await waitFor(() => expect(updateCaseStatus).toHaveBeenCalledTimes(1));
    expect(useStore.getState().error).not.toBe("Please enter officer name");
  });

  it("marks officer names recorded before sign-in as not verified", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft({
        status: "APPROVED",
        reviewed_by: "Legacy Reviewer", reviewed_by_officer_id: null,
        approved_by: "Asha Inspector (MH-1234)", approved_by_officer_id: OFFICER.id,
        rejected_by: "Legacy Rejecter", rejected_by_officer_id: null,
      }),
    );
    openReview();

    expect(await screen.findByText("Reviewed by: Legacy Reviewer")).toBeTruthy();
    expect(screen.getByText("Approved by: Asha Inspector (MH-1234)")).toBeTruthy();
    expect(screen.getByTestId("unverified-officer-labels").textContent).toBe(
      "Not verified (recorded before officer sign-in): reviewer, rejecting officer.",
    );
  });

  it("marks nothing when every name was recorded from a signed-in session", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      withDraft({
        status: "REVIEWED",
        reviewed_by: "Asha Inspector (MH-1234)", reviewed_by_officer_id: OFFICER.id,
      }),
    );
    openReview();

    expect(await screen.findByText("Reviewed by: Asha Inspector (MH-1234)")).toBeTruthy();
    expect(screen.queryByTestId("unverified-officer-labels")).toBeNull();
  });
});

// ============== Background processing of the recording ==============

describe("processing of the recording on the case page", () => {
  const MESSAGE = "The speech-to-text service did not answer in time. Retry.";
  const status = (processing_status, extra = {}) => ({
    case_id: CASE_ID, processing_status, processing_error_code: null,
    processing_error_message: null, processing_attempts: 1,
    processing_updated_at: "2026-11-22T10:00:00Z", ...extra,
  });
  const caseAt = (processing_status, extra = {}) =>
    registeredCase({ processing_status, processing_updated_at: "2026-11-22T10:00:00Z",
                     processing_attempts: 1, ...extra });
  const advance = (ms) => act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

  beforeEach(() => {
    // Fake timers for the 2-second polling; real time still passes for typing
    vi.useFakeTimers({ shouldAdvanceTime: true });
    useAuth.setState({ status: "authenticated", officer: { id: "o", name: "N", badge_id: "B" } });
  });

  afterEach(() => {
    vi.useRealTimers();
    useAuth.getState().reset();
  });

  it("follows each stage, then reloads the case when it is ready", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(caseAt("transcribing")))
      .mockResolvedValue(detail(caseAt("ready"), { transcript: versioned(1), entities: currentEntities }));
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(status("extracting"))
      .mockResolvedValueOnce(status("ready"));
    openReview();

    expect(await screen.findByText(/Processing the recording: Transcribing the recording/)).toBeTruthy();
    expect(screen.getByText(/Its transcript appears here when transcription has finished/)).toBeTruthy();
    expect(screen.queryByLabelText("Complaint recording")).toBeNull();

    await advance(2000);
    expect(screen.getByText(/Processing the recording: Extracting the information/)).toBeTruthy();
    expect(getCaseDetail).toHaveBeenCalledTimes(1);

    await advance(2000);
    // Ready: the case, transcript and information are loaded again
    expect(await screen.findByText("Recorded statement v1")).toBeTruthy();
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("processing-status")).toBeNull();
    expect(useStore.getState().successMessage).toMatch(/Processing finished/);

    // Polling has stopped
    await advance(20000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(2);
  });

  it("offers no step the server would refuse while processing runs", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("extracting"), { transcript: versioned(1) }),
    );
    vi.mocked(getProcessingStatus).mockResolvedValue(status("extracting"));
    openReview();

    expect(await screen.findByText(/Processing the recording: Extracting the information/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Extract information" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Generate FIR draft" })).toBeNull();
  });

  it("offers the step again once processing has ended", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("failed", { processing_error_code: "extraction_failed" }), { transcript: versioned(1) }),
    );
    vi.mocked(getProcessingStatus).mockResolvedValue(status("failed", {
      processing_error_code: "extraction_failed", processing_error_message: "Not extracted. Retry.",
    }));
    openReview();

    expect(await screen.findByRole("button", { name: "Extract information" })).toBeTruthy();
  });

  it("keeps FIR text being typed when processing finishes", async () => {
    // A retried extraction of a case that already has a draft
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("extracting"), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
    );
    vi.mocked(getProcessingStatus).mockResolvedValue(status("ready"));
    const { user } = openReview();

    await user.click(await screen.findByRole("button", { name: "Edit FIR" }));
    await user.type(screen.getByDisplayValue("FIR text"), " typed meanwhile");
    await user.type(screen.getByPlaceholderText("Add any notes..."), "My note.");
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("ready"), { transcript: versioned(1), entities: currentEntities, fir_draft: currentDraft }),
    );

    await advance(2000);
    await waitFor(() => expect(getCaseDetail).toHaveBeenCalledTimes(2));

    expect(screen.getByDisplayValue("FIR text typed meanwhile")).toBeTruthy();
    expect(screen.getByDisplayValue("My note.")).toBeTruthy();
  });

  it("shows the fixed message of a failure, and retries", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("failed", { processing_error_code: "asr_timeout" })),
    );
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(status("failed", { processing_error_code: "asr_timeout", processing_error_message: MESSAGE }))
      .mockResolvedValueOnce(status("transcribing"));
    vi.mocked(retryProcessing).mockResolvedValue({
      success: true, message: "", case_id: CASE_ID, processing_status: "queued",
    });
    const { user } = openReview();

    const alert = await screen.findByText(MESSAGE);
    expect(alert.closest("[role=alert]")).toBeTruthy();
    // A failed case with its recording stored: no new upload is offered
    expect(screen.queryByLabelText("Complaint recording")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Retry processing" }));

    expect(retryProcessing).toHaveBeenCalledWith(CASE_ID);
    // The stored recording is processed again: nothing is uploaded
    expect(uploadAudioToCase).not.toHaveBeenCalled();
    expect(await screen.findByText(/Processing the recording: Waiting to start/)).toBeTruthy();
    await advance(2000);
    expect(screen.getByText(/Processing the recording: Transcribing the recording/)).toBeTruthy();
  });

  it("offers to attach the recording again when it was lost", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(caseAt("failed", { processing_error_code: "audio_missing" })),
    );
    vi.mocked(getProcessingStatus).mockResolvedValue(status("failed", {
      processing_error_code: "audio_missing",
      processing_error_message: "The stored recording of this case could not be found.",
    }));
    openReview();

    expect(await screen.findByText("The stored recording of this case could not be found.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry processing" })).toBeNull();
    expect(screen.getByLabelText("Complaint recording")).toBeTruthy();
  });

  it("stops polling when the page is left", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(caseAt("queued")));
    vi.mocked(getProcessingStatus).mockResolvedValue(status("transcribing"));
    const { router } = openReview();
    await screen.findByText(/Processing the recording/);
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);

    await act(async () => router.navigate("/elsewhere"));
    await advance(20000);

    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });

  it("does nothing for a case that was never processed", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: versioned(1) }),
    );
    openReview();
    await screen.findByText("Recorded statement v1");
    await advance(20000);
    expect(getProcessingStatus).not.toHaveBeenCalled();
    expect(screen.queryByTestId("processing-status")).toBeNull();
  });
});

// ============== Field approval on the case page (M5) ==============

describe("field review on the case page", () => {
  it("shows the field review panel for a case with a transcript", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: { ...transcript, version_number: 1 }, entities }),
    );
    openReview();
    expect(await screen.findByRole("heading", { name: "Field review and approval" })).toBeTruthy();
    expect(getFieldReview).toHaveBeenCalledWith(CASE_ID);
  });

  it("shows a field-approved case as approved and offers the approved PDF, even with a draft in DRAFT", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), {
        transcript: { ...transcript, version_number: 1 }, entities, fir_draft: draft("DRAFT"),
      }),
    );
    openReview();
    expect(await screen.findByRole("button", { name: "Download approved FIR (PDF)" })).toBeTruthy();
    expect(screen.getAllByText(/Approved/).length).toBeGreaterThan(0);
    // The draft cannot be edited or reviewed once the case is approved
    expect(screen.queryByRole("button", { name: "Edit FIR" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark as Reviewed" })).toBeNull();
  });

  it("offers the approved PDF of a field-approved case that has no draft", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase({ status: "APPROVED" }), { transcript: { ...transcript, version_number: 1 }, entities }),
    );
    openReview();
    expect(await screen.findByRole("button", { name: "Download approved FIR (PDF)" })).toBeTruthy();
  });

  it("labels the PDF of a case that is not approved as a draft", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(
      detail(registeredCase(), { transcript: { ...transcript, version_number: 1 }, entities, fir_draft: draft() }),
    );
    openReview();
    expect(await screen.findByRole("button", { name: "Download draft PDF" })).toBeTruthy();
  });
});
