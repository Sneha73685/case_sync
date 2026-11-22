/**
 * Officer authentication state.
 *
 * The session itself is an HttpOnly cookie that only the server can read;
 * this store keeps what the interface needs: whether an officer is signed
 * in and who they are (from GET /api/auth/me or the sign-in response).
 *
 * status:
 *   "unknown"       not checked yet
 *   "checking"      GET /auth/me in progress
 *   "authenticated" an officer is signed in (officer is set)
 *   "anonymous"     nobody is signed in
 *   "unavailable"   the server could not be asked (network or server error)
 *
 * notice: why the officer is on the sign-in page: "expired" (the session
 * ended: idle or absolute limit, logout elsewhere, deactivation) or
 * "signedOut". Shown once, cleared by the next sign-in.
 */

import { create } from "zustand";
import {
  getCurrentOfficer,
  login as apiLogin,
  logout as apiLogout,
  setUnauthorizedHandler,
} from "../api/api";
import useStore from "./useStore";

// Case data held in memory belongs to the officer who loaded it: it is
// dropped when the session ends or the officer signs out.
function clearCaseData() {
  useStore.getState().reset();
  useStore.setState({ cases: [], totalCases: 0, stats: null });
}

const INITIAL = { status: "unknown", officer: null, notice: null };

const useAuth = create((set, get) => ({
  ...INITIAL,

  /** Ask the server who is signed in (once at start-up, or to retry). */
  checkSession: async () => {
    if (get().status === "checking") return;
    set({ status: "checking" });
    try {
      const officer = await getCurrentOfficer();
      set({ status: "authenticated", officer });
    } catch (error) {
      set({
        status: error?.status === 401 ? "anonymous" : "unavailable",
        officer: null,
      });
    }
  },

  /**
   * Sign in. Resolves with the officer; rejects with the server's (generic)
   * message on failure, leaving the state unchanged.
   */
  signIn: async (badgeId, password) => {
    const officer = await apiLogin(badgeId, password);
    set({ status: "authenticated", officer, notice: null });
    return officer;
  },

  /** End the session on the server (if it still exists) and forget it here. */
  signOut: async () => {
    try {
      await apiLogout();
    } catch {
      // The session may already have ended; it is forgotten here either way
    }
    clearCaseData();
    set({ status: "anonymous", officer: null, notice: "signedOut" });
  },

  /** The server refused a request with 401: the signed-in session has ended. */
  sessionEnded: () => {
    if (get().status !== "authenticated") return;
    clearCaseData();
    set({ status: "anonymous", officer: null, notice: "expired" });
  },

  clearNotice: () => set({ notice: null }),

  /** Back to the initial state (tests). */
  reset: () => set({ ...INITIAL }),
}));

/**
 * Make every 401 from the API (except a failed sign-in) end the session
 * here. Called once by the application (App.jsx).
 */
export function connectAuthToApi() {
  setUnauthorizedHandler(() => useAuth.getState().sessionEnded());
}

export default useAuth;
