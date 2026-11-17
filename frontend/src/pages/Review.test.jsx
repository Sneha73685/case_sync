import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Review from "./Review";
import useStore from "../store/useStore";
import {
  extractEntities,
  generateFIR,
  getCaseDetail,
  updateRegistration,
  uploadAudioToCase,
} from "../api/api";
import { renderRoute } from "../test/renderRoute";

vi.mock("../api/api", () => ({
  getCaseDetail: vi.fn(),
  updateFIRDraft: vi.fn(),
  updateCaseStatus: vi.fn(),
  updateEntities: vi.fn(),
  extractEntities: vi.fn(),
  generateFIR: vi.fn(),
  downloadPDF: vi.fn(),
  uploadAudioToCase: vi.fn(),
  updateRegistration: vi.fn(),
}));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const STAMP = "2026-11-17T10:00:00";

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

beforeEach(() => {
  vi.clearAllMocks();
});

describe("Attach Recording panel", () => {
  it("is shown for a registered case without a transcript", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    openReview();
    expect(await screen.findByLabelText("Complaint recording")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Attach and transcribe" }).disabled).toBe(true);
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
    expect(screen.getByRole("button", { name: "Attach and transcribe" }).disabled).toBe(true);

    await user.upload(input, audio("Statement.FLAC"));
    expect(screen.queryByText(/Unsupported file format/)).toBeNull();
    expect(screen.getByRole("button", { name: "Attach and transcribe" }).disabled).toBe(false);
  });

  it("uploads to the case, reloads it and stops at transcription", async () => {
    vi.mocked(getCaseDetail)
      .mockResolvedValueOnce(detail(registeredCase()))
      .mockResolvedValue(detail(registeredCase(), { transcript }));
    vi.mocked(uploadAudioToCase).mockResolvedValue({ case_id: CASE_ID });
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.click(screen.getByRole("button", { name: "Attach and transcribe" }));

    expect(await screen.findByText("Recorded statement")).toBeTruthy();
    expect(uploadAudioToCase).toHaveBeenCalledWith(CASE_ID, expect.any(File));
    expect(getCaseDetail).toHaveBeenCalledTimes(2);
    expect(useStore.getState().successMessage).toMatch(/Recording attached and transcribed/);
    // Nothing further runs on its own; the explicit action is offered
    expect(extractEntities).not.toHaveBeenCalled();
    expect(generateFIR).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Extract information" })).toBeTruthy();
  });

  it("reloads the case before reporting a failed upload", async () => {
    vi.mocked(getCaseDetail).mockResolvedValue(detail(registeredCase()));
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("Speech-to-text is not configured on the server."), { status: 503 }),
    );
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.click(screen.getByRole("button", { name: "Attach and transcribe" }));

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
      .mockResolvedValue(detail(registeredCase(), { transcript }));
    vi.mocked(uploadAudioToCase).mockRejectedValue(
      Object.assign(new Error("timeout of 300000ms exceeded"), { status: null }),
    );
    const { user } = openReview();

    await user.upload(await screen.findByLabelText("Complaint recording"), audio());
    await user.click(screen.getByRole("button", { name: "Attach and transcribe" }));

    expect(await screen.findByText("Recorded statement")).toBeTruthy();
    expect(useStore.getState().error).toBeNull();
    expect(useStore.getState().successMessage).toMatch(/was stored and transcribed/);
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
