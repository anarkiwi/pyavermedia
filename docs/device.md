# GC553G2 controls

`pyavermedia devices` reads Linux sysfs and lists cards with USB ID `07ca:2553`.
The USB port identifies the connection. A card's bus address and video node can
change after replugging or driver reattachment. A card with no capture node
appears with `node` set to `null`. With several cards, select one using
`--port` on each control command.

## Exclusive access

Use PyUSB with libusb 1.0 and read/write permission on the selected
`/dev/bus/usb` device. Close video applications first. Even status queries send
requests to a USB mailbox. If the kernel video driver owns the interface,
commands require explicit `--detach` to temporarily unbind it. **This interrupts
recording.** Cleanup releases the interface and requests reattachment on exit.
Run `pyavermedia devices` again before opening the capture node.

```sh
pyavermedia devices
pyavermedia status --port 2-1 --detach
pyavermedia hdmi status --port 2-1 --detach
pyavermedia edid mode --port 2-1 --detach
pyavermedia edid backup --port 2-1 --detach > gc553g2.json
```

HDMI status reports receiver lock as `hdmi_input.stable`. While locked the
response includes width, full-frame height, interlace flag, HDR detection and
`refresh_centihz` (5994 means 59.94 Hz). The USB capture rate can differ.
The EDID backup contains seven stored preset banks in hex, their combined
SHA-256, the active preset code and installed firmware. The active EDID header,
extension count and block checksums are validated. The backup excludes the
downstream monitor and any transient receiver EDID.

## EDID selection

To change modes, record the existing mode first. Changing EDID may interrupt
HDMI. Mode writes require firmware `1.0.10.2` and verify the result by readback.
Select `merge` for shared capabilities, `copy` for the passthrough display's
EDID, or `internal` for the card's built-in EDID. Restore the previous mode with
the same command. This does not program custom preset banks.

```sh
pyavermedia edid mode internal --port 2-1 --detach
```

One Python context can group several queries into a single driver interruption.

```python
from pyavermedia.device import control, select

card = select(port="2-1")
with control(card, detach=True) as receiver:
    print(receiver.firmware(), receiver.hdmi(), receiver.edid_mode())
```

The AT protocol implementation adapts Accola's
[GC553G2 Linux Utility](https://github.com/accola88/GC553G2-Linux-Utility/tree/e7c92b90f3363808851f0246ce589848f102197f)
under the [MIT license](../LICENSE.accola88). Offline tests exercise simulated
USB responses. Verify the installed firmware, lock changes and driver
reattachment on your card before relying on these controls in a rig.
