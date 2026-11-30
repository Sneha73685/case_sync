"""
Typed speech-to-text errors, shared by every ASR adapter.

Each error has a stable ``code`` (stored as cases.processing_error_code), a
``retryable`` flag (whether trying again unchanged may succeed) and a fixed
message. Messages never contain credentials, request headers, a provider's
response body, file paths, transcript text or the audio. Diagnostics carry
only an HTTP status code and the type name of an underlying exception, never
its message; the original exception is not chained.

The first seven classes were moved unchanged from the former
services/whisper_service.py (Deepgram). C8 adds the two local-engine codes:
``asr_model_unavailable`` and ``asr_engine``.
"""

from typing import Optional


class AsrError(Exception):
    """
    A failure of the speech-to-text step. Subclasses fix ``code`` (stable,
    machine-readable; stored later as cases.processing_error_code),
    ``retryable`` (whether trying again unchanged may succeed) and the
    message. Diagnostics carry only an HTTP status code and the type name of
    an underlying exception, never its message.
    """
    code = "asr_provider"
    retryable = True
    message = "Speech-to-text failed."

    def __init__(self, *, http_status: Optional[int] = None, cause: Optional[str] = None):
        super().__init__(self.message)
        self.http_status = http_status if isinstance(http_status, int) else None
        # Only a type name (e.g. "ClientConnectorError"): never a message
        self.cause = cause if isinstance(cause, str) and cause.isidentifier() else None


class AsrNotConfiguredError(AsrError, RuntimeError):
    """The Deepgram adapter is not enabled (ENABLE_EXTERNAL_ASR) or has no API key.
    The message names the settings, never a value."""
    code = "asr_not_configured"
    retryable = False
    message = (
        "Speech-to-text is not configured: set ENABLE_EXTERNAL_ASR=true and "
        "DEEPGRAM_API_KEY in the backend environment to enable audio transcription."
    )


class AsrAuthError(AsrError):
    """The provider refused the credentials (HTTP 401 or 403)."""
    code = "asr_auth"
    retryable = False
    message = "The speech-to-text provider refused the server's credentials."


class AsrRateLimitedError(AsrError):
    """The provider is limiting requests (HTTP 429)."""
    code = "asr_rate_limited"
    retryable = True
    message = "The speech-to-text provider is limiting requests. Try again later."


class AsrProviderError(AsrError):
    """The provider answered with an error status (5xx, or any other non-200) or an unusable response."""
    code = "asr_provider"
    retryable = True
    message = "The speech-to-text provider returned an error or an unexpected response."


class AsrTimeoutError(AsrError):
    """The provider did not answer within the configured timeout."""
    code = "asr_timeout"
    retryable = True
    message = "The speech-to-text provider did not answer in time."


class AsrNetworkError(AsrError):
    """The provider could not be reached, or the connection failed."""
    code = "asr_network"
    retryable = True
    message = "The speech-to-text provider could not be reached."


class AsrEmptyError(AsrError):
    """The engine answered, but with no transcript text for the recording."""
    code = "asr_empty"
    retryable = False
    message = "The speech-to-text provider returned no transcript for this recording."


class AsrModelUnavailableError(AsrError):
    """
    The local engine cannot run: faster-whisper is not installed, or the
    pinned model is not in the local model cache. Nothing is ever downloaded
    at run time; the administrator installs the model once
    (docs/architecture/local_asr_adapter.md).
    """
    code = "asr_model_unavailable"
    retryable = False
    message = "The local speech-to-text model is not installed on this server."


class AsrEngineError(AsrError):
    """The local engine failed while loading the model or transcribing."""
    code = "asr_engine"
    retryable = True
    message = "The local speech-to-text engine failed."


# Every code, in the order of the classes above
ASR_ERROR_CLASSES = (
    AsrNotConfiguredError, AsrAuthError, AsrRateLimitedError, AsrProviderError,
    AsrTimeoutError, AsrNetworkError, AsrEmptyError, AsrModelUnavailableError, AsrEngineError,
)
ASR_ERROR_CODES = tuple(cls.code for cls in ASR_ERROR_CLASSES)

# Kept for existing callers and tests.
DeepgramNotConfiguredError = AsrNotConfiguredError


def error_for_status(status: int) -> AsrError:
    """The typed error for a non-200 HTTP status from the provider."""
    if status in (401, 403):
        return AsrAuthError(http_status=status)
    if status == 429:
        return AsrRateLimitedError(http_status=status)
    # 5xx, and any other unexpected status (400, 404, 413, a redirect, ...)
    return AsrProviderError(http_status=status)
