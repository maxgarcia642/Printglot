"""Turning grays and colors into dots for printers that only do on or off."""
from __future__ import annotations

from typing import List

import numpy as np
from PIL import Image

# A 45-degree clustered-dot screen.  Laser engines cannot hold single dots
# reliably, so dots are grown in clusters.
_CLUSTER = np.array([
    [24, 10, 12, 26, 35, 47, 49, 37], [8, 0, 2, 14, 45, 59, 61, 51],
    [22, 6, 4, 16, 43, 57, 63, 53], [30, 20, 18, 28, 33, 41, 55, 39],
    [34, 46, 48, 36, 25, 11, 13, 27], [44, 58, 60, 50, 9, 1, 3, 15],
    [42, 56, 62, 52, 23, 7, 5, 17], [32, 40, 54, 38, 31, 21, 19, 29]], np.int16)
# Paper is white at 255, so a pixel prints when it is darker than its threshold.
_THRESH = (254 - (_CLUSTER * 4 + 1)).astype(np.uint8)


def to_bilevel(img: Image.Image, method: str = "auto", dpi: int = 300) -> Image.Image:
    """Return a mode "1" image (0 = ink).  Pure black and pure white never change."""
    if img.mode == "1":
        return img
    if img.mode != "L":
        img = img.convert("L")
    if method == "auto":
        method = "cluster" if dpi >= 500 else "diffuse"
    if method == "threshold":
        return img.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)
    if method == "diffuse":
        return img.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    if method == "cluster":
        a = np.asarray(img)
        out = np.empty(a.shape, bool)
        w = a.shape[1]
        for r in range(8):
            line = np.tile(_THRESH[r], w // 8 + 1)[:w]
            np.greater(a[r::8], line, out=out[r::8])
        return Image.fromarray(out.view(np.uint8) * np.uint8(255)).convert("1", dither=Image.Dither.NONE)
    raise ValueError("unknown halftone method: %s" % method)


def ink_bits(img: Image.Image) -> np.ndarray:
    """Pack a bilevel image into bytes, most significant bit left, 1 = ink."""
    if img.mode != "1":
        raise ValueError("ink_bits needs a bilevel image")
    raw = np.frombuffer(img.tobytes(), np.uint8).reshape(img.height, (img.width + 7) // 8)
    raw = ~raw
    spare = raw.shape[1] * 8 - img.width
    if spare:
        raw = raw.copy()
        raw[:, -1] &= (0xFF << spare) & 0xFF
    return raw


def separate(img: Image.Image, method: str = "auto", dpi: int = 300, black: bool = True) -> List[Image.Image]:
    """Split RGB into bilevel ink planes: [K, C, M, Y], or [C, M, Y] when black=False."""
    a = np.asarray(img.convert("RGB"))
    cmy = 255 - a
    if black:
        k = np.minimum(np.minimum(cmy[:, :, 0], cmy[:, :, 1]), cmy[:, :, 2])
        # Full gray replacement: neutral text prints with black ink only.
        planes = [k] + [cmy[:, :, i] - k for i in range(3)]
    else:
        planes = [cmy[:, :, i] for i in range(3)]
    return [to_bilevel(Image.fromarray(255 - p), method, dpi) for p in planes]
