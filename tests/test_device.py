"""GC553G2 discovery, AT command framing, reply validation and driver lifecycle."""

import argparse
import hashlib
import struct
from unittest.mock import Mock, call

import pytest

from pyavermedia import device


@pytest.fixture(name="card")
def card_fixture(monkeypatch, tmp_path):
    """Provide a card with capture and metadata nodes and an unrelated USB device."""
    monkeypatch.setattr(device, "SYS_USB", tmp_path)
    path = tmp_path / "2-1"
    path.mkdir()
    for key, value in {
        "idVendor": "07ca",
        "idProduct": "2553",
        "busnum": "2",
        "devnum": "17",
        "speed": "5000",
        "serial": "TEST",
    }.items():
        (path / key).write_text(value + "\n")
    for name, index in (("video0", "1"), ("video2", "0")):
        node = path / "2-1:1.0" / "video4linux" / name
        node.mkdir(parents=True)
        (node / "index").write_text(index)
    (tmp_path / "2-2").mkdir()
    (tmp_path / "2-2" / "idVendor").write_text("1234")
    (tmp_path / "2-3").mkdir()
    return device.Device("2-1", 2, 17, 5000, "TEST", "/dev/video2")


def run(*argv):
    """Dispatch the device subcommands without any recorder dependencies."""
    parser = argparse.ArgumentParser()
    device.add_commands(parser.add_subparsers())
    args = parser.parse_args(argv)
    return args.run(args)


def test_discovery(card):
    """Match the control device to its video node and reject ambiguous selection."""
    assert device.select() == card
    assert run("devices")[0]["node"] == "/dev/video2"
    (device.SYS_USB / "2-2" / "idVendor").write_text("07ca")
    for name in ("idProduct", "busnum", "devnum", "speed"):
        (device.SYS_USB / "2-2" / name).write_text((device.SYS_USB / "2-1" / name).read_text())
    with pytest.raises(RuntimeError, match="found 2"):
        device.select()
    assert device.select("2-2").node is None
    assert device.select("2-1") == card


@pytest.fixture(name="handle")
def handle_fixture(monkeypatch):
    """Mock PyUSB and record the complete claim and release order."""
    usb = Mock(serial_number="TEST")
    usb.is_kernel_driver_active.return_value = True
    monkeypatch.setattr(device.usb.core, "find", Mock(return_value=usb))
    for name in ("claim_interface", "release_interface", "dispose_resources"):
        monkeypatch.setattr(device.usb.util, name, getattr(usb, name))
    monkeypatch.setattr(device.time, "sleep", Mock())
    return usb


def test_restore_after_error(card, handle):
    """Driver reattachment must run even when transfers fail."""
    with pytest.raises(RuntimeError, match="--detach"):
        run("status")
    handle.detach_kernel_driver.assert_not_called()
    handle.is_kernel_driver_active.side_effect = [True, True, False, False]
    handle.ctrl_transfer.return_value = 0
    with pytest.raises(RuntimeError, match="Short USB control write"):
        run("hdmi", "status", "--port", card.port, "--detach")
    handle.assert_has_calls(
        [
            call.release_interface(handle, 0),
            call.is_kernel_driver_active(0),
            call.attach_kernel_driver(0),
            call.is_kernel_driver_active(1),
            call.attach_kernel_driver(1),
            call.dispose_resources(handle),
        ]
    )


def test_identity(card, handle):
    """Refuse a replacement card and a missing device before driver detach."""
    handle.serial_number = "other"
    with pytest.raises(RuntimeError, match="serial"):
        with device.control(card, detach=True):
            pytest.fail("unexpected claim")
    handle.detach_kernel_driver.assert_not_called()
    device.usb.core.find.return_value = None
    with pytest.raises(RuntimeError, match="disappeared"):
        run("status", "--detach")


def test_firmware_exchange(card, handle):
    """Check the firmware request bytes and extended reply against a fixed vector."""
    handle.is_kernel_driver_active.return_value = False
    handle.ctrl_transfer.side_effect = [
        2,
        9,
        b"\x02\0",
        b"\x0d\0",
        b"\x0d\0",
        bytes.fromhex("a1 80 09 00 31 2e 30 2e 31 30 2e 32 58"),
    ]
    with device.control(card) as ctl:
        assert ctl.firmware() == "1.0.10.2"
    handle.ctrl_transfer.assert_has_calls(
        [
            call(0x21, 1, 512, 1024, b"\x09\0", timeout=1000),
            call(0x21, 1, 256, 1024, bytes.fromhex("a1 06 00 00 77 00 00 00 e2"), timeout=1000),
            call(0xA1, 0x85, 512, 1024, 2, timeout=1000),
            call(0xA1, 0x81, 512, 1024, 2, timeout=1000),
            call(0xA1, 0x85, 256, 1024, 2, timeout=1000),
            call(0xA1, 0x81, 256, 1024, 13, timeout=1000),
        ]
    )


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (b"\0", "Short USB control read"),
        (bytes.fromhex("a1 00 00"), "checksum"),
        (bytes.fromhex("a1 80 00 00 df"), "extended"),
        (bytes.fromhex("a1 02 5d"), "short AT"),
        (bytes.fromhex("a1 00 5f"), "Short response"),
    ],
)
def test_invalid_firmware_reply(response, error, handle):
    """Reject truncated, invalid and empty status replies."""
    handle.ctrl_transfer.side_effect = [
        2,
        9,
        b"\x02\0",
        b"\x03\0",
        max(3, len(response)).to_bytes(2, "little"),
        response,
    ]
    with pytest.raises(RuntimeError, match=error):
        device.Controller(handle).firmware()


def test_hdmi(handle, monkeypatch):
    """Interlaced timing is in lines per field and centihertz."""
    timing = bytearray(40)
    timing[0], timing[18] = 1, 16
    struct.pack_into("<HH", timing, 6, 540, 1920)
    struct.pack_into("<H", timing, 14, 5994)
    ctl = device.Controller(handle)
    query = Mock(side_effect=[bytes(4), b"\x01\0\0\0", timing])
    monkeypatch.setattr(ctl, "_command", query)
    assert ctl.hdmi() == {"stable": False}
    assert query.call_count == 1
    assert ctl.hdmi() == {
        "stable": True,
        "width": 1920,
        "height": 1080,
        "interlaced": True,
        "refresh_centihz": 5994,
        "hdr_detected": True,
    }


@pytest.mark.usefixtures("card")
def test_edid_mode(handle, monkeypatch):
    """Verify the firmware gate and read back the new mode after acknowledgement."""
    handle.is_kernel_driver_active.return_value = False
    query = Mock(side_effect=[b"1.0.0", b"1.0.10.2", b"", b"\x01", b"1.0.10.2", b"", b"\x04"])
    monkeypatch.setattr(device.Controller, "_command", query)
    with pytest.raises(RuntimeError, match="require firmware"):
        run("edid", "mode", "merge")
    assert query.call_count == 1
    with pytest.raises(RuntimeError, match="not verified"):
        run("edid", "mode", "merge")
    assert run("edid", "mode", "merge")["edid_mode"] == "merge"
    query.assert_has_calls([call(0x4D, b"\x04\0\0\0", minimum=0), call(0x4E)])


@pytest.mark.usefixtures("card")
def test_edid_backup(handle, monkeypatch):
    """Preserve all banks including padding and reject corrupt active EDID."""
    handle.is_kernel_driver_active.return_value = False
    storage = bytearray(3584)
    storage[512:520] = bytes.fromhex("00 ff ff ff ff ff ff 00")
    storage[639] = 6
    storage[-1] = 45

    def query(command, data=None, *, minimum=1):
        if command == 0x54:
            start, size = struct.unpack("<HH", data)
            assert minimum == size == 128
            return storage[start : start + size]
        return {0x77: b"1.0.10.2", 0x56: b"\x01"}[command]

    monkeypatch.setattr(device.Controller, "_command", staticmethod(query))
    backup = run("edid", "backup")
    assert backup["edid_storage_sha256"] == hashlib.sha256(storage).hexdigest()
    assert bytes.fromhex(backup["edid_storage_hex"]) == storage
    storage[639] = 5
    with pytest.raises(RuntimeError, match="checksum"):
        run("edid", "backup")


def test_portable_discovery(card, handle):
    """Keep the USB 2 capture path isolated from Ultra vendor requests."""
    (device.SYS_USB / card.port / "idProduct").write_text("1510")
    assert run("devices")[0]["model"] == "Live Gamer Portable 2"
    assert device.portable(2)
    assert not device.portable(0)
    with pytest.raises(RuntimeError, match="GC553G2"):
        run("status", "--detach")
    assert not handle.mock_calls
