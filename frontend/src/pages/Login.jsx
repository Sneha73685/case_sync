/**
 * Officer sign-in.
 *
 * Officers are created by an administrator (backend/manage_officers.py);
 * there is no registration or password reset here. Every failed sign-in
 * shows the server's single generic message.
 *
 * Signing out also ends here: the header's "Sign out" navigates to this
 * page with state.signOut, and the session is ended once the page is
 * reached. A navigation held back by an unsaved-changes guard therefore
 * signs nobody out.
 */

import { useEffect, useRef, useState } from "react";
import { Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import useAuth from "../store/useAuth";
import { LOGIN_PATH, safeNextPath } from "../utils/authRedirect";

const NOTICES = {
  expired: "Your session has ended. Please sign in again.",
  signedOut: "You have signed out.",
};

function Login() {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = safeNextPath(searchParams.get("next"));

  const { status, notice, signIn, signOut } = useAuth();

  const [badgeId, setBadgeId] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState(null);

  // Sign out requested by the header: once, when this page is reached
  const signOutRequested = location.state?.signOut === true;
  const signingOut = useRef(false);
  const [signOutDone, setSignOutDone] = useState(!signOutRequested);
  useEffect(() => {
    if (!signOutRequested || signingOut.current) return;
    signingOut.current = true;
    signOut().finally(() => {
      setSignOutDone(true);
      // Forget the request, so that reloading this page signs nobody out
      navigate(LOGIN_PATH, { replace: true, state: null });
    });
  }, [signOutRequested, signOut, navigate]);

  if (!signOutDone) {
    return (
      <div className="max-w-md mx-auto px-4 py-16 text-center text-gray-600" role="status">
        Signing out…
      </div>
    );
  }

  // Already signed in (and not signing out): go where the officer was going
  if (status === "authenticated" && !signOutRequested) {
    return <Navigate to={next} replace />;
  }

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting) return;
    if (!badgeId.trim() || !password) {
      setFormError("Enter your badge ID and password.");
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      // On success the state becomes "authenticated" and the page redirects
      // to `next` (below), so there is a single place that navigates.
      await signIn(badgeId.trim(), password);
    } catch (error) {
      setFormError(error?.message || "Sign-in failed. Check the badge ID and password.");
      setSubmitting(false);
    } finally {
      // The password never stays in the page after an attempt
      setPassword("");
    }
  };

  return (
    <div className="max-w-md mx-auto px-4 py-12">
      <div className="card">
        <h1 className="text-2xl font-bold text-gray-900 mb-1">Officer Sign-in</h1>
        <p className="text-sm text-gray-600 mb-6">
          For authorised police personnel only. Accounts are created by an
          administrator.
        </p>

        {notice && NOTICES[notice] && (
          <div
            role="status"
            className="mb-4 rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-800"
          >
            {NOTICES[notice]}
          </div>
        )}
        {status === "unavailable" && (
          <div
            role="status"
            className="mb-4 rounded-md border border-yellow-200 bg-yellow-50 px-3 py-2 text-sm text-yellow-800"
          >
            The server could not be reached. Check the connection and try again.
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate aria-describedby="login-error">
          <div className="space-y-4">
            <div>
              <label htmlFor="badge-id" className="block text-sm font-medium text-gray-700 mb-1">
                Badge ID
              </label>
              <input
                id="badge-id"
                name="username"
                type="text"
                autoComplete="username"
                autoCapitalize="characters"
                spellCheck={false}
                maxLength={64}
                value={badgeId}
                onChange={(e) => setBadgeId(e.target.value)}
                disabled={submitting}
                className="input"
                autoFocus
              />
            </div>
            <div>
              <label htmlFor="password" className="block text-sm font-medium text-gray-700 mb-1">
                Password
              </label>
              <input
                id="password"
                name="password"
                type="password"
                autoComplete="current-password"
                maxLength={1024}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={submitting}
                className="input"
              />
            </div>
          </div>

          <div id="login-error" role="alert" className="mt-4 min-h-[1.25rem] text-sm text-red-600">
            {formError}
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="btn btn-primary w-full mt-2 disabled:opacity-50"
          >
            {submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    </div>
  );
}

export default Login;
