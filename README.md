# pyavermedia

Linux tools and Python APIs for the AVerMedia Live Gamer Ultra 2.1 (GC553G2)
and Live Gamer Portable 2 (07ca:1510),
V4L2 recording and frame-by-frame playback via [pyvidcapturectl](https://github.com/anarkiwi/pyvidcapturectl). Requires Python 3.12+, FFmpeg
(including ffprobe), libusb 1.0 and libudev.

```sh
pip install pyavermedia
pyavermedia devices
pyavermedia doctor
pyavermedia formats
pyavermedia record --seconds 10 capture.mkv
pyavermedia verify capture.mkv
```

Use `--port 2-1` to select a card or `--device /dev/video0` for a V4L2
capture node. Keep the adjacent `.v4l2` file with each recording.
The Portable 2 supports MJPEG capture over USB 2.0. USB controls and direct firmware writes require the Ultra. See [GC510 microSD updates](docs/firmware.md#gc510-microsd-updates).

- [Recording and playback](docs/recording.md)
- [Exclusive USB controls, HDMI lock and EDID](docs/device.md)
- [Firmware inventory and experimental reflashing](docs/firmware.md)

Firmware writing is **untested on hardware** and may render the device unusable.
The default firmware reflash command runs offline.

## Development

```sh
pip install -e '.[dev]'
pytest -n auto --dist=worksteal
```

Apache-2.0 with MIT-licensed protocol contributions credited in
[LICENSE.accola88](LICENSE.accola88). Capture modules and tests adapted from
[Syncsummoner](https://github.com/anarkiwi/syncsummoner).
