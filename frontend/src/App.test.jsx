import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import App, { routes } from "./App";
import useStore from "./store/useStore";
import useAuth from "./store/useAuth";
import {
  getCaseDetail, getCases, getCurrentOfficer, getDashboardStats, getPeople, getProcessingStatus,
  login, logout, setUnauthorizedHandler,
} from "./api/api";

vi.mock("./api/api", () => ({
  getProcessingStatus: vi.fn(),
  retryProcessing: vi.fn(),
  getCurrentOfficer: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  setUnauthorizedHandler: vi.fn(),
  getCases: vi.fn(),
  getDashboardStats: vi.fn(),
  getCaseDetail: vi.fn(),
  getPeople: vi.fn(),
  registerCase: vi.fn(),
  uploadAudio: vi.fn(),
  uploadAudioToCase: vi.fn(),
  extractEntities: vi.fn(),
  generateFIR: vi.fn(),
  getTranscriptVersions: vi.fn(async () => ({ current_version: 1, total: 1, versions: [] })),
  getTranscriptSegments: vi.fn(async () => ({ derived: false, segments: [] })),
  getExtractionStaleness: vi.fn(async () => ({ stale: false })),
  caseAudioUrl: (caseId) => `/api/cases/${caseId}/audio`,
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

// The handler App.jsx registered for 401 responses (captured before any
// beforeEach clears the mocks)
const onUnauthorized = vi.mocked(setUnauthorizedHandler).mock.calls[0]?.[0];

const OFFICER = {
  id: "0f000000-0000-0000-0000-000000000001",
  badge_id: "MH-1234",
  name: "Asha Inspector",
  police_station: "Lakeview P.S.",
};

beforeEach(() => {
  vi.clearAllMocks();
  // Signed in, unless a test says otherwise (see "authentication" below)
  useAuth.setState({ status: "authenticated", officer: OFFICER, notice: null });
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
    expect(screen.getByText("Viewing Version 1 — Original (current version)")).toBeTruthy();
  });
});

// ============== Authentication ==============

describe("authentication", () => {
  const notSignedIn = () => {
    useAuth.getState().reset();
    vi.mocked(getCurrentOfficer).mockRejectedValue(Object.assign(new Error("Authentication required."), { status: 401 }));
  };

  it("registers a handler for 401 responses", () => {
    expect(typeof onUnauthorized).toBe("function");
  });

  it("checks the session once and sends an officer who is not signed in to sign-in", async () => {
    notSignedIn();
    const { router } = openAt("/dashboard?status=DRAFT");

    expect(await screen.findByRole("heading", { name: "Officer Sign-in" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent("/dashboard?status=DRAFT")}`);
    expect(getCurrentOfficer).toHaveBeenCalledTimes(1);
    expect(getCases).not.toHaveBeenCalled();
    // No application navigation is offered before signing in
    expect(screen.queryByRole("link", { name: "Dashboard" })).toBeNull();
    expect(screen.queryByText("Sign out")).toBeNull();
  });

  it("opens the page directly when the session is valid", async () => {
    useAuth.getState().reset();
    vi.mocked(getCurrentOfficer).mockResolvedValue(OFFICER);
    openAt("/dashboard");

    expect(screen.getByText("Checking your session…")).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(within(screen.getByTestId("signed-in-officer")).getByText("Asha Inspector")).toBeTruthy();
    expect(within(screen.getByTestId("signed-in-officer")).getByText("Badge MH-1234")).toBeTruthy();
  });

  it("offers a retry when the server cannot be reached", async () => {
    useAuth.getState().reset();
    vi.mocked(getCurrentOfficer).mockRejectedValueOnce(Object.assign(new Error("Network Error"), { status: null }));
    vi.mocked(getCurrentOfficer).mockResolvedValueOnce(OFFICER);
    const { user } = openAt("/dashboard");

    await user.click(await screen.findByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(getCurrentOfficer).toHaveBeenCalledTimes(2);
  });

  it("signs in and returns to the page the officer was sent away from", async () => {
    notSignedIn();
    vi.mocked(login).mockResolvedValue(OFFICER);
    const { user, router } = openAt("/dashboard");

    await user.type(await screen.findByLabelText("Badge ID"), " mh-1234 ");
    await user.type(screen.getByLabelText("Password"), "synthetic-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(login).toHaveBeenCalledWith("mh-1234", "synthetic-password");
    expect(router.state.location.pathname).toBe("/dashboard");
    expect(useAuth.getState().officer).toEqual(OFFICER);
  });

  it("shows the server's message after a failed sign-in and clears the password", async () => {
    notSignedIn();
    vi.mocked(login).mockRejectedValue(
      Object.assign(new Error("Sign-in failed. Check the badge ID and password."), { status: 401 }),
    );
    const { user, router } = openAt("/login");

    await user.type(await screen.findByLabelText("Badge ID"), "MH-1234");
    await user.type(screen.getByLabelText("Password"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Sign-in failed. Check the badge ID and password.")).toBeTruthy();
    expect(screen.getByLabelText("Password").value).toBe("");
    expect(router.state.location.pathname).toBe("/login");
    expect(useAuth.getState().status).toBe("anonymous");
  });

  it("does not send an empty form", async () => {
    notSignedIn();
    const { user } = openAt("/login");

    await user.click(await screen.findByRole("button", { name: "Sign in" }));

    expect(screen.getByText("Enter your badge ID and password.")).toBeTruthy();
    expect(login).not.toHaveBeenCalled();
  });

  it.each([
    "//evil.example/x", "https://evil.example/", "/\\evil.example", "javascript:alert(1)", "/login",
  ])("never follows an unsafe next path (%s) after signing in", async (next) => {
    notSignedIn();
    vi.mocked(login).mockResolvedValue(OFFICER);
    const { user, router } = openAt(`/login?next=${encodeURIComponent(next)}`);

    await user.type(await screen.findByLabelText("Badge ID"), "MH-1234");
    await user.type(screen.getByLabelText("Password"), "synthetic-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Register a New Case" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/cases/new");
  });

  it("sends a signed-in officer who opens the sign-in page on to the application", async () => {
    const { router } = openAt("/login?next=%2Fdashboard");
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/dashboard");
  });

  it("ends the session when the server refuses a request with 401, and drops case data", async () => {
    act(() => useStore.getState().setCurrentCase({ id: LEGACY_ID, language: "en", status: "DRAFT" }));
    const { router } = openAt("/dashboard");
    await screen.findByRole("heading", { name: "Dashboard" });

    act(() => onUnauthorized());

    expect(await screen.findByText("Your session has ended. Please sign in again.")).toBeTruthy();
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent("/dashboard")}`);
    expect(useStore.getState().currentCase).toBeNull();
    expect(useAuth.getState()).toMatchObject({ status: "anonymous", officer: null });
  });

  it("ignores a 401 while nobody is signed in (a failed session check)", () => {
    notSignedIn();
    act(() => onUnauthorized());
    expect(useAuth.getState().notice).toBeNull();
  });

  it("signs out from the header", async () => {
    vi.mocked(logout).mockResolvedValue({ success: true });
    const { user, router } = openAt("/dashboard");
    await screen.findByRole("heading", { name: "Dashboard" });

    await user.click(screen.getByRole("link", { name: "Sign out" }));

    expect(await screen.findByText("You have signed out.")).toBeTruthy();
    expect(logout).toHaveBeenCalledTimes(1);
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.state).toBeNull(); // reloading signs nobody out again
    expect(useAuth.getState().status).toBe("anonymous");

    // The application is closed again
    act(() => { router.navigate("/dashboard"); });
    expect(await screen.findByRole("heading", { name: "Officer Sign-in" })).toBeTruthy();
  });

  it("still signs out here when the server session had already ended", async () => {
    vi.mocked(logout).mockRejectedValue(Object.assign(new Error("Authentication required."), { status: 401 }));
    const { user } = openAt("/dashboard");
    await screen.findByRole("heading", { name: "Dashboard" });

    await user.click(screen.getByRole("link", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { name: "Officer Sign-in" })).toBeTruthy();
    expect(useAuth.getState().status).toBe("anonymous");
  });

  it("signs nobody out when leaving is cancelled on a case page with unsaved changes", async () => {
    const { user, router } = openAt(`/review/${LEGACY_ID}`);
    await user.type(await screen.findByLabelText("Name of the person"), "Meera Iyer");

    await user.click(screen.getByRole("link", { name: "Sign out" }));
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Stay and keep editing" }));

    expect(router.state.location.pathname).toBe(`/review/${LEGACY_ID}`);
    expect(logout).not.toHaveBeenCalled();
    expect(useAuth.getState().status).toBe("authenticated");
    expect(screen.getByLabelText("Name of the person").value).toBe("Meera Iyer");
  });
});

describe("processing and the session", () => {
  it("stops polling a case being processed when the officer signs out", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(getCaseDetail).mockResolvedValue({
        ...legacyDetail,
        case: { ...legacyCase, has_transcript: false, processing_status: "transcribing",
                processing_updated_at: STAMP, processing_attempts: 1 },
        transcript: null,
      });
      vi.mocked(getProcessingStatus).mockResolvedValue({
        case_id: LEGACY_ID, processing_status: "transcribing", processing_error_code: null,
        processing_error_message: null, processing_attempts: 1, processing_updated_at: STAMP,
      });
      vi.mocked(logout).mockResolvedValue({ success: true });
      const { user, router } = openAt(`/review/${LEGACY_ID}`);

      expect(await screen.findByText(/Processing the recording: Transcribing the recording/)).toBeTruthy();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(getProcessingStatus).toHaveBeenCalledTimes(1);

      await user.click(screen.getByRole("link", { name: "Sign out" }));
      expect(await screen.findByText("You have signed out.")).toBeTruthy();
      expect(router.state.location.pathname).toBe("/login");

      await act(async () => {
        await vi.advanceTimersByTimeAsync(20000);
      });
      expect(getProcessingStatus).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });
});
