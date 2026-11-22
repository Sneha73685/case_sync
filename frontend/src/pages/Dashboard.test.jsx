import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Dashboard from "./Dashboard";
import { getCases, getDashboardStats } from "../api/api";
import { renderRoute } from "../test/renderRoute";
import { localDisplay } from "../test/timezone";

vi.mock("../api/api", () => ({
  getCases: vi.fn(),
  getDashboardStats: vi.fn(),
  getCaseDetail: vi.fn(),
  deleteCase: vi.fn(),
}));

const STATS = {
  total_cases: 3, draft_cases: 3, reviewed_cases: 0, approved_cases: 0,
  rejected_cases: 0, hindi_cases: 1, english_cases: 2,
};

const baseCase = {
  language: "en",
  status: "DRAFT",
  created_at: "2026-11-17T10:00:00Z", // API contract: ISO 8601 UTC with "Z"
  updated_at: "2026-11-17T18:45:00Z", // after midnight in India
  official_fir_number: null,
  police_station: null,
  complainant_name: null,
  registered_at: null,
  has_transcript: false,
  has_fir_draft: false,
};

const registeredNoAudio = {
  ...baseCase,
  id: "aaaaaaaa-0000-0000-0000-000000000001",
  complainant_name: "Asha Verma",
  police_station: "Civil Lines",
  official_fir_number: "0123/2026",
  registered_at: "2026-11-17T10:00:00Z",
};
const registeredTranscribed = {
  ...registeredNoAudio,
  id: "bbbbbbbb-0000-0000-0000-000000000002",
  official_fir_number: null,
  has_transcript: true,
};
const legacyWithDraft = {
  ...baseCase,
  id: "cccccccc-0000-0000-0000-000000000003",
  language: "hi",
  has_transcript: true,
  has_fir_draft: true,
  // legacy values without an offset: UTC as well
  created_at: "2026-11-16T22:00:00",
  updated_at: "2026-11-16T22:00:00",
};

const rowFor = (id) => screen.getByText(id.substring(0, 8).toUpperCase()).closest("tr");

beforeEach(() => {
  vi.mocked(getDashboardStats).mockResolvedValue(STATS);
  vi.mocked(getCases).mockResolvedValue({
    cases: [registeredNoAudio, registeredTranscribed, legacyWithDraft],
    total: 3,
  });
});

describe("dashboard case list", () => {
  it("distinguishes registered cases from audio-first cases by registered_at", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");

    expect(within(rowFor(registeredNoAudio.id)).getByText("Registered")).toBeTruthy();
    expect(within(rowFor(registeredTranscribed.id)).getByText("Registered")).toBeTruthy();
    expect(within(rowFor(legacyWithDraft.id)).getByText("Audio upload")).toBeTruthy();
  });

  it("shows stored registration values and nothing inferred for legacy cases", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");

    const registered = within(rowFor(registeredNoAudio.id));
    expect(registered.getByText("Asha Verma")).toBeTruthy();
    expect(registered.getByText("Civil Lines")).toBeTruthy();
    // The official FIR number is separate from the Case ID
    expect(registered.getByText("FIR No. 0123/2026")).toBeTruthy();
    expect(registered.getByText("AAAAAAAA")).toBeTruthy();

    const legacy = within(rowFor(legacyWithDraft.id));
    expect(legacy.getAllByText("—")).toHaveLength(2);
    expect(legacy.queryByText(/FIR No\./)).toBeNull();
  });

  it("shows created and updated times in the viewer's timezone, reading them as UTC", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");
    const row = rowFor(registeredNoAudio.id).textContent;
    expect(row).toContain(localDisplay(2026, 11, 17, 10, 0));
    expect(row).toContain(localDisplay(2026, 11, 17, 18, 45));
    expect(rowFor(legacyWithDraft.id).textContent).toContain(localDisplay(2026, 11, 16, 22, 0));
    expect(document.body.textContent).not.toMatch(/Invalid date|2026-11-1\dT/);
  });

  it("shows progress from has_transcript and has_fir_draft", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");

    expect(within(rowFor(registeredNoAudio.id)).getByText("Awaiting recording")).toBeTruthy();
    expect(within(rowFor(registeredTranscribed.id)).getByText("Transcribed")).toBeTruthy();
    expect(within(rowFor(legacyWithDraft.id)).getByText("FIR draft ready")).toBeTruthy();
  });

  it("links New Case to registration and keeps the audio-first upload", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");
    expect(screen.getByRole("link", { name: "+ New Case" }).getAttribute("href")).toBe("/cases/new");
    expect(screen.getByRole("link", { name: "Audio-first upload" }).getAttribute("href")).toBe("/upload");
  });

  it("offers both ways to start when there are no cases", async () => {
    vi.mocked(getCases).mockResolvedValue({ cases: [], total: 0 });
    renderRoute("/dashboard", <Dashboard />);
    expect(await screen.findByText("No cases found")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Register a Case" }).getAttribute("href")).toBe("/cases/new");
    expect(screen.getByRole("link", { name: "Upload Audio" }).getAttribute("href")).toBe("/upload");
  });

  it("keeps pagination and filters", async () => {
    vi.mocked(getCases).mockResolvedValue({
      cases: [registeredNoAudio],
      total: 25,
    });
    const user = userEvent.setup();
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("Page 1 of 3");
    expect(getCases).toHaveBeenLastCalledWith({ skip: 0, limit: 10 });

    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Page 2 of 3");
    expect(getCases).toHaveBeenLastCalledWith({ skip: 10, limit: 10 });

    await user.selectOptions(screen.getAllByRole("combobox")[0], "DRAFT");
    await screen.findByText("Page 1 of 3");
    expect(getCases).toHaveBeenLastCalledWith({ skip: 0, limit: 10, status: "DRAFT" });
  });
});

describe("processing badges", () => {
  const STATUSES = [
    ["queued", "Queued"],
    ["transcribing", "Transcribing"],
    ["extracting", "Extracting"],
    ["ready", "Processed"],
    ["failed", "Processing failed"],
  ];
  const caseAt = (index, processing_status, extra = {}) => ({
    ...baseCase,
    id: `${String(index + 1).repeat(8)}-1000-0000-0000-00000000000${index}`,
    processing_status,
    ...extra,
  });

  it("labels each processing stage, beside and apart from the review status", async () => {
    const cases = STATUSES.map(([status], index) => caseAt(index, status));
    vi.mocked(getCases).mockResolvedValue({ cases, total: cases.length });
    renderRoute("/dashboard", <Dashboard />);

    for (const [index, [, label]] of STATUSES.entries()) {
      const row = await screen.findByText(cases[index].id.substring(0, 8).toUpperCase());
      const cells = within(row.closest("tr"));
      // The review status is unchanged; the processing badge is its own element
      expect(cells.getByText("DRAFT")).toBeTruthy();
      const badge = cells.getByTestId("processing-badge");
      expect(badge.textContent).toBe(`Processing: ${label}`);
      expect(badge.textContent).not.toContain("DRAFT");
    }
  });

  it("shows no processing badge for a case that was never processed", async () => {
    renderRoute("/dashboard", <Dashboard />);
    await screen.findByText("AAAAAAAA");
    expect(screen.queryAllByTestId("processing-badge")).toHaveLength(0);
  });

  it("says a queued case's recording is stored rather than awaited", async () => {
    vi.mocked(getCases).mockResolvedValue({ cases: [caseAt(0, "queued")], total: 1 });
    renderRoute("/dashboard", <Dashboard />);
    const row = (await screen.findByText("11111111")).closest("tr");
    expect(within(row).getByText("Recording stored")).toBeTruthy();
    expect(within(row).queryByText("Awaiting recording")).toBeNull();
  });

  it("opens a failed case, where it can be retried", async () => {
    const { getCaseDetail } = await import("../api/api");
    const failed = caseAt(4, "failed");
    vi.mocked(getCases).mockResolvedValue({ cases: [failed], total: 1 });
    vi.mocked(getCaseDetail).mockResolvedValue({ case: failed, transcript: null, entities: null, fir_draft: null });
    const { router } = renderRoute("/dashboard", <Dashboard />);

    await userEvent.click(await screen.findByRole("button", {
      name: `Open case ${failed.id.substring(0, 8).toUpperCase()} to retry its processing`,
    }));

    expect(router.state.location.pathname).toBe(`/review/${failed.id}`);
  });

  it.each(["queued", "transcribing", "extracting"])(
    "offers no deletion while a case is %s", async (status) => {
      vi.mocked(getCases).mockResolvedValue({ cases: [caseAt(0, status)], total: 1 });
      renderRoute("/dashboard", <Dashboard />);
      const row = (await screen.findByText("11111111")).closest("tr");
      expect(within(row).queryByTitle("Delete draft case")).toBeNull();
    },
  );

  it.each(["ready", "failed", null])("still offers deletion of a DRAFT case that is %s", async (status) => {
    vi.mocked(getCases).mockResolvedValue({ cases: [caseAt(0, status)], total: 1 });
    renderRoute("/dashboard", <Dashboard />);
    const row = (await screen.findByText("11111111")).closest("tr");
    expect(within(row).getByTitle("Delete draft case")).toBeTruthy();
  });
});
