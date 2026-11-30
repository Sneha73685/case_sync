"""
CaseSync - AI-Powered FIR Generation System
Main FastAPI Application Entry Point

This system supports Hindi and English language processing for
Indian law enforcement FIR (First Information Report) generation.

Pipeline: Audio Input → Whisper ASR → BERT NER → FIR Draft → Officer Review → PDF Output
"""

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import logging
import time

from core.config import settings
from core.errors import INTERNAL_ERROR_MESSAGE, describe_error_location
from core.auth import ORIGIN_REFUSED_MESSAGE, current_officer, origin_allowed
from database import (
    SchemaRevisionError, SessionLocal, schema_error_message, verify_schema_revision,
)

# Import routers
from routes import auth, cases, upload, ner, fir, review, pdf, people, fields
from services import asr
from services.case_access import require_case_access
from services.extraction.ner import pretrained_ner

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("casesync")


def _warn_if_no_active_officer() -> None:
    """Nobody can sign in until an officer exists; say so once at startup."""
    from models.models import Officer

    try:
        with SessionLocal() as db:
            active = db.query(Officer).filter(Officer.is_active.is_(True)).count()
    except Exception as exc:
        logger.warning(
            "Could not count active officers: %s at %s",
            type(exc).__name__, describe_error_location(exc)
        )
        return
    if not active:
        logger.warning(
            "No active officer exists, so nobody can sign in. Create one with "
            "`python manage_officers.py create` from backend/."
        )


def _recover_interrupted_processing() -> None:
    """
    Background processing does not survive a restart: cases left queued,
    transcribing or extracting are marked failed / interrupted, so that the
    officer sees them as failed and can retry them (services/pipeline.py).
    """
    from services.pipeline import recover_interrupted

    try:
        marked = recover_interrupted()
    except Exception as exc:
        logger.error(
            "Recovering interrupted processing failed: %s at %s",
            type(exc).__name__, describe_error_location(exc)
        )
        return
    if marked:
        logger.warning("%d case(s) left in processing were marked failed (interrupted).", marked)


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
    _warn_if_no_active_officer()
    _recover_interrupted_processing()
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
    undergraduate prototype: the output is not a legally validated FIR, and
    it must not be used with real complaint data.

    Every `/api` route except `POST /api/auth/login` requires a signed-in
    officer (session cookie). State-changing requests must come from a
    configured frontend origin. Review, approval and rejection record the
    signed-in officer, never a name sent by the browser.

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
    # The interactive documentation and the schema are served only when
    # DEBUG is true.
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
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


# Origin check for state-changing API requests (core/auth.py). Registered
# after the timing middleware, so it runs first.
@app.middleware("http")
async def refuse_foreign_origins(request: Request, call_next):
    """
    Refuse (403) a POST/PUT/PATCH/DELETE to /api whose Origin header is
    missing or not one of the configured frontend origins (CORS_ORIGINS).
    With the SameSite=Strict session cookie this protects against
    cross-site request forgery, including from other localhost ports.
    """
    if not origin_allowed(request):
        return JSONResponse(status_code=403, content={"detail": ORIGIN_REFUSED_MESSAGE})
    return await call_next(request)


# Global exception handler (fallback for errors raised outside the middleware)
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Global exception handler for unhandled errors.
    Logs the error safely and returns a generic error response.
    """
    return _safe_error_response(request, exc)


# Include API routers with prefixes.
# Authentication: login is the only API route reachable without a session.
# Every other router requires the signed-in officer (core.auth.current_officer).
app.include_router(
    auth.router,
    prefix="/api/auth",
    tags=["Authentication"]
)

REQUIRE_OFFICER = [Depends(current_officer)]
# Every case router: the signed-in officer, and for each route with a
# {case_id} only an officer of that case (services/case_access.py; any
# other officer gets 404 "Case not found", as for an unknown case).
REQUIRE_CASE_OFFICER = [Depends(current_officer), Depends(require_case_access)]

app.include_router(
    cases.router,
    prefix="/api/cases",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Case Processing"]
)

app.include_router(
    upload.router,
    prefix="/api/upload",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Audio Upload"]
)

app.include_router(
    ner.router,
    prefix="/api/ner",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Entity Extraction"]
)

app.include_router(
    fir.router,
    prefix="/api/fir",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["FIR Generation"]
)

app.include_router(
    review.router,
    prefix="/api/review",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Officer Review"]
)

app.include_router(
    pdf.router,
    prefix="/api/pdf",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["PDF Generation"]
)

app.include_router(
    people.router,
    prefix="/api/people",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Case People"]
)

app.include_router(
    fields.router,
    prefix="/api/fields",
    dependencies=REQUIRE_CASE_OFFICER,
    tags=["Field Review"]
)


# Health check endpoint
@app.get("/health", tags=["System"])
async def health_check():
    """
    Liveness: the process answers. Returns the application status and
    version and the status of the optional capabilities: speech-to-text and
    the entity model (``entity_model``: services/extraction/ner.py,
    PretrainedNER.status). Neither affects ``status``: without the entity
    model, extraction uses the rules alone. Reading the entity model status
    never loads the model and never contacts the Hub.
    """
    return {
        "status": "healthy",
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "speech_service": asr.get_asr_adapter().engine,
        "speech_service_configured": asr.get_asr_adapter().is_ready(),
        "entity_model": pretrained_ner.status(),
    }


@app.get("/health/ready", tags=["System"])
def readiness_check():
    """
    Readiness: the database answers and is at the schema revision this code
    requires (the check the server makes at startup, read-only). 200 when
    ready, 503 otherwise. Optional capabilities (speech-to-text, the entity
    model) do not affect readiness; see /health. No error text is returned:
    the reason is logged by type only.
    """
    try:
        verify_schema_revision()
    except Exception as exc:
        logger.warning("Readiness check failed: %s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"status": "not_ready", "database": "unavailable"})
    return {"status": "ready", "database": "ok"}


# Root endpoint
@app.get("/", tags=["System"])
async def root():
    """Root endpoint with API information."""
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "version": settings.APP_VERSION,
        "documentation": "/docs" if settings.DEBUG else None,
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
