"""QR codes (ISO/IEC 18004), so that a phone finds the print page with its camera.

Only what an address needs: bytes, error correction level M, up to 180 characters.
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np

# For versions 1 to 9 at level M: check bytes per block, then the data bytes in each block.
_BLOCKS: Tuple[Tuple[int, Tuple[int, ...]], ...] = (
    (10, (16,)), (16, (28,)), (26, (44,)), (18, (32,) * 2), (24, (43,) * 2), (16, (27,) * 4), (18, (31,) * 4),
    (22, (38, 38, 39, 39)), (22, (36, 36, 36, 37, 37)))
_MASKS = (lambda y, x: (y + x) % 2, lambda y, x: y % 2, lambda y, x: x % 3, lambda y, x: (y + x) % 3,
          lambda y, x: (y // 2 + x // 3) % 2, lambda y, x: y * x % 2 + y * x % 3,
          lambda y, x: (y * x % 2 + y * x % 3) % 2, lambda y, x: ((y + x) % 2 + y * x % 3) % 2)

_EXP, _LOG = [1] * 512, [0] * 256                       # the field of 256 numbers that the check bytes are worked out in
for _i in range(1, 512):
    _EXP[_i] = _EXP[_i - 1] << 1 ^ (0x11D if _EXP[_i - 1] & 128 else 0)
for _i in range(255):
    _LOG[_EXP[_i]] = _i


def _checks(data: List[int], count: int) -> List[int]:
    """The check bytes of one block (Reed-Solomon)."""
    poly = [1]
    for i in range(count):
        poly = [a ^ (_EXP[_LOG[b] + i] if b else 0) for a, b in zip(poly + [0], [0] + poly)]
    rest = data + [0] * count
    for i in range(len(data)):
        if rest[i]:
            for j, p in enumerate(poly):
                rest[i + j] ^= _EXP[_LOG[rest[i]] + _LOG[p]] if j else 0
    return rest[len(data):]


def _codewords(text: bytes, version: int) -> List[int]:
    checks, sizes = _BLOCKS[version - 1]
    bits = "0100" + format(len(text), "08b") + "".join(format(b, "08b") for b in text) + "0000"
    bits = bits[:sum(sizes) * 8]
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(sum(sizes) - len(data))]
    blocks, at = [], 0
    for n in sizes:
        blocks.append(data[at:at + n])
        at += n
    mixed = [b[i] for i in range(max(sizes)) for b in blocks if i < len(b)]
    ends = [_checks(b, checks) for b in blocks]
    return mixed + [e[i] for i in range(checks) for e in ends]


def _remainder(value: int, bits: int, poly: int) -> int:
    """A number followed by its own check bits (BCH)."""
    rest = value << bits
    for i in range(rest.bit_length() - 1, bits - 1, -1):
        if rest >> i & 1:
            rest ^= poly << (i - bits)
    return value << bits | rest


def _penalty(m: np.ndarray) -> int:
    """How hard a pattern is to read.  The mask with the lowest score is used."""
    score = 0
    look = np.array([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], bool)
    for grid in (m, m.T):
        for row in grid:
            edges = np.flatnonzero(np.diff(row)) + 1
            runs = np.diff(np.concatenate(([0], edges, [len(row)])))
            score += int((runs[runs >= 5] - 2).sum())
        wide = np.lib.stride_tricks.sliding_window_view(grid, 11, axis=1)
        score += 40 * int((wide == look).all(axis=2).sum() + (wide == look[::-1]).all(axis=2).sum())
    same = (m[1:, 1:] == m[:-1, 1:]) & (m[1:, 1:] == m[1:, :-1]) & (m[1:, 1:] == m[:-1, :-1])
    share = 100 * int(m.sum()) / m.size
    return score + 3 * int(same.sum()) + 10 * int(abs(share - 50) // 5)


def matrix(text: str) -> np.ndarray:
    """The code as rows of squares, True = dark, without the white edge that must surround it."""
    data = text.encode("utf-8")
    version = next((v for v, (_, sizes) in enumerate(_BLOCKS, 1) if len(data) + 2 <= sum(sizes)), 0)
    if not version:
        raise ValueError("that is too long for this kind of code")
    size = version * 4 + 17
    m, fixed = np.zeros((size, size), bool), np.zeros((size, size), bool)

    ring = np.maximum(*np.abs(np.mgrid[-4:5, -4:5]))    # distance from the middle of a corner mark
    for cy, cx in ((3, 3), (3, size - 4), (size - 4, 3)):
        for y in range(max(0, cy - 4), min(size, cy + 5)):
            for x in range(max(0, cx - 4), min(size, cx + 5)):
                m[y, x], fixed[y, x] = ring[y - cy + 4, x - cx + 4] not in (2, 4), True
    if version > 1:
        last = size - 7
        spots = [6, last] if version < 7 else [6, (last + 6) // 2, last]
        for cy in spots:
            for cx in spots:
                if not fixed[cy, cx]:
                    m[cy - 2:cy + 3, cx - 2:cx + 3] = ring[2:7, 2:7] != 1
                    fixed[cy - 2:cy + 3, cx - 2:cx + 3] = True
    for i in range(8, size - 8):                        # the two rulers
        m[6, i] = m[i, 6] = i % 2 == 0
        fixed[6, i] = fixed[i, 6] = True
    fixed[8, :9] = fixed[:9, 8] = fixed[8, size - 8:] = fixed[size - 8:, 8] = True
    if version >= 7:
        number = _remainder(version, 12, 0x1F25)
        for i in range(18):
            y, x = i // 3, size - 11 + i % 3
            m[y, x] = m[x, y] = number >> i & 1
            fixed[y, x] = fixed[x, y] = True

    bits = "".join(format(b, "08b") for b in _codewords(data, version))
    at, up = 0, True
    for right in range(size - 1, 0, -2):                # two columns at a time, up and down in turn
        right -= right <= 6
        for y in range(size - 1, -1, -1) if up else range(size):
            for x in (right, right - 1):
                if not fixed[y, x]:
                    m[y, x] = at < len(bits) and bits[at] == "1"
                    at += 1
        up = not up

    ys, xs = np.mgrid[:size, :size]
    best = None
    for n, mask in enumerate(_MASKS):
        t = m ^ ((mask(ys, xs) == 0) & ~fixed)
        kind = _remainder(n, 10, 0x537) ^ 0x5412        # level M is written as 00 in front of the mask's number
        for i in range(15):
            bit = bool(kind >> i & 1)
            t[(i if i < 6 else i + 1 if i < 8 else size - 15 + i), 8] = bit
            t[8, (size - 1 - i if i < 8 else 7 if i == 8 else 14 - i)] = bit
        t[size - 8, 8] = True
        score = _penalty(t)
        if best is None or score < best[0]:
            best = score, t
    return best[1]


def rectangles(text: str) -> Tuple[int, List[Tuple[int, int, int]]]:
    """The size of a code in squares, and its dark parts as (x, y, width)."""
    m = matrix(text)
    out = []
    for y, row in enumerate(m):
        edges = np.flatnonzero(np.diff(np.concatenate(([False], row, [False])))).tolist()
        out += [(a, y, b - a) for a, b in zip(edges[::2], edges[1::2])]
    return len(m), out


def svg(text: str) -> str:
    """A picture of the code, with its white edge."""
    size, parts = rectangles(text)
    path = "".join("M%d %dh%dv1h-%dz" % (x + 4, y + 4, w, w) for x, y, w in parts)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" shape-rendering="crispEdges">'
            '<path fill="#fff" d="M0 0h%dv%dH0z"/><path d="%s"/></svg>' % (size + 8, size + 8, size + 8, size + 8, path))
