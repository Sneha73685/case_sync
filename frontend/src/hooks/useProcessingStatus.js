/**
 * Follow the background processing of a case's recording
 * (GET /api/cases/{id}/processing) and retry it when it failed
 * (POST /api/cases/{id}/retry).
 *
 * Polling:
 * - every POLL_INTERVAL_MS while the status is queued, transcribing or
 *   extracting; it stops at ready or failed, when the component unmounts,
 *   and when the officer is signed out;
 * - one request at a time: the next poll is scheduled only after the
 *   previous answer (a chain of timeouts, not an interval), and a guard
 *   refuses to start a second request while one is in flight;
 * - a failed poll is retried after a growing delay; after
 *   MAX_POLL_FAILURES failures in a row polling pauses ("paused") until
 *   resume() is called. A 401 stops it at once (the session has ended).
 *
 * ``initial`` is the processing part of the case as last loaded (case
 * detail); it is taken over whenever the case is loaded again.
 * ``onSettled(status)`` is called once each time polling sees the case
 * leave the active stages (ready or failed).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { getProcessingStatus, retryProcessing } from "../api/api";
import useAuth from "../store/useAuth";
import { isActiveProcessing } from "../utils/processing";

export const POLL_INTERVAL_MS = 2000;
export const MAX_POLL_FAILURES = 5;
const MAX_BACKOFF_MS = 15000;

export { isActiveProcessing };

export default function useProcessingStatus(caseId, initial, { onSettled } = {}) {
  const [processing, setProcessing] = useState(initial ?? null);
  const [paused, setPaused] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState(null);
  const signedOut = useAuth((state) => state.status === "anonymous");

  const inFlight = useRef(false);
  const retryRunning = useRef(false);
  const onSettledRef = useRef(onSettled);
  onSettledRef.current = onSettled;

  // Take over the case's processing fields whenever the case is (re)loaded
  const initialKey = initial
    ? `${initial.case_id}|${initial.processing_status}|${initial.processing_updated_at}`
    : "";
  useEffect(() => {
    setProcessing((current) => {
      if (!initial) return null;
      // Keep a message already fetched for the same failure
      const sameFailure =
        current?.processing_status === "failed" &&
        initial.processing_status === "failed" &&
        current?.processing_updated_at === initial.processing_updated_at;
      return sameFailure ? { ...initial, ...current } : initial;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialKey]);

  const status = processing?.processing_status ?? null;
  const active = isActiveProcessing(status);

  // The case detail does not carry the failure's fixed message: fetch it once
  const needsMessage = status === "failed" && !processing?.processing_error_message;
  useEffect(() => {
    if (!caseId || !needsMessage || signedOut) return undefined;
    let cancelled = false;
    getProcessingStatus(caseId)
      .then((next) => {
        if (!cancelled) setProcessing(next);
      })
      .catch(() => {
        // The failure is shown without its message; nothing to repeat
      });
    return () => {
      cancelled = true;
    };
  }, [caseId, needsMessage, signedOut]);

  // The polling chain
  useEffect(() => {
    if (!caseId || !active || paused || signedOut) return undefined;
    let cancelled = false;
    let timer = null;
    let failures = 0;

    const schedule = (delay) => {
      timer = setTimeout(tick, delay);
    };

    async function tick() {
      if (cancelled) return;
      if (inFlight.current) {
        // A request (from an earlier chain) is still out: never overlap
        schedule(POLL_INTERVAL_MS);
        return;
      }
      inFlight.current = true;
      try {
        const next = await getProcessingStatus(caseId);
        if (cancelled) return;
        failures = 0;
        setProcessing(next);
        if (isActiveProcessing(next.processing_status)) {
          schedule(POLL_INTERVAL_MS);
        } else {
          onSettledRef.current?.(next.processing_status);
        }
      } catch (error) {
        if (cancelled || error?.status === 401) return;
        failures += 1;
        if (failures >= MAX_POLL_FAILURES) {
          setPaused(true);
        } else {
          schedule(Math.min(POLL_INTERVAL_MS * 2 ** failures, MAX_BACKOFF_MS));
        }
      } finally {
        inFlight.current = false;
      }
    }

    schedule(POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [caseId, active, paused, signedOut]);

  const resume = useCallback(() => setPaused(false), []);

  const retry = useCallback(async () => {
    if (!caseId || retryRunning.current) return;
    retryRunning.current = true;
    setRetrying(true);
    setRetryError(null);
    try {
      const accepted = await retryProcessing(caseId);
      setPaused(false);
      // Queued again: the polling chain starts from this state
      setProcessing((current) => ({
        ...current,
        case_id: caseId,
        processing_status: accepted.processing_status,
        processing_error_code: null,
        processing_error_message: null,
      }));
    } catch (error) {
      setRetryError(error?.message || "The case could not be queued again.");
      // Show the state as stored (it may have changed, e.g. audio_missing)
      try {
        setProcessing(await getProcessingStatus(caseId));
      } catch {
        // Keep what is shown
      }
    } finally {
      retryRunning.current = false;
      setRetrying(false);
    }
  }, [caseId]);

  return { processing, status, active, paused, resume, retry, retrying, retryError };
}
