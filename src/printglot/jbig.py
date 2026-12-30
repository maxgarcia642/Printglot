"""JBIG1 (ITU-T T.82), the compression that most low-cost laser printers expect.

Lasers that leave the work to the computer each have a private wrapping, but inside
nearly all of them sits the same thing: a black-and-white picture in this format.
Every dot is guessed from ten dots around it, and an arithmetic coder then spends
almost nothing on the dots that turn out as guessed.

This writes the subset those printers use: one plane, one resolution layer.  It is
written from the standard.  numpy finds the runs of dots that share a surrounding,
so the coder, which has to work one step at a time, takes a step per run.
"""
from __future__ import annotations

import struct
from typing import Iterator, List, Tuple

import numpy as np

# Bits of the header's "order" and "options" bytes.
ILEAVE, SMID = 0x02, 0x01
LRLTWO, TPDON, TPBON, DPON = 0x40, 0x10, 0x08, 0x04

_ESC, _SDNORM, _ATMOVE = 0xFF, 0x02, 0x06

# Probability estimation, table 24 of the standard: size of the unlikely part, and
# where to go after an unlikely and after a likely dot.
_TABLE = (
    (0x5A1D, 1, 1), (0x2586, 14, 2), (0x1114, 16, 3), (0x080B, 18, 4), (0x03D8, 20, 5), (0x01DA, 23, 6),
    (0x00E5, 25, 7), (0x006F, 28, 8), (0x0036, 30, 9), (0x001A, 33, 10), (0x000D, 35, 11), (0x0006, 9, 12),
    (0x0003, 10, 13), (0x0001, 12, 13), (0x5A7F, 15, 15), (0x3F25, 36, 16), (0x2CF2, 38, 17), (0x207C, 39, 18),
    (0x17B9, 40, 19), (0x1182, 42, 20), (0x0CEF, 43, 21), (0x09A1, 45, 22), (0x072F, 46, 23), (0x055C, 48, 24),
    (0x0406, 49, 25), (0x0303, 51, 26), (0x0240, 52, 27), (0x01B1, 54, 28), (0x0144, 56, 29), (0x00F5, 57, 30),
    (0x00B7, 59, 31), (0x008A, 60, 32), (0x0068, 62, 33), (0x004E, 63, 34), (0x003B, 32, 35), (0x002C, 33, 9),
    (0x5AE1, 37, 37), (0x484C, 64, 38), (0x3A0D, 65, 39), (0x2EF1, 67, 40), (0x261F, 68, 41), (0x1F33, 69, 42),
    (0x19A8, 70, 43), (0x1518, 72, 44), (0x1177, 73, 45), (0x0E74, 74, 46), (0x0BFB, 75, 47), (0x09F8, 77, 48),
    (0x0861, 78, 49), (0x0706, 79, 50), (0x05CD, 48, 51), (0x04DE, 50, 52), (0x040F, 50, 53), (0x0363, 51, 54),
    (0x02D4, 52, 55), (0x025C, 53, 56), (0x01F8, 54, 57), (0x01A4, 55, 58), (0x0160, 56, 59), (0x0125, 57, 60),
    (0x00F6, 58, 61), (0x00CB, 59, 62), (0x00AB, 61, 63), (0x008F, 61, 32), (0x5B12, 65, 65), (0x4D04, 80, 66),
    (0x412C, 81, 67), (0x37D8, 82, 68), (0x2FE8, 83, 69), (0x293C, 84, 70), (0x2379, 86, 71), (0x1EDF, 87, 72),
    (0x1AA9, 87, 73), (0x174E, 72, 74), (0x1424, 72, 75), (0x119C, 74, 76), (0x0F6B, 74, 77), (0x0D51, 75, 78),
    (0x0BB6, 77, 79), (0x0A40, 77, 48), (0x5832, 80, 81), (0x4D1C, 88, 82), (0x438E, 89, 83), (0x3BDD, 90, 84),
    (0x34EE, 91, 85), (0x2EAE, 92, 86), (0x299A, 93, 87), (0x2516, 86, 71), (0x5570, 88, 89), (0x4CA9, 95, 90),
    (0x44D9, 96, 91), (0x3E22, 97, 92), (0x3824, 99, 93), (0x32B4, 99, 94), (0x2E17, 93, 86), (0x56A8, 95, 96),
    (0x4F46, 101, 97), (0x47E5, 102, 98), (0x41CF, 103, 99), (0x3C3D, 104, 100), (0x375E, 99, 93), (0x5231, 105, 102),
    (0x4C0F, 106, 103), (0x4639, 107, 104), (0x415E, 103, 99), (0x5627, 105, 106), (0x50E7, 108, 107), (0x4B85, 109, 103),
    (0x5597, 110, 109), (0x504F, 111, 107), (0x5A10, 110, 111), (0x5522, 112, 109), (0x59EB, 112, 111),
)
_FLIPS = frozenset((0, 14, 36, 64, 80, 88, 95, 105, 110, 112))      # here an unlikely dot changes the guess
# The same table by place, which is the row * 2, plus 1 when the dot at hand is the unlikely one.
_SIZE = [v for size, _, _ in _TABLE for v in (size, -size)]
_NEXT = [v for i, (_, unlikely, likely) in enumerate(_TABLE) for v in (likely * 2, unlikely * 2 + (i not in _FLIPS))]


def header(width: int, height: int, stripe: int, mx: int = 0, order: int = ILEAVE | SMID,
           options: int = LRLTWO | TPBON) -> bytes:
    """The 20 bytes in front of a picture."""
    return struct.pack(">4B3I4B", 0, 0, 1, 0, width, height, stripe, mx, 0, order, options)


class _Coder:
    """The arithmetic coder.  It takes runs of (surrounding * 2 + dot, how many)."""

    def __init__(self):
        self.place = [0, 1] * 1024
        self.size = [_SIZE[0], _SIZE[1]] * 1024         # looked up for every run, so kept at hand
        self.restart()

    def restart(self) -> None:
        """Start a stripe.  What was learned about the picture stays."""
        self.a, self.c, self.ct = 0x10000, 0, 11
        self.out = bytearray()

    def feed(self, keys: List[int], counts: List[int]) -> None:
        size, place, out = self.size, self.place, self.out
        a, c, ct = self.a, self.c, self.ct
        for k, n in zip(keys, counts):
            q = size[k]
            if q > 0:
                left = a - q * n
                if left >= 0x8000:
                    a = left
                    continue
            while n:
                if q > 0:
                    m = (a - 0x8000) // q + 1           # so many likely dots until the interval is too small
                    if m > n:
                        a -= n * q
                        break
                    n -= m
                    a -= m * q
                    if a < q:
                        c += a
                        a = q
                else:
                    n -= 1
                    a += q
                    if a >= -q:
                        c += a
                        a = -q
                p = place[k] = _NEXT[place[k]]
                place[k ^ 1] = p ^ 1
                q = size[k] = _SIZE[p]
                size[k ^ 1] = -q
                shift = 16 - a.bit_length()
                a <<= shift
                while shift >= ct:
                    c <<= ct
                    shift -= ct
                    ct = 8
                    b = c >> 19
                    c &= 0x7FFFF
                    if b > 0xFF:                        # a carry runs back through the bytes already written
                        i = len(out) - 1
                        while out[i] == 0xFF:
                            out[i] = 0
                            i -= 1
                        out[i] += 1
                        b &= 0xFF
                    out.append(b)
                c <<= shift
                ct -= shift
        self.a, self.c, self.ct = a, c, ct

    def finish(self) -> bytes:
        """The end of a stripe: the shortest number inside the last interval, then the marker."""
        out, c = self.out, self.c
        end = (c + self.a - 1) & ~0xFFFF
        c = (end if end >= c else end + 0x8000) << self.ct
        if c >> 27:
            i = len(out) - 1
            while i >= 0 and out[i] == 0xFF:
                out[i] = 0
                i -= 1
            if i >= 0:
                out[i] += 1
        out += bytes((c >> 19 & 0xFF, c >> 11 & 0xFF))
        # A decoder reads zeros past the end, so the last ones need not be sent.
        done = bytes(out).rstrip(b"\0").replace(b"\xff", b"\xff\x00") + bytes((_ESC, _SDNORM))
        self.restart()
        return done


def _runs(key: np.ndarray) -> Tuple[List[int], List[int]]:
    """Neighboring equal numbers as (number, how many)."""
    start = np.flatnonzero(key[1:] != key[:-1]) + 1
    start = np.concatenate(([0], start))
    return key[start].tolist(), np.diff(start, append=len(key)).tolist()


def _groups(flags: np.ndarray) -> Iterator[Tuple[int, int, bool]]:
    """Neighboring rows with the same flag as (first, end, flag)."""
    ends = (np.flatnonzero(flags[1:] != flags[:-1]) + 1).tolist() + [len(flags)]
    first = 0
    for end in ends:
        yield first, end, bool(flags[first])
        first = end


def _unpacked(rows: np.ndarray, width: int) -> np.ndarray:
    """One number per dot, with room for the dots outside the picture, which count as white."""
    a = np.zeros((rows.shape[0], width + 8), np.uint8)
    a[:, 4:4 + width] = np.unpackbits(rows, axis=1)[:, :width]
    return a


def _surroundings(cur: np.ndarray, up: np.ndarray, up2: np.ndarray, width: int, two: bool, move: int) -> np.ndarray:
    """Surrounding * 2 + dot, for every dot of these rows."""
    def at(a, dx):
        return a[:, 4 + dx:4 + dx + width]
    c, u = _unpacked(cur, width), _unpacked(up, width)
    if move:                                            # the movable dot, here on the same row
        free = np.zeros((c.shape[0], width), np.uint8)
        free[:, move:] = at(c, 0)[:, :width - move]
    else:
        free = at(u, 2)
    if two:                                             # four dots to the left, six above
        low = at(c, 0) | at(c, -1) << 1 | at(c, -2) << 2 | at(c, -3) << 3 | at(c, -4) << 4 | free << 5
        high = at(u, 1) | at(u, 0) << 1 | at(u, -1) << 2 | at(u, -2) << 3 | at(u, -3) << 4
        return low | high.astype(np.uint16) << 6
    v = _unpacked(up2, width)                           # two to the left, five above, three above those
    low = at(c, 0) | at(c, -1) << 1 | at(c, -2) << 2 | free << 3
    high = (at(u, 1) | at(u, 0) << 1 | at(u, -1) << 2 | at(u, -2) << 3
            | at(v, 1) << 4 | at(v, 0) << 5 | at(v, -1) << 6)
    return low | high.astype(np.uint16) << 4


def _best_move(cur: np.ndarray, width: int, mx: int) -> int:
    """How far to the left a dot tends to repeat, as in halftones, or 0."""
    busy = cur[cur.any(axis=1)]
    if len(busy) < 8 or width < 64:
        return 0
    c = np.unpackbits(busy, axis=1)[:, :width]
    edges = np.count_nonzero(c[:, 1:] != c[:, :-1])
    if edges * 12 < c.size:                             # text and lines: the usual place does better
        return 0
    best, at = edges, 0
    for t in range(5, mx + 1):
        miss = np.count_nonzero(c[:, t:] != c[:, :-t])
        if miss < best:
            best, at = miss, t
    return at if best * 2 < edges else 0


def stripes(rows: np.ndarray, width: int, stripe: int, options: int = LRLTWO | TPBON, mx: int = 0) -> Iterator[bytes]:
    """The picture as compressed stripes.  Rows are packed bits, 1 = ink, leftmost dot in the highest bit.

    mx is how far the printer lets the movable dot go; 0 keeps it in its usual place.
    """
    height = rows.shape[0]
    two, typical = bool(options & LRLTWO), bool(options & TPBON)
    mark = (0x195 if two else 0x0E5) << 1               # the surrounding that carries "same as the row above"
    coder = _Coder()
    blank = np.zeros((1, rows.shape[1]), np.uint8)
    move = 0
    was = False
    for y0 in range(0, height, stripe):
        y1 = min(height, y0 + stripe)
        lead = b""
        if mx:
            want = _best_move(rows[y0:y1], width, min(mx, 127))
            if want != move:
                move = want
                lead = struct.pack(">BBIBB", _ESC, _ATMOVE, 0, move, 0)
        for b0 in range(y0, y1, 128):
            b1 = min(y1, b0 + 128)
            cur = rows[b0:b1]
            up = np.concatenate((blank, blank, rows[b0:b1]))[:-1] if b0 == 0 else (
                np.concatenate((blank, rows[b0 - 1:b1 - 1])) if b0 == 1 else rows[b0 - 2:b1 - 1])
            up, up2 = up[1:], up[:-1]
            if not typical:                             # blank paper is one long run
                for first, end, ink in _groups(cur.any(axis=1) | up.any(axis=1) | up2.any(axis=1)):
                    if ink:
                        coder.feed(*_runs(_surroundings(cur[first:end], up[first:end], up2[first:end], width, two, move).reshape(-1)))
                    else:
                        coder.feed([0], [width * (end - first)])
                continue
            same = (cur == up).all(axis=1)
            news = np.flatnonzero(~same)
            full = _surroundings(cur[news], up[news], up2[news], width, two, move) if len(news) else None
            before = np.concatenate(([was], same[:-1]))
            flags = (mark | (same == before)).astype(np.uint16)
            was = bool(same[-1])
            parts, done = [], 0
            for i, y in enumerate(news.tolist()):
                parts.append(flags[done:y + 1])
                parts.append(full[i])
                done = y + 1
            parts.append(flags[done:])
            coder.feed(*_runs(np.concatenate(parts)))
        yield lead + coder.finish()


def encode(rows: np.ndarray, width: int, stripe: int, options: int = LRLTWO | TPBON, mx: int = 0) -> bytes:
    """Everything that follows the header."""
    return b"".join(stripes(rows, width, stripe, options, mx))
