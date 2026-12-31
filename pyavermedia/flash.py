"""Experimental GC553G2 RTD2801 main firmware transfer over UVC."""

from binascii import crc_hqx
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import time

import pyudev
from tqdm import tqdm

from . import device, usbfs
from .firmware import inspect

VERSION = "1.0.10.2"
IMAGE = "GC553G2_FW_1.0.10.2_20260601.img"
DIGEST = "196143c6bbe4c6bac446d4efb3249d74d08e5428176d235cb72cb687002f324a"
RESCUE = 0x07119594
BLOCK = 4096


@dataclass(frozen=True)
class Part:
    """One payload in DTUPIMG directory order."""

    name: bytes
    data: bytes
    capacity: int


def _parts(image):
    (count,) = struct.unpack_from("<I", image, 40)
    for i in range(count):
        name, offset, size, _, capacity, kind = struct.unpack_from("<16s5I", image, (i + 1) * 128)
        data = image[offset : offset + size]
        if kind not in (0xFF00, 0xFF22) or len(data) != size or not 0 < size <= capacity:
            raise ValueError("Invalid firmware directory")
        yield Part(name.rstrip(b"\x00"), data, capacity)


def _validate(image):
    if sha256(image).hexdigest() != DIGEST:
        raise ValueError("Expected the original GC553G2 1.0.10.2 main image")
    parts = list(_parts(image))
    files = {item.name: item.data for item in parts}
    ids = struct.unpack_from("<H14xH", files[b"USB_INFO"], 2)
    if ids != (device.VID, device.PID) or files[b"CUSTOMER_VER"].partition(b"\0")[0] != VERSION.encode():
        raise ValueError("Image identity mismatch")
    return parts


def _crc(data):
    return data + struct.pack("<H", crc_hqx(data, 0))


def _command(opcode, extra=b""):
    body = struct.pack("<8sH6x112s", b"upgrade", opcode, extra)
    return struct.pack("<HB5x", 0x8005, 1) + _crc(body)


def _packets(image, parts):
    yield struct.pack("<HB5x", 0x8005, 1) + _crc(b"enter_rescue".ljust(128, b"\0"))
    (end,) = struct.unpack_from("<I", image, 112)
    yield _command(0xEE05, sha256(image[end + 256 : end + 512]).digest())
    for part in parts:
        if part.name == b"fw":
            yield _command(0xEE01)
        else:
            info = struct.pack(
                "<16sII32s6x", part.name, len(part.data), part.capacity, sha256(part.data).digest()
            )
            yield _command(0xEE03, _crc(info))
        for offset in range(0, len(part.data), BLOCK):
            chunk = part.data[offset : offset + BLOCK]
            yield _command(0xEE00, _crc(struct.pack("<HHI2x", len(chunk), crc_hqx(chunk, 0), offset)))
            yield struct.pack("<B7x", 3) + _crc(chunk.ljust(BLOCK, b"\0"))
        yield _command(0xEE02 if part.name == b"fw" else 0xEE04)
    yield _command(0xEE06)


def _ack(mailbox, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reply = mailbox.receive()
        if reply:
            if reply[0] != 6:
                raise OSError(f"Loader rejected packet: {reply.hex()}")
            return
        time.sleep(0.01)
    raise TimeoutError("No acknowledgement from GC553G2 loader")


def _write(mailbox, packets):
    for index, packet in enumerate(tqdm(packets, unit="packet", desc="GC553G2 firmware")):
        mailbox.send(packet)
        if index != len(packets) - 1:
            _ack(mailbox, 2 if index == 0 else 5)


def _image(path: Path):
    if path.suffix.lower() == ".img":
        return path.read_bytes()

    package = inspect(path)
    if not package.filename.endswith(".exe"):
        raise ValueError("Supply the pinned self-extracting .exe or the main .img")
    extractor = shutil.which("7zz") or shutil.which("7z")
    if not extractor:
        raise RuntimeError("Install 7zip to extract the vendor package")
    return subprocess.check_output([extractor, "x", "-so", str(path.resolve()), f"FW/{IMAGE}"], timeout=60)


def _returned(monitor, card):
    deadline = time.monotonic() + 60
    while (remaining := deadline - time.monotonic()) > 0:
        event = monitor.poll(timeout=remaining)
        if event is None:
            break
        if event.action == "add" and event.sys_name == card.port:
            current = device.select(card.port)
            if current.serial != card.serial:
                raise RuntimeError("Different USB serial after reboot")
            with device.control(current, detach=True) as ctl:
                version = ctl.firmware()
            if version != VERSION:
                raise RuntimeError(f"Unexpected firmware after reboot: {version}")
            return version
    raise TimeoutError(
        "Reboot requested but card did not re-enumerate. Check firmware status before retrying."
    )


def reflash(path: Path, *, port=None, serial=None, detach=False, write=False):
    """Build and check every packet offline. Writing requires a port and matching serial."""
    image = _image(path)
    parts = _validate(image)
    packets = list(_packets(image, parts))
    result = {"target": VERSION, "image_sha256": DIGEST, "parts": len(parts), "packets": len(packets)}
    if not write:
        return {**result, "state": "dry-run"}
    if not (port and serial and detach):
        raise ValueError("Writing requires --port, --serial, --detach and --write")
    card = device.select(port)
    card.require_ultra()
    if serial != card.serial or card.speed_mbps < 5000:
        raise ValueError("Check GC553G2 serial number and USB 3 link")
    with usbfs.exclusive(card) as mailbox:
        ctl = device.Controller(mailbox)
        current = ctl.firmware()
        if current not in ("1.0.10.0", VERSION) or ctl.rescue_version() != RESCUE:
            raise ValueError("Unsupported firmware or rescue loader. Use the full vendor updater.")
        monitor = pyudev.Monitor.from_netlink(pyudev.Context())
        monitor.filter_by("usb", device_type="usb_device")
        monitor.start()
        _write(mailbox, packets)
    installed = _returned(monitor, card)
    return {
        **result,
        "serial": serial,
        "previous": current,
        "state": "version-verified",
        "installed": installed,
    }


def add_command(commands):
    """Register the opt-in reflash command."""

    flash = commands.add_parser("reflash", help="experimental main firmware transfer (default dry run)")
    flash.add_argument("path", type=Path)
    flash.add_argument("--port")
    flash.add_argument("--serial")
    flash.add_argument("--detach", action="store_true")
    flash.add_argument("--write", action="store_true", help="write the main image and reboot the card")
    flash.set_defaults(
        run=lambda a: reflash(a.path, port=a.port, serial=a.serial, detach=a.detach, write=a.write)
    )
