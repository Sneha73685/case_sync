"""
Internal Error Handling
One place for how unexpected failures are logged and reported to clients.

Rules:
- Exception messages are never returned to clients and never logged: they can
  contain complaint text, SQL values, file paths, upstream API responses or
  credentials. This holds in every mode, including DEBUG.
- What is logged is diagnostic but value-free: the exception type and where
  in the code it was raised (file:line in function).
- Each failure is logged exactly once, by whoever converts it to a response.
"""

import logging
import os
import traceback

from fastapi import HTTPException

INTERNAL_ERROR_MESSAGE = "An internal server error occurred."


def describe_error_location(exc: BaseException, max_frames: int = 8) -> str:
    """Where an exception was raised, innermost first. No messages, no values."""
    frames = traceback.extract_tb(exc.__traceback__)[-max_frames:]
    return " <- ".join(
        f"{os.path.basename(frame.filename)}:{frame.lineno} in {frame.name}"
        for frame in reversed(frames)
    ) or "unknown location"


def internal_error(logger: logging.Logger, operation: str, exc: BaseException) -> HTTPException:
    """
    Log an unexpected failure safely and build the generic HTTP 500 for it.

    Usage (after any rollback/cleanup):
        except Exception as e:
            raise internal_error(logger, "FIR generation", e)

    The client receives only "<operation> failed due to an internal error."
    """
    logger.error(
        "%s failed: %s at %s",
        operation, type(exc).__name__, describe_error_location(exc)
    )
    return HTTPException(
        status_code=500,
        detail=f"{operation} failed due to an internal error."
    )
