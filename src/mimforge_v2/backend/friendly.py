"""User-facing error messages.

Every failure that reaches the screen goes through friendly_error():
a plain sentence naming the problem and the next step. Raw exception
text (class names, tracebacks, file paths, HTTP bodies) never reaches
the user; the detailed error is written to the run log instead
(backend/runlog.py) for diagnosis.
"""
from __future__ import annotations

from .frames import VIDEO_EMPTY_MSG, VIDEO_OPEN_MSG  # noqa: F401  (re-exported)

OFFLINE_MSG = ("You're offline — analysis needs internet; your projects, "
               "simulations and exports still work.")
SESSION_EXPIRED_MSG = "Your session expired — sign in again to continue."
SIGN_IN_FIRST_MSG = "Sign in first — analysis and building run on Mimforge's online stations."
STATION_BUSY_MSG = ("The online station is having trouble right now. "
                    "Wait a moment and try again — your project is saved.")
STATION_FAIL_MSG = ("The online station couldn't finish that step. "
                    "Try again in a moment — your project is saved.")
EXPORT_FAIL_MSG = ("Mimforge couldn't write the export files. Check that "
                   "the drive isn't full, then try exporting again.")
ANALYSIS_FAIL_MSG = ("Analysis hit a problem and couldn't finish. Your "
                     "project is saved — try analysing again.")
BUILD_FAIL_MSG = ("The build hit a problem and couldn't finish. Your "
                  "approved steps are saved — try building again.")
GENERIC_MSG = "Something went wrong. Your work is saved — try again."

_CONTEXT_FALLBACK = {
    "video": VIDEO_OPEN_MSG,
    "analysis": ANALYSIS_FAIL_MSG,
    "build": BUILD_FAIL_MSG,
    "export": EXPORT_FAIL_MSG,
    "auth": "Sign-in hit a problem. Check your connection and try again.",
    "station": STATION_FAIL_MSG,
    "generic": GENERIC_MSG,
}


def friendly_error(exc, context="generic") -> str:
    """Map an exception to a user-facing sentence. Never includes the
    exception class name, its raw text, or any path/HTTP detail."""
    # Local imports: avoid a cycle (auth/stations/frames don't import us).
    from .auth import (AuthNetworkError, InvalidCredentialsError,
                       NotSignedInError, SessionExpiredError)
    from .frames import VideoError
    from .stations import StationError

    if isinstance(exc, VideoError):
        return exc.friendly
    if isinstance(exc, SessionExpiredError):
        return SESSION_EXPIRED_MSG
    if isinstance(exc, NotSignedInError):
        return SIGN_IN_FIRST_MSG
    if isinstance(exc, InvalidCredentialsError):
        return exc.friendly
    if isinstance(exc, AuthNetworkError):
        if context == "auth":
            return ("Mimforge couldn't reach the sign-in service. Check "
                    "your internet connection and try again.")
        return OFFLINE_MSG
    if isinstance(exc, StationError):
        if exc.status == 0:
            return OFFLINE_MSG
        if exc.status == 401:
            return SESSION_EXPIRED_MSG
        if exc.status >= 500:
            return STATION_BUSY_MSG
        return STATION_FAIL_MSG
    if isinstance(exc, FileNotFoundError):
        if context in ("video", "analysis"):
            return VIDEO_OPEN_MSG
        if context == "export":
            return EXPORT_FAIL_MSG
        return _CONTEXT_FALLBACK.get(context, GENERIC_MSG)
    if isinstance(exc, OSError):
        if context == "export":
            return EXPORT_FAIL_MSG
        if context in ("video", "analysis"):
            return VIDEO_OPEN_MSG
        return _CONTEXT_FALLBACK.get(context, GENERIC_MSG)
    if isinstance(exc, ValueError) and "Approve at least one step" in str(exc):
        return "Approve at least one step first, then build the robot."
    return _CONTEXT_FALLBACK.get(context, GENERIC_MSG)
