"""Exclusive Linux USB control transfers for the Realtek firmware loader."""

from contextlib import contextmanager
import ctypes as ct
import errno
from fcntl import ioctl
import select
import struct
import os

from linuxpy.ioctl import IOR
from linuxpy.usb import base, raw
from linuxpy.video import raw as video

from . import device

# usbdevfs_urb ends with a flexible array of ISO descriptors, absent on endpoint zero.
SUBMIT = IOR("U", 10, raw.usbdevfs_urb.iso_frame_desc.offset)
CONTROL = 2


_ioctl = ct.CDLL(None, use_errno=True).ioctl
_ioctl.argtypes = (ct.c_int, ct.c_ulong, ct.c_void_p)


def _submit(fd, request, address):
    # The kernel retains the URB address through REAP. fcntl copies small buffers.
    if _ioctl(fd, request & 0xFFFFFFFF, address) < 0:
        code = ct.get_errno()
        raise OSError(code, os.strerror(code))


class Mailbox:
    """UVC extension unit 4 on a dedicated usbfs descriptor."""

    def __init__(self, fd):
        self.fd = fd

    def ctrl_transfer(self, request_type, request, value, index, payload, *, timeout):
        """Control transfers small enough for USBDEVFS_CONTROL."""
        reading = isinstance(payload, int)
        size = payload if reading else len(payload)
        buffer = ct.create_string_buffer(size) if reading else ct.create_string_buffer(payload)
        transfer = raw.usbdevfs_ctrltransfer(
            request_type, request, value, index, size, timeout, ct.addressof(buffer)
        )
        count = ioctl(self.fd, raw.IOC.CONTROL, transfer)
        return buffer.raw[:count] if reading else count

    def _block(self, data):
        # A data frame exceeds the single-page USBDEVFS_CONTROL limit.
        setup = struct.pack("<BBHHH", 0x21, 1, 1 << 8, 4 << 8, len(data))
        packet = ct.create_string_buffer(setup + data)
        urb = raw.usbdevfs_urb(type=CONTROL, buffer=ct.addressof(packet), buffer_length=len(data) + 8)
        address = ct.addressof(urb)
        _submit(self.fd, SUBMIT, address)
        try:
            if not select.select([], [self.fd], [], 5)[1]:
                raise TimeoutError("USB firmware transfer timed out")
            completed = ct.c_void_p()
            ioctl(self.fd, raw.IOC.REAPURBNDELAY, completed)
        except BaseException:
            try:
                _submit(self.fd, raw.IOC.DISCARDURB, address)
            except OSError:
                pass
            raise
        if completed.value != address or urb.status or urb.actual_length != len(data):
            raise OSError(f"USB firmware transfer failed: status {urb.status}, length {urb.actual_length}")

    def send(self, data):
        """Send a length followed by one complete loader packet."""
        if self.ctrl_transfer(0x21, 1, 512, 1024, struct.pack("<H", len(data)), timeout=1000) != 2:
            raise OSError("Short USB length write")
        if len(data) > 4096:
            self._block(data)
        elif self.ctrl_transfer(0x21, 1, 256, 1024, data, timeout=1000) != len(data):
            raise OSError("Short USB loader write")

    def receive(self):
        """Read the pending loader reply, if any."""
        (size,) = struct.unpack("<H", self.ctrl_transfer(0xA1, 0x81, 512, 1024, 2, timeout=1000))
        if size > 3:
            raise OSError(f"Unexpected loader response size {size}")
        return self.ctrl_transfer(0xA1, 0x81, 256, 1024, size, timeout=1000) if size else b""


@contextmanager
def exclusive(card):
    """Reject occupied V4L2 queues and only detach uvcvideo on the selected device."""
    card.require_ultra()
    if not card.node:
        raise RuntimeError("Expected a working V4L2 device")
    path = f"/dev/bus/usb/{card.bus:03d}/{card.address:03d}"
    with open(path, "r+b", buffering=0) as usb, open(card.node, "r+b", buffering=0) as camera:
        if device.select(card.port) != card:
            raise RuntimeError("Card changed during preflight")
        request = video.v4l2_requestbuffers(
            count=0, type=video.BufType.VIDEO_CAPTURE, memory=video.Memory.MMAP
        )
        ioctl(camera, video.IOC.REQBUFS, request)
        fd = usb.fileno()
        claim = raw.usbdevfs_disconnect_claim(interface=0, flags=1, driver=b"uvcvideo")
        ioctl(fd, raw.IOC.DISCONNECT_CLAIM, claim)
        try:
            yield Mailbox(fd)
        finally:
            try:
                ioctl(fd, raw.IOC.RELEASEINTERFACE, ct.c_uint(0))
                base.connect(fd, 0)
            except OSError as exc:
                if exc.errno != errno.ENODEV:
                    raise
