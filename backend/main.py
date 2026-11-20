"""
CaseSync - AI-Powered FIR Generation System
Main FastAPI Application Entry Point

This system supports Hindi and English language processing for
Indian law enforcement FIR (First Information Report) generation.

Pipeline: Audio Input → Whisper ASR → BERT NER → FIR Draft → Officer Review → PDF Output
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import logging
import time

from core.config import settings
from core.errors import INTERNAL_ERROR_MESSAGE, describe_error_location
from database import SchemaRevisionError, schema_error_message, verify_schema_revision

# Import routers
from routes import upload, ner, fir, review, pdf, people
from services.whisper_service import whisper_service

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("casesync")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup: verify, read-only, that the database is at the migration head.
    # Startup never creates tables and never migrates (backend/migrations/README.md).
    logger.info("Starting %s v%s", settings.APP_NAME, settings.APP_VERSION)
    try:
        revision = verify_schema_revision()
    except SchemaRevisionError as exc:
        # Built from fixed text, revision IDs and counts only: safe to show.
        message = schema_error_message(exc)
        logger.error("Database schema check failed: %s", message)
        raise RuntimeError(f"Database schema check failed: {message}") from None
    except Exception as exc:
        # Any other database error message can contain the connection URL,
        # host or user. Log only type and location, and stop startup with a
        # clean error ("from None" keeps the original message out of the
        # server's startup traceback).
        logger.error(
            "Database schema check failed: %s at %s",
            type(exc).__name__, describe_error_location(exc)
        )
        raise RuntimeError("Database schema check failed; see the application log.") from None
    logger.info("Database schema is at revision %s.", revision)
    logger.info("Application startup complete.")

    yield  # Application runs here

    # Shutdown: Cleanup resources
    logger.info("Application shutting down...")


# Initialize FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    description="""
    ## CaseSync - FIR draft preparation (academic prototype)

    Prepares a First Information Report (FIR) *draft* from a recorded
    complaint for an officer to check, edit, review and approve. It is an
    undergraduate prototype: there is no authentication, the output is not a
    legally validated FIR, and it must not be used with real complaint data.

    ### Features:
    - **Case registration**: register a case from a form, then attach its recording
    - **Speech-to-text**: Deepgram API (model `nova-2`, external service), with
      automatic Hindi/English detection
    - **Transcript versions**: the original transcript is kept; corrections are new versions
    - **Entity suggestions**: English model `dslim/bert-base-NER` plus regular-expression
      patterns; Hindi text uses the patterns only. Results are suggestions for the officer
    - **People of a case**: officer-assigned roles and confirmations (not used in the draft)
    - **Template-based draft**: fixed English/Hindi template; missing or unconfirmed
      values are shown as explicit markers, never filled in
    - **Officer review**: DRAFT, REVIEWED, APPROVED, REJECTED; an approved case is final
    - **PDF download** of the stored draft

    ### Languages:
    - English (en)
    - Hindi (hi)
    """,
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc"
)

# Configure CORS middleware for frontend access
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _safe_error_response(request: Request, exc: Exception) -> JSONResponse:
    """
    Log an unhandled error and build the generic 500 response.

    Exception messages can carry complaint data, SQL values or secrets, so
    they are never logged and never returned to the client - in any mode,
    including DEBUG. What is logged is diagnostic but value-free: the
    exception type, the route, and where in the code it was raised
    (file:line in function). Only the URL path is logged, never the query.
    """
    logger.error(
        "Unhandled %s on %s %s at %s",
        type(exc).__name__, request.method, request.url.path, describe_error_location(exc)
    )
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "message": INTERNAL_ERROR_MESSAGE,
            "detail": None
        }
    )


# Request timing + unhandled error middleware
@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    """
    Add processing time to response headers for monitoring.

    Unhandled errors are converted to the generic response here, so they do
    not propagate to the ASGI server, which would otherwise log the full
    traceback including the exception message.
    """
    start_time = time.time()
    try:
        response = await call_next(request)
    except Exception as exc:
        response = _safe_error_response(request, exc)
    process_time = time.time() - start_time
    response.headers["X-Process-Time"] = str(process_time)
    return response


# Global exception handler (fallback for errors raised outside the middleware)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Global exception handler for unhandled errors.
    Logs the error safely and returns a generic error response.
    """
    return _safe_error_response(request, exc)


# Include API routers with prefixes
app.include_router(
    upload.router,
    prefix="/api/upload",
    tags=["Audio Upload"]
)

app.include_router(
    ner.router,
    prefix="/api/ner",
    tags=["Entity Extraction"]
)

app.include_router(
    fir.router,
    prefix="/api/fir",
    tags=["FIR Generation"]
)

app.include_router(
    review.router,
    prefix="/api/review",
    tags=["Officer Review"]
)

app.include_router(
    pdf.router,
    prefix="/api/pdf",
    tags=["PDF Generation"]
)

app.include_router(
    people.router,
    prefix="/api/people",
    tags=["Case People"]
)


# Health check endpoint
@app.get("/health", tags=["System"])
async def health_check():
    """
    Health check endpoint for monitoring and load balancers.
    Returns application status and version.
    """
    return {
        "status": "healthy",
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "speech_service": "deepgram_api",
        "speech_service_configured": whisper_service.is_configured()
    }


# Root endpoint
@app.get("/", tags=["System"])
async def root():
    """Root endpoint with API information."""
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "version": settings.APP_VERSION,
        "documentation": "/docs",
        "health": "/health"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.DEBUG
    )
