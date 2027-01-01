"""Compatibility exports for pyvidcapturectl.recorder."""

from pyvidcapturectl.recorder import (
    MJPEG,
    RAW_422,
    FFV1,
    PR_SET_PDEATHSIG,
    RecorderError,
    require_ffmpeg,
    die_with_parent,
    Recorder,
    read_log,
)

__all__ = [
    "MJPEG",
    "RAW_422",
    "FFV1",
    "PR_SET_PDEATHSIG",
    "RecorderError",
    "require_ffmpeg",
    "die_with_parent",
    "Recorder",
    "read_log",
]
