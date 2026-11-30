"""
Deepgram adapter: the selected speech-to-text provider (ADR-001).

The default engine (ASR_ENGINE=deepgram), but opt-in: it sends a recording
only when ENABLE_EXTERNAL_ASR=true *and* DEEPGRAM_API_KEY is set
(services/asr/__init__.py). A key alone does not enable it.
Use it only for synthetic data, or for recordings whose consent covers an
external provider; never for the local-only evaluation recordings (ADR-001).

DeepgramService is the former services/whisper_service.py, moved unchanged
apart from the request language and the sanitised utterances it now returns.
DeepgramAdapter wraps it in the AsrAdapter contract.

Errors: every failure of the speech-to-text step is raised as one of the
typed ``AsrError`` subclasses (services/asr/errors.py), each with a stable
``code`` and a fixed message. Messages never contain the API key, request
headers, the provider's response body or the audio; the original exception
is not chained. The request has an explicit timeout (DEEPGRAM_TIMEOUT_SECONDS,
DEEPGRAM_CONNECT_TIMEOUT_SECONDS).
"""

import logging
import math
import os
import aiohttp
import json
from typing import Dict, Any, Optional
from pathlib import Path

from core.config import settings
from services.asr.assembly import RawSegment, RawWord, assemble_transcription
from services.asr.base import AsrAdapter, AsrTranscription
from services.asr.errors import (  # noqa: F401  (re-exported for callers and tests)
    ASR_ERROR_CLASSES, ASR_ERROR_CODES, AsrAuthError, AsrEmptyError, AsrError, AsrNetworkError,
    AsrNotConfiguredError, AsrProviderError, AsrRateLimitedError, AsrTimeoutError,
    DeepgramNotConfiguredError, error_for_status,
)

logger = logging.getLogger(__name__)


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
            # Timed utterances and words (requested with utterances=true),
            # copied field by field; anything of an unexpected type is dropped
            'utterances': _sanitised_utterances(results.get('utterances')),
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


def _seconds(value) -> Optional[float]:
    """A finite number as float; None for anything else (bool, text, NaN, infinity)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _sanitised_utterances(utterances) -> list:
    """Only start, end, transcript and the words' text, start, end and confidence."""
    if not isinstance(utterances, list):
        return []
    kept = []
    for utterance in utterances:
        if not isinstance(utterance, dict) or not isinstance(utterance.get('transcript'), str):
            continue
        start, end = _seconds(utterance.get('start')), _seconds(utterance.get('end'))
        if start is None or end is None:
            continue
        words = []
        for word in utterance.get('words') or []:
            if not isinstance(word, dict):
                continue
            text = word.get('punctuated_word') or word.get('word')
            w_start, w_end = _seconds(word.get('start')), _seconds(word.get('end'))
            if isinstance(text, str) and w_start is not None and w_end is not None:
                words.append({'text': text, 'start': w_start, 'end': w_end,
                              'confidence': _seconds(word.get('confidence'))})
        kept.append({'transcript': utterance['transcript'], 'start': start, 'end': end,
                     'words': words})
    return kept


# Construction needs no credentials and makes no API calls
deepgram_service = DeepgramService()


class DeepgramAdapter(AsrAdapter):
    """
    The AsrAdapter contract over DeepgramService. Off unless
    ENABLE_EXTERNAL_ASR is true; then it also needs DEEPGRAM_API_KEY.
    While off, transcribe() raises AsrNotConfiguredError before any request.
    """

    engine = "deepgram"

    def __init__(self, service: Optional[DeepgramService] = None):
        self.service = service or deepgram_service

    def is_ready(self) -> bool:
        return bool(settings.ENABLE_EXTERNAL_ASR) and self.service.is_configured()

    def ensure_ready(self) -> None:
        if not self.is_ready():
            raise AsrNotConfiguredError()

    async def transcribe(self, audio_path: str, *, language: str) -> AsrTranscription:
        self.ensure_ready()
        result = await self.service.transcribe(audio_path, language=language)
        # A missing, zero, negative or non-numeric duration is not used: it is
        # taken from the utterances instead (or a minimal positive value)
        duration = _seconds(result.get('duration'))
        if duration is not None and duration <= 0:
            duration = None
        utterances = result.get('utterances') or []
        if utterances:
            raw = [RawSegment(
                text=u['transcript'], start=u['start'], end=u['end'],
                # Deepgram words carry no leading space: the engine's spacing is a single space
                words=[RawWord(text=(' ' if i else '') + w['text'], start=w['start'], end=w['end'],
                               probability=w['confidence']) for i, w in enumerate(u['words'])],
            ) for u in utterances]
        else:
            # No timed utterances: one segment over the whole recording, without words
            raw = [RawSegment(text=result['text'], start=0.0, end=duration or 0.0)]
        if duration is None:
            duration = max([segment.end for segment in raw] + [0.0]) or 0.001
        return assemble_transcription(
            raw, duration_seconds=duration, language=language, engine=self.engine,
            model=result.get('model') or 'nova-2', model_revision=None,
            decoding={}, reported_language=result.get('reported_language'),
            confidence=_seconds(result.get('confidence')),
            request_options=result.get('request_options'),
        )
