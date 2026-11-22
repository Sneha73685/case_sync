"""
Deepgram Speech-to-Text Service
Handles audio transcription using Deepgram's AI Speech API.
Supports Hindi and English languages with high accuracy.

Production Implementation:
- Uses Deepgram REST API for cloud-based transcription
- Automatic language detection
- Real-time processing with professional accuracy
- Returns transcript text and detected language

Errors: every failure of the speech-to-text step is raised as one of the
typed ``AsrError`` subclasses below, each with a stable ``code`` and a fixed
message. Messages never contain the API key, request headers, the provider's
response body or the audio; the original exception is not chained. The
request has an explicit timeout (DEEPGRAM_TIMEOUT_SECONDS,
DEEPGRAM_CONNECT_TIMEOUT_SECONDS).
"""

import logging
import os
import aiohttp
import json
from typing import Dict, Any, Optional
from pathlib import Path

from core.config import settings

logger = logging.getLogger(__name__)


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
    """No Deepgram API key is configured. The message names the setting, never a value."""
    code = "asr_not_configured"
    retryable = False
    message = (
        "Speech-to-text is not configured: set DEEPGRAM_API_KEY in the "
        "backend environment to enable audio transcription."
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
    """The provider answered, but with no transcript text for the recording."""
    code = "asr_empty"
    retryable = False
    message = "The speech-to-text provider returned no transcript for this recording."


# Every code, in the order of the classes above
ASR_ERROR_CLASSES = (
    AsrNotConfiguredError, AsrAuthError, AsrRateLimitedError, AsrProviderError,
    AsrTimeoutError, AsrNetworkError, AsrEmptyError,
)
ASR_ERROR_CODES = tuple(cls.code for cls in ASR_ERROR_CLASSES)

# Kept for existing callers (routes/upload.py) and tests.
DeepgramNotConfiguredError = AsrNotConfiguredError


def error_for_status(status: int) -> AsrError:
    """The typed error for a non-200 HTTP status from the provider."""
    if status in (401, 403):
        return AsrAuthError(http_status=status)
    if status == 429:
        return AsrRateLimitedError(http_status=status)
    # 5xx, and any other unexpected status (400, 404, 413, a redirect, ...)
    return AsrProviderError(http_status=status)


class DeepgramService:
    """
    Speech-to-text service using Deepgram API.
    Supports Hindi and English audio transcription with professional accuracy.
    """

    def __init__(self):
        """
        Initialize Deepgram service.

        Lazy by design: no credentials are required and no network call is
        made here. The API key is only read when a transcription is requested.
        """
        self.api_url = settings.DEEPGRAM_API_URL
        self.supported_languages = settings.SUPPORTED_LANGUAGES

    def is_configured(self) -> bool:
        """True if a Deepgram API key is available (the key is never exposed)."""
        return bool((settings.DEEPGRAM_API_KEY or "").strip())

    def ensure_configured(self) -> None:
        """Raise AsrNotConfiguredError if transcription cannot run for lack of a key."""
        if not self.is_configured():
            raise AsrNotConfiguredError()

    def client_timeout(self) -> aiohttp.ClientTimeout:
        """
        The explicit request timeout, read from the settings on every call:
        DEEPGRAM_TIMEOUT_SECONDS for the whole request (connect, upload of
        the audio, transcription and response) and
        DEEPGRAM_CONNECT_TIMEOUT_SECONDS for opening the connection.
        """
        return aiohttp.ClientTimeout(
            total=settings.DEEPGRAM_TIMEOUT_SECONDS,
            sock_connect=settings.DEEPGRAM_CONNECT_TIMEOUT_SECONDS,
        )

    def _get_headers(self) -> Dict[str, str]:
        """Get headers for Deepgram API request."""
        self.ensure_configured()
        return {
            'Authorization': f'Token {settings.DEEPGRAM_API_KEY.strip()}'
        }

    def _build_params(self, language: Optional[str] = None) -> Dict[str, str]:
        """Build Deepgram request parameters."""
        params = {
            'model': 'nova-2',  # Latest Deepgram model
            'smart_format': 'true',  # Auto-formatting
            'punctuate': 'true',  # Add punctuation
            'diarize': 'false',  # Single speaker
            'utterances': 'true',  # Get confidence scores
            # Privacy: opt out of the Deepgram Model Improvement Program so
            # complaint audio is not retained or used for model training.
            'mip_opt_out': 'true',
        }

        # Add language parameter if specified
        if language and language in self.supported_languages:
            if language == 'hi':
                params['language'] = 'hi'  # Hindi
            else:
                params['language'] = 'en-IN'  # Indian English
        else:
            # Auto-detect language between Hindi and English
            params['detect_language'] = 'true'

        return params


    async def transcribe(self, audio_path: str, language: Optional[str] = None) -> Dict[str, Any]:
        """
        Transcribe audio file to text using Deepgram API.

        Args:
            audio_path: Path to the audio file
            language: Optional language code ('hi' or 'en'). If None, auto-detects.

        Returns:
            Dict containing:
            - text: Transcribed text
            - language: Detected/specified language code
            - confidence: Transcription confidence score
            - duration: Audio duration in seconds
            - word_count: Number of words transcribed
        """
        self.ensure_configured()

        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Audio file not found: {Path(audio_path).name}")

        if not self.validate_audio_file(audio_path):
            raise ValueError(f"Unsupported audio format: {Path(audio_path).suffix}")

        logger.info("Transcribing audio file: %s", Path(audio_path).name)

        # Prepare Deepgram request parameters
        params = self._build_params(language)

        # Prepare headers with audio content type
        headers = self._get_headers()

        # Determine content type based on file extension
        file_ext = Path(audio_path).suffix.lower()
        content_type_map = {
            '.mp3': 'audio/mpeg',
            '.wav': 'audio/wav',
            '.m4a': 'audio/mp4',
            '.flac': 'audio/flac',
            '.ogg': 'audio/ogg',
            '.opus': 'audio/opus',
            '.webm': 'audio/webm',
            '.mp4': 'audio/mp4',
            '.aac': 'audio/aac'
        }
        headers['Content-Type'] = content_type_map.get(file_ext, 'audio/wav')

        # Read audio file (a local read error is not a speech-to-text error
        # and is raised as it is)
        with open(audio_path, 'rb') as audio_file:
            audio_data = audio_file.read()

        # The provider's error body is never read: it is not needed to
        # classify the failure, and it could echo request details.
        try:
            async with aiohttp.ClientSession(timeout=self.client_timeout()) as session:
                async with session.post(
                    self.api_url,
                    headers=headers,
                    params=params,
                    data=audio_data
                ) as response:
                    if response.status != 200:
                        raise error_for_status(response.status)
                    try:
                        result = await response.json()
                    except TimeoutError:
                        raise
                    except (aiohttp.ContentTypeError, ValueError) as error:
                        # Not JSON: an unexpected provider response
                        raise AsrProviderError(http_status=200, cause=type(error).__name__) from None
        except AsrError:
            raise
        # aiohttp's timeout errors are also ClientErrors: this must come first
        except TimeoutError as error:
            raise AsrTimeoutError(cause=type(error).__name__) from None
        except aiohttp.ClientError as error:
            raise AsrNetworkError(cause=type(error).__name__) from None

        processed = self._process_deepgram_response(result)
        # Execution metadata for provenance (additive keys). Only
        # request parameters: never headers or the API key.
        processed['model'] = params.get('model')
        processed['requested_language'] = params.get('language')
        processed['request_options'] = dict(params)
        return processed

    def _process_deepgram_response(self, response: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process Deepgram API response and extract relevant information.

        Args:
            response: Raw Deepgram API response

        Returns:
            Processed transcription result

        Raises:
            AsrProviderError: the response does not have the expected shape
            AsrEmptyError: the response is well formed but has no transcript text
        """
        # The expected shape; anything else is an unexpected provider response
        results = response.get('results') if isinstance(response, dict) else None
        channels = results.get('channels') if isinstance(results, dict) else None
        if not isinstance(channels, list) or not channels or not isinstance(channels[0], dict):
            raise AsrProviderError(http_status=200)

        alternatives = channels[0].get('alternatives')
        if not isinstance(alternatives, list) or not alternatives or not isinstance(alternatives[0], dict):
            raise AsrProviderError(http_status=200)

        main_result = alternatives[0]
        transcript = main_result.get('transcript')
        if transcript is not None and not isinstance(transcript, str):
            raise AsrProviderError(http_status=200)
        transcript_text = (transcript or '').strip()

        # A well-formed answer with no words (silence, unusable audio)
        if not transcript_text:
            raise AsrEmptyError(http_status=200)

        # Extract metadata
        metadata = response.get('metadata', {})
        if not isinstance(metadata, dict):
            metadata = {}
        duration = metadata.get('duration', 0.0)

        # Detect language from response or transcript content
        detected_language = self._detect_language_from_response(response, transcript_text)

        # Calculate confidence score
        confidence = main_result.get('confidence', 0.0)

        # Count words
        word_count = len(transcript_text.split())

        # Operational metadata only - transcript text is never logged.
        try:
            logger.info(
                "Transcription successful: language=%s duration=%.1fs words=%d confidence=%.2f",
                detected_language, float(duration), word_count, float(confidence)
            )
        except (TypeError, ValueError):
            logger.info("Transcription successful: language=%s words=%d",
                        detected_language, word_count)

        return {
            'text': transcript_text,
            'language': detected_language,
            'confidence': confidence,
            'duration': duration,
            'word_count': word_count,
            'is_real': True,
            'service': 'deepgram',
            # The engine's own language report, before it is reduced to hi/en
            'reported_language': metadata.get('detected_language'),
        }

    def _detect_language_from_response(self, response: Dict[str, Any], text: str) -> str:
        """
        Detect language from Deepgram response or text content.

        Args:
            response: Deepgram API response
            text: Transcribed text

        Returns:
            Language code ('hi' or 'en')
        """
        # Try to get language from Deepgram metadata
        try:
            metadata = response.get('metadata', {})
            detected_lang = metadata.get('detected_language')

            if detected_lang:
                if detected_lang.startswith('hi'):
                    return 'hi'
                elif detected_lang.startswith('en'):
                    return 'en'
        except:
            pass

        # Fallback: Simple text-based detection
        # Check for Devanagari script (Hindi)
        hindi_chars = sum(1 for char in text if '\u0900' <= char <= '\u097F')
        if hindi_chars > len(text) * 0.1:  # If >10% Hindi characters
            return 'hi'

        # Default to English
        return 'en'

    def get_supported_formats(self) -> list:
        """Return list of supported audio formats for Deepgram."""
        return ['.wav', '.mp3', '.m4a', '.flac', '.ogg', '.opus', '.webm', '.mp4', '.3gp', '.aac']

    def validate_audio_file(self, filepath: str) -> bool:
        """
        Validate if the audio file format is supported by Deepgram.

        Args:
            filepath: Path to the audio file

        Returns:
            bool: True if format is supported
        """
        ext = Path(filepath).suffix.lower()
        return ext in self.get_supported_formats()

    def get_file_info(self, filepath: str) -> Dict[str, Any]:
        """
        Get basic information about the audio file.

        Args:
            filepath: Path to the audio file

        Returns:
            Dict with file information
        """
        path_obj = Path(filepath)
        file_size = os.path.getsize(filepath) if os.path.exists(filepath) else 0

        return {
            'filename': path_obj.name,
            'extension': path_obj.suffix.lower(),
            'size_bytes': file_size,
            'size_mb': round(file_size / (1024 * 1024), 2),
            'is_supported': self.validate_audio_file(filepath)
        }


# Create service instance with new name for backward compatibility
class WhisperService(DeepgramService):
    """Backward compatibility alias for DeepgramService."""
    pass


# Singleton instance (construction needs no credentials and makes no API calls)
whisper_service = WhisperService()
