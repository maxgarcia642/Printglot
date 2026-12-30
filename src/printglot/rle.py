"""Run-length encoding, done with numpy so a full page takes well under a second.

Two closely related schemes cover nearly every printer language here:

* "tiff": PackBits.  Used by PCL 5 method 2, PCL XL RLE, ESC/P2, PostScript
  RunLengthDecode, Brother and Canon raster.
      0..127   copy the next n+1 units
      129..255 repeat the next unit 257-n times
* "pwg": the PWG Raster and Apple Raster (URF) variant with the two halves
  swapped, working on whole pixels instead of bytes.
      0..127   repeat the next pixel n+1 times
      129..255 copy the next 257-n pixels
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np


def pack_rows(rows: np.ndarray, scheme: str = "tiff") -> Tuple[bytes, np.ndarray]:
    """Encode every row on its own.

    rows is (n, width) or (n, width, channels) of uint8.
    Returns (data, offsets); row i is data[offsets[i]:offsets[i + 1]].
    """
    if rows.ndim == 2:
        n, w = rows.shape
        ch = 1
        flat = rows.reshape(-1)
        keys = flat
    else:
        n, w, ch = rows.shape
        flat = rows.reshape(-1, ch)
        keys = np.zeros(n * w, np.uint32)
        for c in range(ch):
            keys = (keys << 8) | flat[:, c]
    total = n * w
    if total == 0:
        return b"", np.zeros(n + 1, np.int64)

    # 1. Runs of identical units, never crossing a row boundary.
    brk = np.empty(total, bool)
    brk[0] = True
    np.not_equal(keys[1:], keys[:-1], out=brk[1:])
    brk[::w] = True
    starts = np.flatnonzero(brk)
    lens = np.diff(starts, append=total)

    # 2. Merge neighboring short runs into literal segments.
    rep = lens >= (3 if ch == 1 else 2)
    seg = rep.copy()
    seg[1:] |= rep[:-1]
    seg |= (starts % w) == 0
    idx = np.flatnonzero(seg)
    s0 = starts[idx]
    slen = np.diff(s0, append=total)
    srep = rep[idx]

    # 3. Split into tokens of at most 128 units.
    nchunk = (slen + 127) >> 7
    t_seg = np.repeat(np.arange(len(idx)), nchunk)
    first = np.cumsum(nchunk) - nchunk
    k = np.arange(len(t_seg)) - np.repeat(first, nchunk)
    t0 = s0[t_seg] + 128 * k
    tlen = np.minimum(128, slen[t_seg] - 128 * k)
    trep = srep[t_seg]

    if scheme == "tiff":
        as_rep = trep & (tlen >= 2)
        head = np.where(as_rep, 257 - tlen, tlen - 1)
    elif scheme == "pwg":
        as_rep = trep | (tlen == 1)
        head = np.where(as_rep, tlen - 1, 257 - tlen)
    else:
        raise ValueError(scheme)
    pay = np.where(as_rep, 1, tlen)

    # 4. Lay the tokens out in one buffer.
    size = 1 + ch * pay
    pos = np.cumsum(size) - size
    out = np.empty(int(pos[-1] + size[-1]), np.uint8)
    out[pos] = head.astype(np.uint8)
    np_pay = int(pay.sum())
    pfirst = np.cumsum(pay) - pay
    within = np.arange(np_pay) - np.repeat(pfirst, pay)
    src = np.repeat(t0, pay) + within
    dst = np.repeat(pos + 1, pay) + ch * within
    if ch == 1:
        out[dst] = flat[src]
    else:
        px = flat[src]
        for c in range(ch):
            out[dst + c] = px[:, c]
    row_tok = np.searchsorted(t0, np.arange(n, dtype=np.int64) * w)
    offsets = np.append(pos[row_tok], len(out))
    return out.tobytes(), offsets


def unpack_tiff(data: bytes, expect: int = -1) -> bytes:
    """Decode PackBits.  Stops at `expect` bytes when given."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n and (expect < 0 or len(out) < expect):
        c = data[i]
        i += 1
        if c < 128:
            out += data[i:i + c + 1]
            i += c + 1
        elif c > 128:
            out += data[i:i + 1] * (257 - c)
            i += 1
    return bytes(out)


def group_rows(rows: np.ndarray, limit: int = 256) -> List[Tuple[int, int]]:
    """Runs of identical consecutive rows as (first row, count <= limit)."""
    n = rows.shape[0]
    if n == 0:
        return []
    flat = rows.reshape(n, -1)
    new = np.ones(n, bool)
    new[1:] = (flat[1:] != flat[:-1]).any(axis=1)
    starts = np.flatnonzero(new)
    counts = np.diff(starts, append=n)
    out = []
    for s, c in zip(starts.tolist(), counts.tolist()):
        while c > limit:
            out.append((s, limit))
            s += limit
            c -= limit
        out.append((s, c))
    return out
