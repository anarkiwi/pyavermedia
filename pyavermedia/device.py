"""Linux AVerMedia discovery and USB control. Protocol adapted from Accola (LICENSE.accola88)."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import struct
import time
from typing import Iterator

from tqdm import tqdm
import usb.core
import usb.util

VID = 0x07CA
PID = 0x2553
PORTABLE = 0x1510
MODELS = {PID: "Live Gamer Ultra 2.1", PORTABLE: "Live Gamer Portable 2"}
EDID_MODES = {"internal": 0, "copy": 1, "merge": 4}
WRITE_FIRMWARE = "1.0.10.2"
SYS_USB = Path("/sys/bus/usb/devices")
EDID_HEADER = bytes.fromhex("00 ff ff ff ff ff ff 00")


@dataclass(frozen=True)
class Device:
    """Identity of one enumeration of a supported card."""

    port: str
    bus: int
    address: int
    speed_mbps: int
    serial: str | None
    node: str | None
    product_id: int = PID

    def require_ultra(self):
        """Reject incompatible hardware before claiming any interface."""
        if self.product_id != PID:
            raise RuntimeError("Vendor controls and firmware writes require a GC553G2")


def devices() -> list[Device]:
    """Discover USB cards without opening the video or control interfaces."""
    found = []
    for path in sorted(SYS_USB.glob("*-*")):
        try:
            if (
                int((path / "idVendor").read_text(), 16) != VID
                or (product := int((path / "idProduct").read_text(), 16)) not in MODELS
            ):
                continue
            nodes = sorted(path.glob("*/video4linux/video*"))
            video = next((f"/dev/{n.name}" for n in nodes if (n / "index").read_text().strip() == "0"), None)
            serial = path / "serial"
            found.append(
                Device(
                    path.name,
                    int((path / "busnum").read_text()),
                    int((path / "devnum").read_text()),
                    int((path / "speed").read_text()),
                    serial.read_text().strip() if serial.exists() else None,
                    video,
                    product,
                )
            )
        except FileNotFoundError:
            continue
    return found


def select(port: str | None = None) -> Device:
    """Resolve a unique capture card by USB port."""
    cards = [card for card in devices() if port is None or card.port == port]
    if len(cards) != 1:
        raise RuntimeError(
            f"Expected one AVerMedia card, found {len(cards)}. Check devices and select --port."
        )
    return cards[0]


def portable(node: str | int) -> bool:
    """Identify a Portable 2 by capture node, index or persistent symlink."""
    path = f"/dev/video{node}" if isinstance(node, int) else str(Path(node).resolve())
    return any(card.node == path and card.product_id == PORTABLE for card in devices())


def _restore(handle, bound):
    for interface in bound:
        if not handle.is_kernel_driver_active(interface):
            handle.attach_kernel_driver(interface)


@contextmanager
def control(card: Device, *, detach: bool = False) -> Iterator[Controller]:
    """Claim USB video control exclusively. Opting into detach interrupts video."""
    card.require_ultra()
    handle = usb.core.find(idVendor=VID, idProduct=PID, bus=card.bus, address=card.address)
    if handle is None:
        raise RuntimeError("GC553G2 disappeared. Rediscover the device.")
    with ExitStack() as stack:
        stack.callback(usb.util.dispose_resources, handle)
        if card.serial and handle.serial_number != card.serial:
            raise RuntimeError("GC553G2 serial changed. Rediscover the device.")
        bound = [i for i in (0, 1) if handle.is_kernel_driver_active(i)]
        if bound:
            if not detach:
                raise RuntimeError("Close all capture applications and use --detach to release uvcvideo.")
            stack.callback(_restore, handle, bound)
            handle.detach_kernel_driver(0)
        usb.util.claim_interface(handle, 0)
        stack.callback(usb.util.release_interface, handle, 0)
        yield Controller(handle)


def _decode(raw: bytes) -> bytes:
    if len(raw) < 3 or raw[0] != 0xA1 or sum(raw) & 255:
        raise RuntimeError("Invalid AT response header or checksum")
    if raw[1] & 0x80:
        size = ((raw[1] & 127) << 8) | raw[2]
        if len(raw) < 5 or raw[3] or size != len(raw) - 4:
            raise RuntimeError("Invalid extended AT response")
    elif raw[1] != len(raw) - 3 or (raw[1] and (len(raw) < 5 or raw[2:4] != b"\0\0")):
        raise RuntimeError("Invalid short AT response")
    return raw[4:-1]


class Controller:
    """GC553G2 command mailbox, valid inside control()."""

    def __init__(self, handle):
        self._handle = handle

    def _read(self, selector: int, query: int, size: int) -> bytes:
        data = self._handle.ctrl_transfer(0xA1, query, selector << 8, 4 << 8, size, timeout=1000)
        if len(data) != size:
            raise RuntimeError("Short USB control read")
        return bytes(data)

    def _command(self, command: int, data: bytes = b"", *, minimum: int = 1) -> bytes:
        body = struct.pack("<BB2xI", 0xA1, 6 + len(data), command) + data
        packet = body + bytes([-sum(body) & 255])
        for selector, payload in ((2, len(packet).to_bytes(2, "little")), (1, packet)):
            sent = self._handle.ctrl_transfer(0x21, 1, selector << 8, 4 << 8, payload, timeout=1000)
            if sent != len(payload):
                raise RuntimeError("Short USB control write")
        time.sleep(0.05)  # AT mailbox turnaround
        for selector in (2, 1):
            size = int.from_bytes(self._read(selector, 0x85, 2), "little")
            reply = self._read(selector, 0x81, size)
        result = _decode(reply)
        if len(result) < minimum:
            raise RuntimeError(f"Short response to AT {command:#04x}")
        return result

    def firmware(self) -> str:
        """Read the installed firmware version."""
        return self._command(0x77).partition(b"\0")[0].decode("ascii")

    def rescue_version(self) -> int:
        """Realtek rescue loader version reported by the running application."""
        return int.from_bytes(self._command(0x78, minimum=4)[:4], "little")

    def hdmi(self) -> dict:
        """Read receiver lock, timing and HDR detection. Refresh is in hundredths of Hz."""
        stable = int.from_bytes(self._command(0x38, minimum=4)[:4], "little") == 1
        if not stable:
            return {"stable": False}
        data = self._command(0x37, minimum=40)
        interlaced = bool(data[0] & 1)
        height, width, rate = struct.unpack_from("<HH4xH", data, 6)
        if not (width and height and rate):
            raise RuntimeError("Invalid HDMI timing")
        return {
            "stable": True,
            "width": width,
            "height": height * (1 + interlaced),
            "refresh_centihz": rate,
            "interlaced": interlaced,
            "hdr_detected": bool(data[18] & 16),
        }

    def edid_mode(self) -> str:
        """Read the active EDID source."""
        code = self._command(0x4E)[0]
        for mode, value in EDID_MODES.items():
            if code == value:
                return mode
        raise RuntimeError(f"Unknown EDID mode {code}")

    def set_edid_mode(self, mode: str) -> str:
        """Select and verify an EDID source on supported firmware."""
        if mode not in EDID_MODES:
            raise ValueError(f"Unknown EDID mode {mode}")
        if self.firmware() != WRITE_FIRMWARE:
            raise RuntimeError(f"EDID changes require firmware {WRITE_FIRMWARE}")
        data = EDID_MODES[mode].to_bytes(4, "little")
        if self._command(0x4D, data, minimum=0) not in (b"", data) or self.edid_mode() != mode:
            raise RuntimeError("EDID mode change was not verified")
        return mode

    def edid_backup(self) -> dict:
        """Save all seven EDID banks and validate the active preset."""
        firmware = self.firmware()
        preset = self._command(0x56)[0]
        if preset >= 7:
            raise RuntimeError("Unknown EDID preset")
        blocks = [
            self._command(0x54, struct.pack("<HH", offset, 128), minimum=128)[:128]
            for offset in tqdm(range(0, 7 * 512, 128), unit="block", desc="Reading EDID")
        ]
        active = blocks[preset * 4 : preset * 4 + 4]
        count = active[0][126] + 1
        if not active[0].startswith(EDID_HEADER) or count > 4 or any(sum(b) & 255 for b in active[:count]):
            raise RuntimeError("Invalid active EDID header, block count or checksum")
        data = b"".join(blocks)
        return {
            "firmware": firmware,
            "hdmi_preset_code": preset,
            "edid_storage_bytes": len(data),
            "edid_storage_hex": data.hex(),
            "edid_storage_sha256": hashlib.sha256(data).hexdigest(),
        }


def _run(args):
    card = select(args.port)
    with control(card, detach=args.detach) as ctl:
        return {**asdict(card), **args.query(ctl, args)}


def add_commands(subparsers):
    """Register discovery and opt-in USB control commands."""
    subparsers.add_parser("devices", help="list supported capture cards").set_defaults(
        run=lambda _: [{"model": MODELS[card.product_id], **asdict(card)} for card in devices()]
    )

    def command(parser, query):
        parser.add_argument("--port", help="USB port, e.g. 2-1")
        parser.add_argument(
            "--detach", action="store_true", help="temporarily unbind uvcvideo (interrupts capture)"
        )
        parser.set_defaults(run=_run, query=query)
        return parser

    command(
        subparsers.add_parser("status", help="read firmware and EDID mode"),
        lambda ctl, _: {"firmware": ctl.firmware(), "edid_mode": ctl.edid_mode()},
    )
    hdmi = subparsers.add_parser("hdmi").add_subparsers(required=True)
    command(hdmi.add_parser("status"), lambda ctl, _: {"hdmi_input": ctl.hdmi()})
    edid = subparsers.add_parser("edid").add_subparsers(required=True)
    command(edid.add_parser("backup"), lambda ctl, _: ctl.edid_backup())
    command(
        edid.add_parser("mode"),
        lambda ctl, args: {"edid_mode": ctl.set_edid_mode(args.mode) if args.mode else ctl.edid_mode()},
    ).add_argument("mode", nargs="?", choices=EDID_MODES)
