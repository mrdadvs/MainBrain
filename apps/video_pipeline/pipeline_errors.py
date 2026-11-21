"""Stage-labelled failure records for the video pipeline.

Failures are stored in the existing ProcessingJobItem.error_message and
current_stage columns, so diagnostics survive worker restarts without schema
changes.
"""
import os
import re
from datetime import datetime, timezone

from sqlalchemy.engine import make_url

MAX_ERROR_LENGTH = 500
_MIN_LITERAL_SECRET_LENGTH = 6

_URL_CREDENTIALS = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^:/\s@]+:)[^@\s]+(@)")
_SECRET_PAIR = re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)(\s*[=:]\s*)\S+")


class PipelineStageError(Exception):
    def __init__(self, stage: str, cause: BaseException):
        super().__init__(f"{stage} failed: {cause}")
        self.stage = stage
        self.cause = cause
        self.failed_at = datetime.now(timezone.utc)


def run_stage(stage: str, func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except PipelineStageError:
        raise
    except Exception as exc:
        raise PipelineStageError(stage, exc) from exc


def failure_stage(exc: BaseException) -> str:
    return exc.stage if isinstance(exc, PipelineStageError) else "unknown"


def redact(text: str, db_url: str | None = None) -> str:
    db_url = db_url if db_url is not None else os.getenv("MB_DB_URL")
    if db_url:
        try:
            password = make_url(db_url).password
        except Exception:
            password = None
        if password and len(password) >= _MIN_LITERAL_SECRET_LENGTH:
            text = text.replace(password, "***")
    text = _URL_CREDENTIALS.sub(r"\1***\2", text)
    return _SECRET_PAIR.sub(r"\1\2***", text)


def format_failure(exc: BaseException) -> str:
    """Return 'stage=<name> at=<UTC> <ExceptionType>: <message>', capped at MAX_ERROR_LENGTH."""
    if isinstance(exc, PipelineStageError):
        cause, failed_at = exc.cause, exc.failed_at
    else:
        cause, failed_at = exc, datetime.now(timezone.utc)

    prefix = (
        f"stage={failure_stage(exc)} "
        f"at={failed_at.strftime('%Y-%m-%dT%H:%M:%SZ')} "
        f"{type(cause).__name__}"
    )
    message = " ".join(redact(str(cause)).split())
    if not message:
        return prefix[:MAX_ERROR_LENGTH]

    room = MAX_ERROR_LENGTH - len(prefix) - len(": ")
    if len(message) > room:
        message = message[: max(room - 3, 0)] + "..."
    return f"{prefix}: {message}"[:MAX_ERROR_LENGTH]
