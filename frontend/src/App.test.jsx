import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import App, { routes } from "./App";
import useStore from "./store/useStore";
import { getCaseDetail, getCases, getDashboardStats, getPeople } from "./api/api";

vi.mock("./api/api", () => ({
  getCases: vi.fn(),
  getDashboardStats: vi.fn(),
  getCaseDetail: vi.fn(),
  getPeople: vi.fn(),
  registerCase: vi.fn(),
  uploadAudio: vi.fn(),
  uploadAudioToCase: vi.fn(),
  extractEntities: vi.fn(),
  generateFIR: vi.fn(),
}));

const LEGACY_ID = "cccccccc-0000-0000-0000-000000000003";
const STAMP = "2026-11-17T10:00:00Z"; // API contract: ISO 8601 UTC with "Z"
// An audio-first case: no registration, a transcript, nothing extracted yet
const legacyCase = {
  id: LEGACY_ID, language: "en", status: "DRAFT", created_at: STAMP, updated_at: STAMP,
  official_fir_number: null, police_station: null, district: null, complainant_name: null,
  complainant_address: null, complainant_phone: null, incident_date: null, incident_time: null,
  incident_location: null, incident_description: null, registering_officer_label: null,
  registered_at: null, has_transcript: true, has_fir_draft: false,
};
const legacyDetail = {
  case: legacyCase,
  transcript: { id: "t1", case_id: LEGACY_ID, text: "Recorded statement", created_at: STAMP, version_number: 1, origin: "ASR_ORIGINAL", is_current: true },
  entities: null,
  fir_draft: null,
};

const openAt = (path) => {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const user = userEvent.setup();
  render(<RouterProvider router={router} />);
  return { router, user };
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getDashboardStats).mockResolvedValue({
    total_cases: 1, draft_cases: 1, reviewed_cases: 0, approved_cases: 0, rejected_cases: 0,
    hindi_cases: 0, english_cases: 1,
  });
  vi.mocked(getCases).mockResolvedValue({ cases: [legacyCase], total: 1 });
  vi.mocked(getCaseDetail).mockResolvedValue(legacyDetail);
  vi.mocked(getPeople).mockResolvedValue({ case_id: LEGACY_ID, current_transcript_id: "t1", people: [] });
});

describe("routes", () => {
  it("sends / to registration", async () => {
    const { router } = openAt("/");
    expect(await screen.findByRole("heading", { name: "Register a New Case" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/cases/new");
    // Replaced, not added: going back does not return to "/"
    expect(router.state.historyAction).toBe("REPLACE");
  });

  it("keeps registration at /cases/new", () => {
    openAt("/cases/new");
    expect(screen.getByRole("heading", { name: "Register a New Case" })).toBeTruthy();
  });

  it("shows the audio-first upload at /upload", () => {
    openAt("/upload");
    expect(screen.getByRole("heading", { name: "Upload Audio Recording" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Register a New Case" })).toBeNull();
  });

  it("keeps the dashboard and case routes", async () => {
    openAt("/dashboard");
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
  });

  it("does not send an unknown address to registration", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const warnings = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const { router } = openAt("/no-such-page");
      expect(router.state.location.pathname).toBe("/no-such-page");
      expect(screen.queryByRole("heading", { name: "Register a New Case" })).toBeNull();
      expect(screen.getByText(/404/)).toBeTruthy();
    } finally {
      errors.mockRestore();
      warnings.mockRestore();
    }
  });
});

describe("header navigation", () => {
  it("offers Dashboard, New Case (registration) and Upload Audio (audio-first)", () => {
    render(<App />);
    const nav = within(screen.getByRole("navigation"));

    expect(nav.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Dashboard",
      "New Case",
      "Upload Audio",
    ]);
    expect(nav.getByRole("link", { name: "Dashboard" }).getAttribute("href")).toBe("/dashboard");
    expect(nav.getByRole("link", { name: "New Case" }).getAttribute("href")).toBe("/cases/new");
    expect(nav.getByRole("link", { name: "Upload Audio" }).getAttribute("href")).toBe("/upload");
    // The application opens on registration
    expect(screen.getByRole("heading", { name: "Register a New Case" })).toBeTruthy();
  });

  it("opens the upload page from Upload Audio", async () => {
    const { user, router } = openAt("/dashboard");
    await user.click(within(screen.getByRole("navigation")).getByRole("link", { name: "Upload Audio" }));
    expect(router.state.location.pathname).toBe("/upload");
    expect(screen.getByRole("heading", { name: "Upload Audio Recording" })).toBeTruthy();
  });
});

describe("the logo", () => {
  const logo = () => screen.getByRole("link", { name: /CaseSync/ });

  it("opens a fresh registration and clears the current case on arrival", async () => {
    act(() => useStore.getState().setCurrentCase({ id: LEGACY_ID, language: "en", status: "DRAFT" }));
    const { user, router } = openAt("/upload");
    expect(logo().getAttribute("href")).toBe("/cases/new");
    expect(screen.getByRole("link", { name: "Current Case" })).toBeTruthy();

    await user.click(logo());

    expect(router.state.location.pathname).toBe("/cases/new");
    expect(router.state.location.state).toEqual({ newCase: true });
    expect(screen.getByRole("heading", { name: "Register a New Case" })).toBeTruthy();
    expect(useStore.getState().currentCase).toBeNull();
    expect(screen.queryByRole("link", { name: "Current Case" })).toBeNull();
  });

  it("clears nothing when leaving is cancelled on a case page with unsaved changes", async () => {
    const { user, router } = openAt(`/review/${LEGACY_ID}`);
    await user.type(await screen.findByLabelText("Name of the person"), "Meera Iyer");

    await user.click(logo());
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Stay and keep editing" }));

    expect(router.state.location.pathname).toBe(`/review/${LEGACY_ID}`);
    expect(useStore.getState().currentCase?.id).toBe(LEGACY_ID);
    expect(screen.getByLabelText("Name of the person").value).toBe("Meera Iyer");
  });

  it("still clears the case when / is reached with the newCase state", async () => {
    act(() => useStore.getState().setCurrentCase({ id: LEGACY_ID, language: "en", status: "DRAFT" }));
    const router = createMemoryRouter(routes, {
      initialEntries: [{ pathname: "/", state: { newCase: true } }],
    });
    render(<RouterProvider router={router} />);
    await screen.findByRole("heading", { name: "Register a New Case" });
    expect(router.state.location.state).toEqual({ newCase: true });
    expect(useStore.getState().currentCase).toBeNull();
  });
});

describe("existing audio-first cases", () => {
  it("still open from the dashboard, unregistered, with extraction left to the officer", async () => {
    const { user, router } = openAt("/dashboard");
    await user.click(await screen.findByText(LEGACY_ID.substring(0, 8).toUpperCase()));

    await waitFor(() => expect(router.state.location.pathname).toBe(`/review/${LEGACY_ID}`));
    expect(await screen.findByRole("button", { name: "Extract information" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit registration" })).toBeNull();
    expect(screen.getByText("Version 1 (current)")).toBeTruthy();
  });
});
