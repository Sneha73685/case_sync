/**
 * CaseSync Main Application Component
 * Sets up routing and global layout
 */

import { useEffect } from "react";
import {
  createBrowserRouter,
  RouterProvider,
  Outlet,
  Link,
  Navigate,
  useLocation,
} from "react-router-dom";
import Upload from "./pages/Upload";
import Dashboard from "./pages/Dashboard";
import Review from "./pages/Review";
import Register from "./pages/Register";
import Login from "./pages/Login";
import useStore from "./store/useStore";
import useAuth, { connectAuthToApi } from "./store/useAuth";
import { loginPathFor } from "./utils/authRedirect";

// A request refused with 401 ends the officer's session in the interface
connectAuthToApi();

// Navigation Header Component
function Header() {
  const location = useLocation();
  const currentCase = useStore((state) => state.currentCase);
  const officer = useAuth((state) => state.officer);
  const signedIn = useAuth((state) => state.status === "authenticated");

  const isActive = (path) => location.pathname === path;

  return (
    <header className="bg-police-navy text-white shadow-lg">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-16">
          {/* Logo and Title: a fresh registration. The current case is
              cleared when the page is reached (state.newCase, see Layout),
              not on the click itself: a click can be cancelled by the
              unsaved-changes guard of the case page, and must then change
              nothing. */}
          <Link
            to="/cases/new"
            state={{ newCase: true }}
            className="flex items-center space-x-3"
          >
            <div className="w-10 h-10 bg-police-gold rounded-full flex items-center justify-center">
              <svg
                className="w-6 h-6 text-police-navy"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                />
              </svg>
            </div>
            <div>
              <h1 className="text-xl font-bold">CaseSync</h1>
              <p className="text-xs text-gray-300">AI-Powered FIR Generation</p>
            </div>
          </Link>

          {/* Navigation Links: only for a signed-in officer */}
          {signedIn && (
            <nav className="flex items-center space-x-4">
              <Link
                to="/dashboard"
                className={`px-3 py-2 rounded-md text-sm font-medium transition-colors ${
                  isActive("/dashboard")
                    ? "bg-primary-600"
                    : "hover:bg-primary-700"
                }`}
              >
                Dashboard
              </Link>
              <Link
                to="/cases/new"
                className={`px-3 py-2 rounded-md text-sm font-medium transition-colors ${
                  isActive("/cases/new")
                    ? "bg-primary-600"
                    : "hover:bg-primary-700"
                }`}
              >
                New Case
              </Link>
              <Link
                to="/upload"
                className={`px-3 py-2 rounded-md text-sm font-medium transition-colors ${
                  isActive("/upload") ? "bg-primary-600" : "hover:bg-primary-700"
                }`}
              >
                Upload Audio
              </Link>
              {currentCase && (
                <Link
                  to={`/review/${currentCase.id}`}
                  className={`px-3 py-2 rounded-md text-sm font-medium transition-colors ${
                    location.pathname.includes("/review")
                      ? "bg-primary-600"
                      : "hover:bg-primary-700"
                  }`}
                >
                  Current Case
                </Link>
              )}
            </nav>
          )}

          {/* The signed-in officer, from the server session. Signing out
              happens when the sign-in page is reached (state.signOut), so an
              unsaved-changes guard can still keep the officer here. */}
          {signedIn && (
            <div className="flex items-center space-x-3 pl-4 ml-4 border-l border-primary-700">
              <div className="text-right leading-tight" data-testid="signed-in-officer">
                <p className="text-sm font-medium">{officer?.name}</p>
                <p className="text-xs text-gray-300">Badge {officer?.badge_id}</p>
              </div>
              <Link
                to="/login"
                state={{ signOut: true }}
                className="px-3 py-2 rounded-md text-sm font-medium transition-colors hover:bg-primary-700"
              >
                Sign out
              </Link>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}

// Error Boundary Component
function ErrorBoundary({ children }) {
  return children;
}

// Toast Notification Component
function ToastNotification() {
  const { error, successMessage, clearError, clearSuccess } = useStore();

  if (!error && !successMessage) return null;

  return (
    <div className="fixed top-20 right-4 z-50 space-y-2">
      {error && (
        <div className="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded-lg shadow-lg flex items-center justify-between max-w-md">
          <div className="flex items-center">
            <svg
              className="w-5 h-5 mr-2"
              fill="currentColor"
              viewBox="0 0 20 20"
            >
              <path
                fillRule="evenodd"
                d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z"
                clipRule="evenodd"
              />
            </svg>
            <span className="text-sm">{error}</span>
          </div>
          <button
            onClick={clearError}
            className="ml-4 text-red-500 hover:text-red-700"
          >
            <svg className="w-4 h-4" fill="currentColor" viewBox="0 0 20 20">
              <path
                fillRule="evenodd"
                d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                clipRule="evenodd"
              />
            </svg>
          </button>
        </div>
      )}

      {successMessage && (
        <div className="bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded-lg shadow-lg flex items-center justify-between max-w-md">
          <div className="flex items-center">
            <svg
              className="w-5 h-5 mr-2"
              fill="currentColor"
              viewBox="0 0 20 20"
            >
              <path
                fillRule="evenodd"
                d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z"
                clipRule="evenodd"
              />
            </svg>
            <span className="text-sm">{successMessage}</span>
          </div>
          <button
            onClick={clearSuccess}
            className="ml-4 text-green-500 hover:text-green-700"
          >
            <svg className="w-4 h-4" fill="currentColor" viewBox="0 0 20 20">
              <path
                fillRule="evenodd"
                d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                clipRule="evenodd"
              />
            </svg>
          </button>
        </div>
      )}
    </div>
  );
}

// Loading Overlay Component
function LoadingOverlay() {
  const loading = useStore((state) => state.loading);

  if (!loading) return null;

  return (
    <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
      <div className="bg-white p-6 rounded-lg shadow-xl flex flex-col items-center">
        <div className="loading-spinner w-12 h-12 mb-4"></div>
        <p className="text-gray-600">Processing...</p>
      </div>
    </div>
  );
}

// Footer Component
function Footer() {
  return (
    <footer className="bg-gray-100 border-t mt-auto">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-4">
        <div className="flex items-center justify-between text-sm text-gray-500">
          <p>CaseSync - AI-Powered FIR Generation System</p>
          <p>Supports Hindi & English</p>
        </div>
      </div>
    </footer>
  );
}

// Shown instead of a page while the session is being checked, or when the
// server cannot be reached to check it
function SessionCheck() {
  const status = useAuth((state) => state.status);
  const checkSession = useAuth((state) => state.checkSession);

  if (status === "unavailable") {
    return (
      <div className="max-w-md mx-auto px-4 py-16 text-center" role="alert">
        <p className="text-gray-700 mb-4">
          The server could not be reached to check your session.
        </p>
        <button type="button" className="btn btn-primary" onClick={checkSession}>
          Try again
        </button>
      </div>
    );
  }
  return (
    <div className="max-w-md mx-auto px-4 py-16 text-center text-gray-600" role="status">
      Checking your session…
    </div>
  );
}

// Every application page requires a signed-in officer. Without one, the
// officer is sent to the sign-in page, which returns here afterwards.
// The server enforces this too: every API route except sign-in refuses a
// request without a valid session.
export function RequireAuth() {
  const location = useLocation();
  const status = useAuth((state) => state.status);

  if (status === "authenticated") return <Outlet />;
  if (status === "anonymous") return <Navigate to={loginPathFor(location)} replace />;
  return <SessionCheck />;
}

// Page frame shared by every route
function Layout() {
  // Arriving with state.newCase (the logo) starts afresh: the current case
  // is cleared here, once the navigation has really happened
  const location = useLocation();
  const startNewCase = location.state?.newCase === true;
  const reset = useStore((state) => state.reset);
  useEffect(() => {
    if (startNewCase) reset();
  }, [startNewCase, location.key, reset]);

  // Ask the server once who is signed in (the session cookie is HttpOnly)
  const authStatus = useAuth((state) => state.status);
  const checkSession = useAuth((state) => state.checkSession);
  useEffect(() => {
    if (authStatus === "unknown") checkSession();
  }, [authStatus, checkSession]);

  return (
    <div className="min-h-screen flex flex-col">
      <Header />
      <ToastNotification />
      <LoadingOverlay />

      <main className="flex-1">
        <Outlet />
      </main>

      <Footer />
    </div>
  );
}

// "/" opens registration, keeping any navigation state (such as newCase)
function RegistrationFirst() {
  const location = useLocation();
  return <Navigate to="/cases/new" replace state={location.state} />;
}

// Registration first; the audio-first upload stays available at /upload.
// Every page except /login requires a signed-in officer (RequireAuth).
// A data router is used because only it lets a page hold back a navigation
// (the unsaved-changes guards). Exported for tests.
export const routes = [
  {
    element: <Layout />,
    children: [
      { path: "/login", element: <Login /> },
      {
        element: <RequireAuth />,
        children: [
          { path: "/", element: <RegistrationFirst /> },
          { path: "/cases/new", element: <Register /> },
          { path: "/upload", element: <Upload /> },
          { path: "/dashboard", element: <Dashboard /> },
          { path: "/review/:caseId", element: <Review /> },
        ],
      },
    ],
  },
];

const router = createBrowserRouter(routes);

// Main App Component
function App() {
  return <RouterProvider router={router} />;
}

export default App;
