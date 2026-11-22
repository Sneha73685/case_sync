"""
CaseSync Configuration Module
Handles all application configuration using Pydantic Settings.
Environment variables can override default values.
"""

from pydantic import Field
from pydantic_settings import BaseSettings
from typing import List, Optional
import os


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.
    Default values provided for local development.
    """

    # Application metadata
    APP_NAME: str = "CaseSync"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database configuration
    # Format: postgresql://user:password@host:port/database
    # SQLite fallback for development: sqlite:///./casesync.db
    DATABASE_URL: str = "sqlite:///./casesync.db"

    # Browser origins of the frontend. Used for CORS and, for every
    # state-changing API request, as the Origin allow-list (core/auth.py):
    # a POST/PUT/PATCH/DELETE whose Origin header is not listed is refused
    # with 403. Development: the Vite dev server (5173) and the separate
    # evaluation frontend (5174). Docker sets its own value.
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://localhost:5174"]

    # Officer sessions (core/auth.py). A session ends after
    # SESSION_IDLE_MINUTES without a request, and in any case
    # SESSION_MAX_HOURS after sign-in.
    SESSION_IDLE_MINUTES: int = Field(30, ge=1)
    SESSION_MAX_HOURS: int = Field(12, ge=1)
    # Send the session cookie only over HTTPS. Must be true anywhere other
    # than localhost development; HTTPS is mandatory outside localhost.
    SESSION_COOKIE_SECURE: bool = False

    # File upload settings
    UPLOAD_DIR: str = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024  # 50MB
    ALLOWED_AUDIO_TYPES: List[str] = [
        "audio/wav", "audio/mpeg", "audio/mp3", "audio/mp4",
        "audio/x-m4a", "audio/webm", "audio/ogg"
    ]

    # Deepgram API settings
    # Optional at startup: the app must boot without it. Transcription
    # raises a clear error when invoked without a configured key.
    DEEPGRAM_API_KEY: str = ""
    DEEPGRAM_API_URL: str = "https://api.deepgram.com/v1/listen"
    # Explicit limits on the Deepgram request (services/whisper_service.py).
    # The total covers connecting, sending the audio, transcription and the
    # answer. Its default stays below the 300 s that the browser and nginx
    # wait for an upload, so the server reports a timeout (asr_timeout)
    # before the client gives up.
    DEEPGRAM_TIMEOUT_SECONDS: float = Field(240.0, gt=0, le=3600)
    DEEPGRAM_CONNECT_TIMEOUT_SECONDS: float = Field(15.0, gt=0, le=300)

    # NER model for multilingual entity extraction
    NER_MODEL: str = "bert-base-multilingual-cased"

    # Speech-to-text settings
    # Supported languages for Deepgram
    SUPPORTED_LANGUAGES: List[str] = ["en", "hi"]
    DEFAULT_LANGUAGE: str = "en"

    # Legal provision printed under the FIR title, per language template.
    # Deliberately unset by default: the application never assumes which
    # legislation applies. When unset, the draft shows an explicit
    # "[Legal provision - to be confirmed by officer]" marker.
    FIR_LEGAL_REFERENCE_EN: Optional[str] = None
    FIR_LEGAL_REFERENCE_HI: Optional[str] = None

    # PDF generation settings
    PDF_OUTPUT_DIR: str = os.path.join(os.path.dirname(os.path.dirname(__file__)), "pdfs")

    # Hindi font path for PDF generation (Noto Sans Devanagari)
    HINDI_FONT_PATH: str = ""  # Will be set during initialization

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"  # Ignore extra fields from old .env files


# Global settings instance
settings = Settings()

# Ensure upload and PDF directories exist
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
os.makedirs(settings.PDF_OUTPUT_DIR, exist_ok=True)
