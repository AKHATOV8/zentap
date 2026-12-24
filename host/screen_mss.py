"""Захват экрана Windows."""
import mss
from PIL import Image

import sound


class Screen:
    def __init__(self, max_width):
        self._mss = mss.MSS()
        self._monitor = self._mss.monitors[1]
        self._max_width = max_width
        self._last = None
        self._capture = self._on_audio = None
        self.box = tuple(self._monitor[k] for k in ("left", "top", "width", "height"))

    def grab(self):
        """Новый кадр или None, если экран не менялся."""
        shot = self._mss.grab(self._monitor)
        raw = bytes(shot.bgra)
        if raw == self._last:
            return None
        self._last = raw
        image = Image.frombytes("RGB", shot.size, raw, "raw", "BGRX")
        if image.width > self._max_width:
            size = (self._max_width, round(image.height * self._max_width / image.width))
            image = image.resize(size, Image.BILINEAR, reducing_gap=1.0)
        return image

    def _listen(self, value):
        if self._capture:
            self._capture.close()
        self._on_audio = value
        self._capture = sound.Capture(value) if value else None

    if sound.can_capture:  # без этого свойства программа честно отвечает, что звука нет
        on_audio = property(lambda self: self._on_audio, _listen)

    def close(self):
        self._listen(None)
        self._mss.close()
