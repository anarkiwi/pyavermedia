"""Inventory and verify AVerMedia's official GC553G2 updater packages."""

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from tqdm import tqdm

from . import device

BASE = "https://s3.us-west-2.amazonaws.com/storage.avermedia.com/web_release_www/GC553G2/"


@dataclass(frozen=True)
class Updater:
    """An exact vendor distribution identified by its whole-file digest."""

    filename: str
    version: str
    sha256: str


PACKAGES = (
    Updater(
        "GC553G2FWUpdateTool_1.0.10.2.zip",
        "1.0.10.2",
        "565a56e93b98ec8a7b578887d59afbfac030ad12a1972a00f0e3286a17aecb7d",
    ),
    Updater(
        "GC553G2FwUpdateTool_1.0.10.2.exe",
        "1.0.10.2",
        "60674d151ac947c317a77f7436735eebb5ef60e13d8e01eefdd1a131269af30d",
    ),
)


def inspect(path: Path) -> Updater:
    """Recognize a known package by content even after a rename."""
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    for package in PACKAGES:
        if package.sha256 == digest:
            return package
    raise ValueError(f"Unrecognized GC553G2 updater SHA-256 {digest}")


def fetch(filename: str, directory: Path) -> Path:
    """Download one pinned updater and publish it locally without replacing existing data."""
    package = next((item for item in PACKAGES if item.filename == filename), None)
    if package is None:
        raise ValueError("Unknown updater")
    destination = directory / filename
    with NamedTemporaryFile(dir=directory) as tmp:
        with urlopen(BASE + filename, timeout=30) as source:
            with tqdm.wrapattr(tmp, "write", total=source.length, desc=filename) as output:
                while chunk := source.read(1 << 20):
                    output.write(chunk)
        tmp.flush()
        if inspect(Path(tmp.name)) != package:
            raise ValueError("Wrong updater package")
        os.link(tmp.name, destination)
    return destination


def _status(args):
    card = device.select(args.port)
    with device.control(card, detach=args.detach) as ctl:
        version = ctl.firmware()
    if args.expect and version != args.expect:
        raise ValueError(f"Expected firmware {args.expect}, found {version}")
    return {
        "port": card.port,
        "serial": card.serial,
        "firmware": version,
        "edid_write_supported": version == device.WRITE_FIRMWARE,
    }


def add_commands(subparsers):
    """Register firmware inventory and offline verification."""
    commands = subparsers.add_parser("firmware").add_subparsers(required=True)
    status = commands.add_parser("status")
    status.add_argument("--port")
    status.add_argument("--detach", action="store_true", help="interrupts capture")
    status.add_argument("--expect", help="fail on a different installed version")
    status.set_defaults(run=_status)
    commands.add_parser("list").set_defaults(run=lambda _: [asdict(item) for item in PACKAGES])
    check = commands.add_parser("inspect")
    check.add_argument("path", type=Path)
    check.set_defaults(run=lambda args: asdict(inspect(args.path)))
    download = commands.add_parser("fetch")
    download.add_argument("filename", choices=[item.filename for item in PACKAGES])
    download.add_argument("--directory", type=Path, default=Path.cwd())
    download.set_defaults(run=lambda args: {"path": str(fetch(args.filename, args.directory))})
    return commands
