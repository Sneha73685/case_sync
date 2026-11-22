import { beforeEach, describe, expect, it, vi } from "vitest";
import useAuth, { connectAuthToApi } from "./useAuth";
import useStore from "./useStore";
import { getCurrentOfficer, login, logout, setUnauthorizedHandler } from "../api/api";

vi.mock("../api/api", () => ({
  getCurrentOfficer: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  setUnauthorizedHandler: vi.fn(),
}));

const OFFICER = { id: "o-1", badge_id: "MH-1234", name: "Asha Inspector", police_station: "P.S." };
const failure = (status, message = "failed") => Object.assign(new Error(message), { status });

beforeEach(() => {
  vi.clearAllMocks();
  useAuth.getState().reset();
});

describe("checkSession", () => {
  it("records the signed-in officer", async () => {
    vi.mocked(getCurrentOfficer).mockResolvedValue(OFFICER);
    await useAuth.getState().checkSession();
    expect(useAuth.getState()).toMatchObject({ status: "authenticated", officer: OFFICER });
  });

  it("is anonymous on 401", async () => {
    vi.mocked(getCurrentOfficer).mockRejectedValue(failure(401));
    await useAuth.getState().checkSession();
    expect(useAuth.getState()).toMatchObject({ status: "anonymous", officer: null });
  });

  it("is unavailable when the server cannot be asked", async () => {
    vi.mocked(getCurrentOfficer).mockRejectedValue(failure(null, "Network Error"));
    await useAuth.getState().checkSession();
    expect(useAuth.getState().status).toBe("unavailable");
  });

  it("asks only once at a time", async () => {
    let answer;
    vi.mocked(getCurrentOfficer).mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const first = useAuth.getState().checkSession();
    const second = useAuth.getState().checkSession();
    answer(OFFICER);
    await Promise.all([first, second]);
    expect(getCurrentOfficer).toHaveBeenCalledTimes(1);
  });
});

describe("signIn", () => {
  it("records the officer and clears any notice", async () => {
    useAuth.setState({ status: "anonymous", notice: "expired" });
    vi.mocked(login).mockResolvedValue(OFFICER);

    await expect(useAuth.getState().signIn("MH-1234", "pw")).resolves.toEqual(OFFICER);

    expect(useAuth.getState()).toMatchObject({ status: "authenticated", officer: OFFICER, notice: null });
  });

  it("leaves the state unchanged on failure", async () => {
    useAuth.setState({ status: "anonymous" });
    vi.mocked(login).mockRejectedValue(failure(401, "Sign-in failed."));

    await expect(useAuth.getState().signIn("MH-1234", "pw")).rejects.toThrow("Sign-in failed.");

    expect(useAuth.getState()).toMatchObject({ status: "anonymous", officer: null });
  });
});

describe("ending a session", () => {
  const signedInWithCaseData = () => {
    useAuth.setState({ status: "authenticated", officer: OFFICER });
    useStore.getState().setCurrentCase({ id: "c-1", language: "en", status: "DRAFT" });
    useStore.setState({ cases: [{ id: "c-1" }], totalCases: 1 });
  };

  it("signs out on the server and drops the case data", async () => {
    signedInWithCaseData();
    vi.mocked(logout).mockResolvedValue({ success: true });

    await useAuth.getState().signOut();

    expect(logout).toHaveBeenCalledTimes(1);
    expect(useAuth.getState()).toMatchObject({ status: "anonymous", officer: null, notice: "signedOut" });
    expect(useStore.getState()).toMatchObject({ currentCase: null, cases: [], totalCases: 0 });
  });

  it("signs out here even when the server call fails", async () => {
    signedInWithCaseData();
    vi.mocked(logout).mockRejectedValue(failure(401));

    await useAuth.getState().signOut();

    expect(useAuth.getState().status).toBe("anonymous");
  });

  it("ends a signed-in session when the server answers 401", () => {
    signedInWithCaseData();

    useAuth.getState().sessionEnded();

    expect(useAuth.getState()).toMatchObject({ status: "anonymous", officer: null, notice: "expired" });
    expect(useStore.getState().currentCase).toBeNull();
  });

  it.each(["unknown", "checking", "anonymous"])("ignores a 401 while %s", (status) => {
    useAuth.setState({ status });
    useAuth.getState().sessionEnded();
    expect(useAuth.getState()).toMatchObject({ status, notice: null });
  });

  it("connects the API's 401 handler to sessionEnded", () => {
    connectAuthToApi();
    const handler = vi.mocked(setUnauthorizedHandler).mock.calls[0][0];
    useAuth.setState({ status: "authenticated", officer: OFFICER });

    handler();

    expect(useAuth.getState().notice).toBe("expired");
  });
});
