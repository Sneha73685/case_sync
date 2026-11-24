/**
 * Audio Player (C9 transcript workspace)
 *
 * Plays the case's stored recording from the authenticated streaming
 * endpoint (GET /api/cases/{case_id}/audio). The browser sends the session
 * cookie and fetches byte ranges itself, so seeking does not download the
 * whole file.
 *
 * The parent seeks through a ref:
 *
 *   const player = useRef(null);
 *   player.current.seekTo(12.4);   // seek, then start playing
 *
 * A seek requested before the recording's metadata has loaded is kept and
 * applied as soon as it has. A playback refusal (for example a browser that
 * blocks playback it does not consider user-initiated) leaves the player at
 * the requested position with a message; nothing is retried automatically.
 */

import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";

export const PLAYER_MESSAGES = {
  loading: "Loading the recording…",
  loadError:
    "The recording could not be loaded. It may not be stored for this case, or your session may have ended.",
  playRefused: "Playback did not start. Press play on the player to continue from this point.",
};

export function formatClock(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value < 0) return "0:00";
  const whole = Math.floor(value);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const secs = String(whole % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

/**
 * @param {Object} props
 * @param {string} props.src - Audio URL (caseAudioUrl(caseId))
 * @param {Function} [props.onTimeUpdate] - (seconds) while playing or after a seek
 */
const AudioPlayer = forwardRef(function AudioPlayer({ src, onTimeUpdate = () => {} }, ref) {
  const audio = useRef(null);
  const pendingSeek = useRef(null);
  const [status, setStatus] = useState("loading"); // loading | ready | error
  const [notice, setNotice] = useState(null);

  // A new recording: start over
  useEffect(() => {
    setStatus("loading");
    setNotice(null);
    pendingSeek.current = null;
  }, [src]);

  const play = useCallback(async () => {
    const element = audio.current;
    if (!element) return;
    try {
      await element.play();
      setNotice(null);
    } catch {
      setNotice(PLAYER_MESSAGES.playRefused);
    }
  }, []);

  const applySeek = useCallback(
    (seconds) => {
      const element = audio.current;
      if (!element) return;
      const duration = Number.isFinite(element.duration) ? element.duration : null;
      const target = Math.max(0, duration === null ? seconds : Math.min(seconds, duration));
      try {
        element.currentTime = target;
      } catch {
        setNotice(PLAYER_MESSAGES.playRefused);
        return;
      }
      onTimeUpdate(target);
      play();
    },
    [onTimeUpdate, play],
  );

  useImperativeHandle(
    ref,
    () => ({
      seekTo(seconds) {
        const value = Number(seconds);
        if (!Number.isFinite(value)) return;
        const element = audio.current;
        // HAVE_METADATA (1): the duration is known and seeking is possible
        if (!element || element.readyState < 1) {
          pendingSeek.current = value;
          return;
        }
        applySeek(value);
      },
    }),
    [applySeek],
  );

  const handleLoadedMetadata = () => {
    setStatus("ready");
    if (pendingSeek.current !== null) {
      const value = pendingSeek.current;
      pendingSeek.current = null;
      applySeek(value);
    }
  };

  const handleError = () => {
    setStatus("error");
    pendingSeek.current = null;
  };

  return (
    <div className="space-y-1" data-testid="audio-player">
      <audio
        ref={audio}
        src={src}
        controls
        preload="metadata"
        className="w-full"
        aria-label="Complaint recording"
        onLoadedMetadata={handleLoadedMetadata}
        onTimeUpdate={(event) => onTimeUpdate(event.currentTarget.currentTime)}
        onSeeked={(event) => onTimeUpdate(event.currentTarget.currentTime)}
        onError={handleError}
      />
      {status === "loading" && (
        <p className="text-xs text-gray-500" role="status">
          {PLAYER_MESSAGES.loading}
        </p>
      )}
      {status === "error" && (
        <p className="text-xs text-red-600" role="alert">
          {PLAYER_MESSAGES.loadError}
        </p>
      )}
      {notice && status !== "error" && (
        <p className="text-xs text-orange-700" role="status">
          {notice}
        </p>
      )}
    </div>
  );
});

export default AudioPlayer;
