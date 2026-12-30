"""Reader for HP's PCL 3 GUI page data (raster method 10), used on HP's output and ours."""
import re

import numpy as np

WHITE = 0xFFFFFE


def _signed(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


def row(d, seed, w):
    cur = seed.copy()
    i = x = 0
    cached = WHITE

    def pixel(up, i):
        if d[i] & 0x80:
            v = d[i] << 8 | d[i + 1]
            up = int(up)
            r = (up >> 16) + _signed(v >> 10 & 31, 5)
            g = (up >> 8 & 255) + _signed(v >> 5 & 31, 5)
            b = (up & 255) + _signed(v & 31, 5) * 2
            return ((r & 255) << 16 | (g & 255) << 8 | b & 255) & WHITE, i + 2
        return (d[i] << 16 | d[i + 1] << 8 | d[i + 2]) << 1 & WHITE, i + 3

    def more(i, n):
        while True:
            n += d[i]
            i += 1
            if d[i - 1] != 255:
                return i, n

    while i < len(d):
        c = d[i]
        i += 1
        source, copy, n = c & 0x60, c >> 3 & 3, c & 7
        if copy == 3:
            i, copy = more(i, copy)
        x += copy
        if c & 0x80:
            n += 2
            if source == 0:
                p, i = pixel(seed[x], i)
                cached = p
            else:
                p = {0x60: cached, 0x40: int(seed[min(x + 1, w - 1)]), 0x20: int(cur[x - 1])}[source]
            if n == 9:
                i, n = more(i, n)
            cur[x:x + n] = p
            x += n
        else:
            again = n == 7
            left, first = n + 1, True
            while left:
                if first and source:
                    p = {0x60: cached, 0x40: int(seed[min(x + 1, w - 1)]), 0x20: int(cur[x - 1])}[source]
                else:
                    p, i = pixel(seed[x], i)
                    if first:
                        cached = p
                first = False
                cur[x] = p
                x += 1
                left -= 1
                if not left and again:
                    left = d[i]
                    again = left == 255
                    i += 1
    assert x <= w, "row is too long"
    return cur


def decode(data):
    pages, i, w, rows, seed = [], 0, None, None, None
    rx = re.compile(rb"\x1b([&*][a-z])(-?\d+)([A-Z])")
    while i < len(data):
        if data[i] == 12:
            pages.append(np.array(rows))
        m = rx.match(data, i) if data[i] == 27 else None
        if not m:
            i += 1
            continue
        k, v, t = m.group(1) + m.group(3), int(m.group(2)), m.group(3)
        i = m.end()
        if k == b"*rS":
            w = v
        elif k == b"*rA":
            rows, seed = [], np.full(w, WHITE, np.uint32)
        elif k == b"*bY":
            seed = np.full(w, WHITE, np.uint32)
            rows += [seed] * v
        elif k == b"*bW":
            seed = row(data[i:i + v], seed, w)
            rows.append(seed)
            i += v
        elif t == b"W":
            i += v
    return pages


def rgb(p):
    return np.dstack([p >> 16 & 255, p >> 8 & 255, p & 255]).astype(np.uint8)
