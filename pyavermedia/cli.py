"""Inspect AVerMedia hardware and record V4L2 video."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np

from . import device, diagnostics, firmware, flash, v4l2rec
from .recorder import Recorder
from .stored import Stored


def _node(args):
    if args.device:
        return args.device
    node = device.select(args.port).node
    if not node:
        raise RuntimeError("No video node. Check uvcvideo and USB permissions.")
    return node


def _formats(args):
    node = _node(args)
    offered = diagnostics.parse_formats(diagnostics.list_formats(node))
    if not offered:
        raise RuntimeError(f"No capture modes found for {node}")
    return {name: sorted(sizes) for name, sizes in offered.items()}


def _doctor(args):
    node = _node(args)
    speed = diagnostics.usb_speed(Path("/sys"), str(Path(node).resolve()))
    minimum = 480 if device.portable(node) else diagnostics.USB3_MBPS
    if not speed or speed < minimum:
        raise RuntimeError(f"{node} needs {minimum} Mbit/s, negotiated {speed} Mbit/s")
    modes = _formats(args)
    size = f"{args.width}x{args.height}"
    if size not in modes.get("mjpeg", []):
        raise RuntimeError(f"{node} does not advertise {size} MJPEG")
    return {"device": node, "speed_mbps": speed, "mjpeg": size}


def _record(args):
    if args.path.exists() or v4l2rec.sidecar(args.path).exists():
        raise FileExistsError(f"{args.path} or its sidecar already exists")
    if min(args.width, args.height, args.fps) <= 0 or not 0 < args.seconds < float("inf"):
        raise ValueError("Recording dimensions, rate and duration must be positive")
    recorder = Recorder(_node(args), width=args.width, height=args.height, fps=args.fps)
    command = recorder.command(args.path, seconds=args.seconds)
    subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
    return verify(args.path)


def verify(path: Path) -> dict:
    """Check packet counts, sidecar continuity and driver flags for a completed take."""
    rows, layout = v4l2rec.read_sidecar(path)
    expected = rows.nbytes + (v4l2rec.HEADER.size if layout else 0)
    if not rows.size or v4l2rec.sidecar(path).stat().st_size != expected:
        raise ValueError("Empty or incomplete capture log")
    if np.any(rows["flags"] & v4l2rec.FLAG_ERROR):
        raise ValueError("Driver reported corrupt buffers")
    if np.any(np.diff(rows["sequence"]) % (1 << 32) != 1) or np.any(np.diff(rows["t_ns"]) <= 0):
        raise ValueError("Discontinuous sequence or non-increasing timestamps")
    stored = Stored.of(path) if layout else None
    count = int(stored.index[-1]) + 1 if stored else rows.size
    probe = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-count_packets",
        "-show_entries",
        "stream=nb_read_packets",
        "-of",
        "csv=p=0",
        "-i",
        str(path),
    ]
    packets = int(subprocess.check_output(probe))
    if packets != count:
        raise ValueError(f"Expected {count} stored frames, found {packets}")
    return {"captures": rows.size, "packets": packets, "path": str(path)}


def main(argv=None):
    """Write JSON on success and diagnostics to stderr on failure."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    device.add_commands(commands)
    flash.add_command(firmware.add_commands(commands))
    for name, run in (("formats", _formats), ("doctor", _doctor), ("record", _record)):
        cmd = commands.add_parser(name)
        target = cmd.add_mutually_exclusive_group()
        target.add_argument("--port", help="AVerMedia USB port")
        target.add_argument("--device", help="explicit V4L2 capture node")
        if name != "formats":
            cmd.add_argument("--width", type=int, default=1920)
            cmd.add_argument("--height", type=int, default=1080)
        if name == "record":
            cmd.add_argument("--fps", type=int, default=30)
            cmd.add_argument("--seconds", type=float, required=True)
            cmd.add_argument("path", type=Path)
        cmd.set_defaults(run=run)
    verify_cmd = commands.add_parser("verify")
    verify_cmd.add_argument("path", type=Path)
    verify_cmd.set_defaults(run=lambda args: verify(args.path))
    args = parser.parse_args(argv)
    try:
        print(json.dumps(args.run(args), sort_keys=True))
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        struct.error,
        ZeroDivisionError,
    ) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0
