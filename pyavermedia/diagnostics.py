"""USB link and V4L2 mode diagnostics."""

import re
import subprocess
from pathlib import Path

from .recorder import require_ffmpeg

#: SuperSpeed, below which the card offers only SD uncompressed modes.
USB3_MBPS = 5000
V4L2_FORMAT = re.compile(r"(?:Compressed|Raw)\s*:\s*(\S+)\s*:.* : ([\dx ]+)$")


def list_formats(node: str, *, ffmpeg: str = "ffmpeg") -> str:
    """What ffmpeg's v4l2 demuxer says the card offers; it reports on stderr."""
    argv = [require_ffmpeg(ffmpeg), "-hide_banner", "-f", "v4l2", "-list_formats", "all", "-i", node]
    return subprocess.run(argv, check=False, capture_output=True, text=True).stderr


def parse_formats(listing: str) -> dict[str, set[str]]:
    """Frame sizes the card offers per pixel format, from a ``-list_formats`` listing."""
    offered: dict[str, set[str]] = {}
    for match in map(V4L2_FORMAT.search, listing.splitlines()):
        if match:
            offered.setdefault(match[1], set()).update(match[2].split())
    return offered


def usb_speed(sysfs: Path, node: str) -> int | None:
    """Link speed in Mbit/s of the USB device carrying a video node's function.

    The nearest ``speed`` above the interface is the video function's own; a hub
    built into the card for its other functions sits further up and is not read.
    """
    path = (sysfs / "class/video4linux" / Path(node).name / "device").resolve()
    for parent in (path, *path.parents):
        speed = parent / "speed"
        if speed.is_file():
            return int(float(speed.read_text().strip()))
    return None
