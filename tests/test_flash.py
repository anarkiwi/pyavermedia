"""Firmware transfer contract with synthetic partitions and a mock Linux USB endpoint."""

import ctypes as ct
from contextlib import nullcontext
from hashlib import sha256
import struct
from unittest.mock import Mock, mock_open

import pytest

from pyavermedia import device, flash, usbfs


@pytest.fixture(name="image")
def image_fixture(tmp_path, monkeypatch):
    """A signed-layout test fixture with a short final block and realistic ID tables."""
    items = [
        (b"fw", b"A" * 4097),
        (b"USB_INFO", struct.pack("<2xH14xH", 0x07CA, 0x2553)),
        (b"CUSTOMER_VER", b"1.0.10.2\0"),
    ]
    blob = bytearray(512)
    struct.pack_into("<I", blob, 40, len(items))
    for index, (name, data) in enumerate(items, 1):
        struct.pack_into(
            "<16s5I", blob, index * 128, name, len(blob), len(data), 0, 8192, 0xFF00 if index == 1 else 0xFF22
        )
        blob.extend(data)
    struct.pack_into("<I", blob, 112, len(blob))
    blob.extend(b"S" * 256 + b"K" * 256)
    monkeypatch.setattr(flash, "DIGEST", sha256(blob).hexdigest())
    path = tmp_path / "main.img"
    path.write_bytes(blob)
    return path


def test_dry_run_and_identity(image, monkeypatch):
    """No USB or detach during planning or a failed identity check."""
    select = Mock(return_value=device.Device("2-1", 2, 3, 5000, "test", "/dev/video2"))
    monkeypatch.setattr(device, "select", select)
    assert flash.reflash(image)["state"] == "dry-run"
    with pytest.raises(ValueError, match="--port"):
        flash.reflash(image, write=True)
    select.assert_not_called()
    with pytest.raises(ValueError, match="serial number"):
        flash.reflash(image, port="2-1", serial="another", detach=True, write=True)
    image.write_bytes(image.read_bytes()[:-1])
    with pytest.raises(ValueError, match="original"):
        flash.reflash(image)


def test_loader(image, monkeypatch):
    """Check loader ordering, variable-size CRC scope, file metadata and the final reboot."""
    card = device.Device("2-1", 2, 3, 5000, "test", "/dev/video2")
    mailbox = Mock()
    mailbox.receive.return_value = b"\x06"
    monkeypatch.setattr(device, "select", lambda _: card)
    monkeypatch.setattr(usbfs, "exclusive", lambda _: nullcontext(mailbox))
    monkeypatch.setattr(device.Controller, "firmware", lambda _: "1.0.10.2")
    monkeypatch.setattr(device.Controller, "rescue_version", lambda _: 0x07119594)
    monitor = Mock()
    monitor.poll.side_effect = [
        Mock(action="remove", sys_name=card.port),
        Mock(action="add", sys_name=card.port),
    ]
    monkeypatch.setattr(flash.pyudev.Monitor, "from_netlink", lambda _: monitor)
    monkeypatch.setattr(flash.pyudev, "Context", Mock())
    monkeypatch.setattr(device, "control", lambda *a, **kw: nullcontext(device.Controller(mailbox)))
    result = flash.reflash(image, port="2-1", serial="test", detach=True, write=True)
    assert result["state"] == "version-verified"
    frames = [c.args[0] for c in mailbox.send.call_args_list]
    assert mailbox.receive.call_count == len(frames) - 1
    assert frames[0][:20] == bytes.fromhex("0580010000000000") + b"enter_rescue"
    assert frames[1][24:56] == sha256(b"K" * 256).digest()
    assert [p[16:18].hex() for p in frames[1:] if len(p) == 138] == [
        "05ee",
        "01ee",
        "00ee",
        "00ee",
        "02ee",
        "03ee",
        "00ee",
        "04ee",
        "03ee",
        "00ee",
        "04ee",
        "06ee",
    ]
    assert frames[5][24:32] == bytes.fromhex("0100e55800100000")
    assert frames[6][8:-2] == b"A" + bytes(4095)
    assert frames[8][24:32] == b"USB_INFO"
    assert struct.unpack_from("<II", frames[8], 40) == (20, 8192)
    assert frames[8][48:80] == sha256(frames[10][8:28]).digest()
    monkeypatch.setattr(device.Controller, "rescue_version", lambda _: 0)
    with pytest.raises(ValueError, match="rescue"):
        flash.reflash(image, port="2-1", serial="test", detach=True, write=True)


def test_rejected():
    # pylint: disable=protected-access
    """A device error prevents later writes and reboot."""
    mailbox = Mock()
    mailbox.receive.side_effect = [b"", b"\x15\x03\x00"]
    with pytest.raises(OSError, match="150300"):
        flash._write(mailbox, [b"one", b"two"])
    mailbox.send.assert_called_once_with(b"one")


def test_usbfs(monkeypatch):
    """Inspect control setup packets at the Linux ABI boundary."""
    # pylint: disable=protected-access
    writes = []
    submitted = []

    def submit(fd, command, address):
        assert fd == 42 and command == usbfs.SUBMIT
        urb = usbfs.raw.usbdevfs_urb.from_address(address)
        submitted.append(address)
        assert urb.type == 2
        writes.append(ct.string_at(urb.buffer, urb.buffer_length))
        urb.actual_length = urb.buffer_length - 8

    def ioctl(fd, command, transfer):
        assert fd == 42
        if command == usbfs.raw.IOC.REAPURBNDELAY:
            transfer.value = submitted.pop()
            return 0
        if transfer.bRequestType == 0x21:
            writes.append(ct.string_at(transfer.data, transfer.wLength))
        else:
            ct.memmove(transfer.data, b"\x01\0" if transfer.wValue == 512 else b"\x06", transfer.wLength)
        return transfer.wLength

    monkeypatch.setattr(usbfs, "_submit", submit)
    monkeypatch.setattr(usbfs, "ioctl", ioctl)
    monkeypatch.setattr(usbfs.select, "select", lambda *args: ([], [42], []))
    mailbox = usbfs.Mailbox(42)
    mailbox.send(b"hello")
    mailbox.send(bytes(4106))
    assert writes == [b"\x05\0", b"hello", b"\x0a\x10", bytes.fromhex("2101000100040a10") + bytes(4106)]
    assert mailbox.receive() == b"\x06"


def test_claim(monkeypatch):
    """Release and reconnect an exclusively claimed driver on transfer failure."""
    card = device.Device("2-1", 2, 3, 5000, "test", "/dev/video2")
    monkeypatch.setattr(device, "select", lambda _: card)
    monkeypatch.setattr("builtins.open", mock_open())
    calls = Mock()
    monkeypatch.setattr(usbfs, "ioctl", calls)
    connect = Mock()
    monkeypatch.setattr(usbfs.base, "connect", connect)
    with pytest.raises(RuntimeError, match="failure"):
        with usbfs.exclusive(card):
            raise RuntimeError("failure")
    assert [c.args[1] for c in calls.call_args_list] == [
        usbfs.video.IOC.REQBUFS,
        usbfs.raw.IOC.DISCONNECT_CLAIM,
        usbfs.raw.IOC.RELEASEINTERFACE,
    ]
    connect.assert_called_once()
