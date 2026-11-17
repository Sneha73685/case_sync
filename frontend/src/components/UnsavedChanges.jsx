/**
 * Protection for text that has been typed but not saved.
 *
 * Leaving the page inside the application (header links, Dashboard, the
 * browser's back/forward buttons) is held back while `when` is true, and
 * UnsavedChangesDialog lets the user stay or leave. Reloading or closing
 * the tab, or going to another site, cannot be held back by the
 * application: there the browser shows its own confirmation. In-app
 * navigation never reaches that handler, so only one dialog appears.
 */

import { useCallback, useEffect, useRef } from "react";
import { useBlocker } from "react-router-dom";

export function useUnsavedChangesGuard(when) {
  // Read at navigation time, so a navigation started right after saving
  // (before the next render) is not held back.
  const whenRef = useRef(when);
  whenRef.current = when;
  const bypassRef = useRef(false);

  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      !bypassRef.current &&
      whenRef.current &&
      currentLocation.pathname !== nextLocation.pathname,
  );

  useEffect(() => {
    if (!when) return undefined;
    const warnBeforeUnload = (event) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [when]);

  // Let the next navigation through (used after a successful save)
  const allowNavigation = useCallback(() => {
    bypassRef.current = true;
  }, []);

  return { blocker, allowNavigation };
}

export function UnsavedChangesDialog({ blocker, message }) {
  if (blocker.state !== "blocked") return null;

  return (
    <div
      className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="unsaved-title"
      aria-describedby="unsaved-message"
    >
      <div className="bg-white p-6 rounded-lg shadow-xl max-w-md mx-4">
        <h2 id="unsaved-title" className="text-lg font-semibold text-gray-900 mb-2">
          Unsaved changes
        </h2>
        <p id="unsaved-message" className="text-sm text-gray-600 mb-5">
          {message}
        </p>
        <div className="flex justify-end space-x-3">
          <button
            onClick={() => blocker.proceed()}
            className="btn btn-secondary text-red-600"
          >
            Leave without saving
          </button>
          <button
            autoFocus
            onClick={() => blocker.reset()}
            className="btn btn-primary"
          >
            Stay and keep editing
          </button>
        </div>
      </div>
    </div>
  );
}
