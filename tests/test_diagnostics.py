"""V4L2 diagnostics."""

# pylint: disable=missing-function-docstring

import subprocess
from pyavermedia import diagnostics as dr

USB3_FORMATS = """Compressed:       mjpeg :          Motion-JPEG : 1920x1080 2560x1440
Raw       :        nv12 :           Y/UV 4:2:0 : 640x480 1280x720 1920x1080
Raw       :     yuyv422 :           YUYV 4:2:2 : 1920x1080
[in#0 @ 0x5d] Error opening input: Immediate exit requested"""


def sysfs(tmp_path, speed, hub="5000"):
    """A sysfs tree with the card's video function behind its own hub."""
    hub_dir = tmp_path / "devices/usb4/4-2/4-2.4"
    function = hub_dir / "4-2.4.3"
    interface = function / "4-2.4.3:1.0"
    interface.mkdir(parents=True)
    (hub_dir / "speed").write_text(f"{hub}\n")
    (function / "speed").write_text(f"{speed}\n")
    node = tmp_path / "class/video4linux/video0"
    node.mkdir(parents=True)
    (node / "device").symlink_to(interface)
    return tmp_path


def test_the_cards_own_usb2_hub_is_not_read(tmp_path):
    assert dr.usb_speed(sysfs(tmp_path, "5000", hub="480"), "/dev/video0") == 5000


def test_parse_formats_keeps_every_size():
    offered = dr.parse_formats(USB3_FORMATS)
    assert offered["mjpeg"] == {"1920x1080", "2560x1440"}
    assert "1920x1080" in offered["nv12"] and "Error" not in str(offered)


def test_list_formats_reads_ffmpeg_stderr(monkeypatch):
    seen = {}

    def run(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return subprocess.CompletedProcess(argv, 251, "", USB3_FORMATS)

    monkeypatch.setattr(dr.subprocess, "run", run)
    monkeypatch.setattr(dr, "require_ffmpeg", lambda name: f"/usr/bin/{name}")
    assert dr.list_formats("/dev/video0") == USB3_FORMATS
    assert seen["argv"][-4:] == ["-list_formats", "all", "-i", "/dev/video0"]
