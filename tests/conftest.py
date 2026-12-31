"""Stand-ins for a camera and clock."""

# pylint: disable=missing-function-docstring


class FakeVideoCapture:
    """cv2.VideoCapture stand-in."""

    def __init__(self, device, api=None):
        self.device = device
        self.api = api
        self.props = {}
        self.frames = []
        self.reads = 0
        self.released = False
        self.opened = True

    def isOpened(self):  # pylint: disable=invalid-name
        """cv2 spelling, kept verbatim."""
        return self.opened

    def set(self, prop, value):
        self.props[prop] = value
        return True

    def read(self):
        if self.reads >= len(self.frames):
            return False, None
        frame = self.frames[self.reads]
        self.reads += 1
        return True, frame

    def release(self):
        self.released = True


class FakeClock:
    """Monotonic clock advanced only by the sleeps handed to it."""

    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
