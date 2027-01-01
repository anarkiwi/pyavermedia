"""Exercise real recordings, CLI diagnostics and offline package verification."""

import hashlib
import io
import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from pyavermedia import cli, device, diagnostics, firmware, v4l2rec
from tests import takes


def test_query_and_check(monkeypatch, capsys):
    """Inventory succeeds without a driver, version mismatches fail."""
    card = device.Device("2-1", 2, 3, 5000, "serial", "/dev/video4")
    monkeypatch.setattr(device, "devices", lambda: [card])
    ctl = Mock()
    ctl.firmware.return_value = "1.0.10.2"
    monkeypatch.setattr(device, "control", lambda *a, **kw: nullcontext(ctl))
    assert cli.main(["firmware", "status", "--expect", "1.0.10.2"]) == 0
    assert json.loads(capsys.readouterr().out)["serial"] == "serial"
    assert cli.main(["firmware", "status", "--expect", "1.0.10.0"]) == 1
    monkeypatch.setattr(diagnostics, "usb_speed", lambda root, node: 5000)
    monkeypatch.setattr(diagnostics, "list_formats", lambda node: "Compressed: mjpeg : MJPEG : 1920x1080")
    assert cli.main(["doctor"]) == 0
    assert json.loads(capsys.readouterr().out)["device"] == "/dev/video4"
    assert cli.main(["doctor", "--width", "640"]) == 1
    monkeypatch.setattr(diagnostics, "usb_speed", lambda root, node: 480)
    assert cli.main(["doctor"]) == 1
    monkeypatch.setattr(device, "portable", lambda node: node == card.node)
    assert cli.main(["doctor", "--port", card.port]) == 0


def test_verify_and_record(tmp_path, monkeypatch, capsys):
    """Verify actual Matroska remux and reject accidental overwrites and torn logs."""
    path = tmp_path / "test.mkv"
    command = ["record", "--device", "/dev/video4", "--seconds", "1", str(path)]

    def run(argv, **kwargs):
        assert argv[2:5] == ["pyvidcapturectl.v4l2rec", "--device", "/dev/video4"]
        assert kwargs["check"]
        takes.recorded(path, takes.jpegs([2, 2, 3]))

    with monkeypatch.context() as patch:
        runner = Mock()
        patch.setattr(cli.subprocess, "run", runner)
        patch.setattr(cli, "verify", lambda p: {"path": str(p)})
        assert cli.main(command) == 0
        call = runner.call_args
    run(*call.args, **call.kwargs)
    capsys.readouterr()
    assert cli.main(["verify", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"captures": 3, "packets": 2, "path": str(path)}
    assert cli.main(command) == 1
    log = v4l2rec.sidecar(path)
    log.write_bytes(log.read_bytes()[:-1])
    assert cli.main(["verify", str(path)]) == 1


def test_verify_legacy(tmp_path):
    """Reject driver errors, sequence gaps and extra packets."""
    path = takes.old(tmp_path / "old.mkv", takes.jpegs([1, 2, 3]))
    assert cli.verify(path)["packets"] == 3
    rows = v4l2rec.read_log(path).copy()
    log = v4l2rec.sidecar(path)
    for field, value, message in (("flags", 64, "corrupt"), ("sequence", 5, "Discontinuous")):
        damaged = rows.copy()
        damaged[field][1] = value
        log.write_bytes(damaged.tobytes())
        with pytest.raises(ValueError, match=message):
            cli.verify(path)
    log.write_bytes(rows[:2].tobytes())
    with pytest.raises(ValueError, match="found 3"):
        cli.verify(path)


def test_updater(tmp_path, monkeypatch):
    """Pin whole-file contents, reject tampering and preserve existing downloads."""
    package = firmware.Updater("package.zip", "1.2.3.4", hashlib.sha256(b"official").hexdigest())
    monkeypatch.setattr(firmware, "PACKAGES", (package,))

    def download(url, timeout):
        assert url == firmware.BASE + package.filename and timeout > 0
        stream = io.BytesIO(b"official")
        stream.length = 8
        return stream

    monkeypatch.setattr(firmware, "urlopen", download)
    assert cli.main(["firmware", "fetch", package.filename, "--directory", str(tmp_path)]) == 0
    path = tmp_path / package.filename
    assert cli.main(["firmware", "inspect", str(path)]) == 0
    path.write_bytes(b"other")
    assert cli.main(["firmware", "inspect", str(path)]) == 1
    with pytest.raises(FileExistsError):
        firmware.fetch(package.filename, tmp_path)
    assert path.read_bytes() == b"other"


def test_stage_gc510(tmp_path, monkeypatch):
    """Verify staged bytes, preserve existing updates and reject corrupt media."""
    from zipfile import ZipFile

    archive = tmp_path / "portable.zip"
    with ZipFile(archive, "w") as source:
        source.writestr("update/LGP2.bin", b"image")
    package = firmware.Updater(
        archive.name,
        "test",
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        "GC510",
        hashlib.sha256(b"image").hexdigest(),
    )
    monkeypatch.setattr(firmware, "PACKAGES", (package,))
    assert cli.main(["firmware", "stage-gc510", str(archive), str(tmp_path)]) == 0
    with pytest.raises(FileExistsError):
        firmware.stage_sd(archive, tmp_path)
    assert firmware.verify_sd(tmp_path)["staged_version"] == "test"
    (tmp_path / "update/LGP2.bin").write_bytes(b"corrupt")
    assert cli.main(["firmware", "verify-gc510", str(tmp_path)]) == 1


def test_gc510_status(monkeypatch, capsys):
    """Never infer an installed firmware version from a USB revision."""
    card = device.Device("1-1", 1, 2, 480, "test", "/dev/video2", device.PORTABLE)
    monkeypatch.setattr(device, "devices", lambda: [card])
    assert cli.main(["firmware", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["firmware"] is None
    assert cli.main(["firmware", "status", "--expect", "1.00"]) == 1
