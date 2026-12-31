# Capture and playback

`pyavermedia doctor` checks the USB link and advertised MJPEG size. The default
is 1920×1080. Use `--width` and `--height` to change it. Input timing and the
negotiated USB capture rate are independent. Use the driver timestamps for
timing measurements.

```python
from pyavermedia.recorder import Recorder
from pyavermedia.stored import Stored
from pyavermedia.v4l2rec import read_log

recorder = Recorder("/dev/video0", width=1920, height=1080, fps=30)
with recorder.recording("take.mkv") as process:
    input("Press Enter to stop recording")
log = read_log("take.mkv")
print(log["sequence"], log["t_ns"])
take = Stored.of("take.mkv")
if take is not None:
    for pts, jpeg in take.frames():
        print(pts, len(jpeg))
```

Start the recorder from a single-threaded process. The Python recorder
replaces the destination and its sidecar. The CLI refuses existing outputs.
The CLI records MJPEG. The Python API also accepts `mode=FFV1` for lossless
encoding of packed YUYV. `Capture` in `pyavermedia.capture` reads YUYV frames
into memory for short probes and converts them to float32 RGB.

## Sidecar compatibility

Each capture has a driver sequence, a monotonic timestamp in nanoseconds,
a byte count, buffer flags and a digest of the input bytes. Version 2 also
stores the stream layout, time base, packet index and presentation timestamp.
Consecutive identical inputs share a stored frame. `read_log` reads both
legacy and version 2 sidecars. `stored.captures` supplies FFmpeg input
arguments within a context manager and expands repeated frames. Byte-exact
replay requires a stream copied without transcoding, such as the default MJPEG.

`verify` compares packet counts with the sidecar and checks for truncated
rows, driver errors, sequence gaps and non-increasing timestamps. It does
not test the HDMI source or guarantee pixel fidelity. `Stored.frames()`
checks the digest of each stored input during replay.
