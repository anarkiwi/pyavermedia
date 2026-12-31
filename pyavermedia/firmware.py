"""Inventory and verify AVerMedia's official updater packages."""

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

from tqdm import tqdm

from . import device

BASE = "https://s3.us-west-2.amazonaws.com/storage.avermedia.com/web_release_www/GC553G2/"


@dataclass(frozen=True)
class Updater:
    """An exact vendor distribution identified by its whole-file digest."""

    filename: str
    version: str
    sha256: str
    model: str = "GC553G2"
    image_sha256: str | None = None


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
    Updater(
        "GC510_3.0.0.15_20180518.zip",
        "3.0.0.15",
        "f4047c44445c1d5d05e09916c69be64e13f47eb678fb471aeb1e03a0bb086787",
        "GC510",
        "20aea282d33d72adb38473449fb62478cf7ca211b6f89679e937664470740864",
    ),
    Updater(
        "GC510_3.0.0.16_ISP_18103109_beta.zip",
        "3.0.0.16",
        "b017a67e3051debc8fc07121f032f2842fc0a5baecd82479f78cc0b63c3f586c",
        "GC510",
        "63e398ca7dbdf5d40ea755e126a2304b1b36b8ce08bce8f7b9c1ec6a2fb9b886",
    ),
)
PORTABLE_BASE = "https://storage.avermedia.com/web_release_www/GC510/"
IMAGE = "update/LGP2.bin"


def inspect(path: Path) -> Updater:
    """Recognize a known package by content even after a rename."""
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    for package in PACKAGES:
        if package.sha256 == digest:
            return package
    raise ValueError(f"Unrecognized AVerMedia updater SHA-256 {digest}")


def fetch(filename: str, directory: Path) -> Path:
    """Download one pinned updater and publish it locally without replacing existing data."""
    package = next((item for item in PACKAGES if item.filename == filename), None)
    if package is None:
        raise ValueError("Unknown updater")
    destination = directory / filename
    with NamedTemporaryFile(dir=directory) as tmp:
        base = PORTABLE_BASE if package.model == "GC510" else BASE
        with urlopen(base + filename, timeout=30) as source:
            with tqdm.wrapattr(tmp, "write", total=source.length, desc=filename) as output:
                while chunk := source.read(1 << 20):
                    output.write(chunk)
        tmp.flush()
        if inspect(Path(tmp.name)) != package:
            raise ValueError("Wrong updater package")
        os.link(tmp.name, destination)
    return destination


def verify_sd(directory: Path) -> dict:
    """Identify a staged GC510 image by reading the complete file."""
    path = directory / IMAGE
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular update/LGP2.bin")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    for package in PACKAGES:
        if package.model == "GC510" and package.image_sha256 == digest:
            return {"path": str(path), "staged_version": package.version, "sha256": digest}
    raise ValueError("Unrecognized GC510 image")


def stage_sd(archive: Path, directory: Path) -> dict:
    """Create a new GC510 update directory and verify the staged bytes."""
    package = inspect(archive)
    if package.model != "GC510":
        raise ValueError("Expected a GC510 updater")
    with ZipFile(archive) as source:
        data = source.read(IMAGE)
    if hashlib.sha256(data).hexdigest() != package.image_sha256:
        raise ValueError("GC510 image checksum mismatch")
    target = directory / IMAGE
    if any(item.name.casefold() == "update" for item in directory.iterdir()):
        raise FileExistsError("Remove or archive the previous update directory first")
    target.parent.mkdir()
    pending = target.with_suffix(".tmp")
    with pending.open("xb") as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    pending.rename(target)
    result = verify_sd(directory)
    if result["sha256"] != package.image_sha256:
        raise ValueError("Staged firmware differs from selected image")
    return result


def _status(args):
    card = device.select(args.port)
    if card.product_id == device.PORTABLE:
        if args.expect:
            raise ValueError("GC510 installed version cannot be verified over UVC")
        return {
            "port": card.port,
            "model": "GC510",
            "serial": card.serial,
            "firmware": None,
            "update_method": "microSD",
        }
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
    stage = commands.add_parser(
        "stage-gc510", help="create update/LGP2.bin in a fresh folder or microSD root"
    )
    stage.add_argument("archive", type=Path)
    stage.add_argument("directory", type=Path)
    stage.set_defaults(run=lambda args: stage_sd(args.archive, args.directory))
    verify = commands.add_parser("verify-gc510", help="check a staged image, not installed firmware")
    verify.add_argument("directory", type=Path)
    verify.set_defaults(run=lambda args: verify_sd(args.directory))
    return commands
