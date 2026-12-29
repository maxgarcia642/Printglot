"""Readers for the formats of host-based lasers, and for the JBIG pictures inside them.

The JBIG decoder follows ITU-T T.82.  The wrappings follow what the foo2zjs project found
out about them.  Nothing here is shared with the encoders in printglot/langs/hostlaser.py,
so both would have to be wrong in the same way for a mistake to pass.

Every reader returns the sides it found: a list of dictionaries with the dots of each ink
under "inks" and the numbers that the printer would act on.
"""
import re
import struct

import numpy as np

C, M, Y, K = 1, 2, 3, 4
UEL = b"\x1b%-12345X"

# Table 24 of T.82, one row per state: LSZ, NLPS, NMPS, and SWTCH where it is 1.
STATES = """
5a1d 1 1 1|2586 14 2|1114 16 3|080b 18 4|03d8 20 5|01da 23 6|00e5 25 7|006f 28 8|0036 30 9|001a 33 10|000d 35 11|0006 9 12|0003 10 13|0001 12 13
5a7f 15 15 1|3f25 36 16|2cf2 38 17|207c 39 18|17b9 40 19|1182 42 20|0cef 43 21|09a1 45 22|072f 46 23|055c 48 24|0406 49 25|0303 51 26|0240 52 27
01b1 54 28|0144 56 29|00f5 57 30|00b7 59 31|008a 60 32|0068 62 33|004e 63 34|003b 32 35|002c 33 9|5ae1 37 37 1|484c 64 38|3a0d 65 39|2ef1 67 40
261f 68 41|1f33 69 42|19a8 70 43|1518 72 44|1177 73 45|0e74 74 46|0bfb 75 47|09f8 77 48|0861 78 49|0706 79 50|05cd 48 51|04de 50 52|040f 50 53
0363 51 54|02d4 52 55|025c 53 56|01f8 54 57|01a4 55 58|0160 56 59|0125 57 60|00f6 58 61|00cb 59 62|00ab 61 63|008f 61 32|5b12 65 65 1|4d04 80 66
412c 81 67|37d8 82 68|2fe8 83 69|293c 84 70|2379 86 71|1edf 87 72|1aa9 87 73|174e 72 74|1424 72 75|119c 74 76|0f6b 74 77|0d51 75 78|0bb6 77 79
0a40 77 48|5832 80 81 1|4d1c 88 82|438e 89 83|3bdd 90 84|34ee 91 85|2eae 92 86|299a 93 87|2516 86 71|5570 88 89 1|4ca9 95 90|44d9 96 91|3e22 97 92
3824 99 93|32b4 99 94|2e17 93 86|56a8 95 96 1|4f46 101 97|47e5 102 98|41cf 103 99|3c3d 104 100|375e 99 93|5231 105 102|4c0f 106 103|4639 107 104
415e 103 99|5627 105 106 1|50e7 108 107|4b85 109 103|5597 110 109|504f 111 107|5a10 110 111 1|5522 112 109|59eb 112 111 1
"""
LSZ, NLPS, NMPS, SWITCH = [], [], [], []
for _row in STATES.replace("\n", "|").strip("|").split("|"):
    _size, _less, _more, *_flip = _row.split()
    LSZ.append(int(_size, 16)), NLPS.append(int(_less)), NMPS.append(int(_more)), SWITCH.append(bool(_flip))
assert len(LSZ) == 113


class Arithmetic:
    """The arithmetic decoder of T.82, with the names of its flow charts."""

    def __init__(self):
        self.state, self.guess = [0] * 1024, [0] * 1024

    def start(self, data):
        self.data, self.pos = data, 3
        self.c, self.a, self.ct = int.from_bytes((data[:3] + b"\0\0\0")[:3], "big") << 8, 0x10000, 8

    def bit(self, cx):
        s, out = self.state[cx], self.guess[cx]
        size = LSZ[s]
        self.a -= size
        if self.c >> 16 < self.a:
            if self.a >= 0x8000:
                return out
            likely = self.a >= size
        else:
            self.c -= self.a << 16
            likely, self.a = self.a < size, size
        if likely:
            self.state[cx] = NMPS[s]
        else:
            out = 1 - out
            if SWITCH[s]:
                self.guess[cx] = out
            self.state[cx] = NLPS[s]
        while self.a < 0x8000:
            if not self.ct:
                self.c += (self.data[self.pos] if self.pos < len(self.data) else 0) << 8
                self.pos, self.ct = self.pos + 1, 8
            self.a, self.c, self.ct = self.a << 1, self.c << 1, self.ct - 1
        return out

    def as_guessed(self, cx, most):
        """Up to `most` dots with one surrounding at once, as long as each is what was guessed."""
        size = LSZ[self.state[cx]]
        n = max(0, min(most, (self.a - 0x8000) // size, (self.a - 1 - (self.c >> 16)) // size))
        self.a -= n * size
        return n


def _segments(data):
    """(bytes of a stripe, and where in it the movable dot goes to a new place: row and distance)"""
    piece, move, at = b"", None, 0
    while True:
        j = data.find(b"\xff", at)
        if j < 0:
            assert not data[at:].strip(b"\0") and not piece, "data after the last stripe"
            return
        piece += data[at:j]
        kind = data[j + 1]
        at = j + 2
        if kind == 0:
            piece += b"\xff"
        elif kind == 2:
            yield piece, move
            piece, move = b"", None
        elif kind == 6:
            *move, up = struct.unpack(">IBB", data[at:at + 6])
            assert up == 0
            at += 6
        else:
            raise AssertionError("marker FF %02X" % kind)


def jbig(head, data, height=None):
    """One plane as an array of dots, True = ink."""
    dl, d, planes, zero, width, tall, stripe, mx, my, _, options = struct.unpack(">4B3I4B", head)
    assert (dl, d, planes, zero, my) == (0, 0, 1, 0, 0) and not options & ~0x5C
    tall = height or tall
    two, typical_on = options & 0x40, options & 0x08
    coder, rows, typical, move = Arithmetic(), [], False, 0
    blank = bytearray(width + 8)                        # four dots of room on both sides
    up = up2 = blank
    for piece, moved in _segments(data):
        coder.start(piece)
        for y in range(min(stripe, tall - len(rows))):
            if moved and moved[0] == y:
                move = moved[1]
                assert move <= mx
            if typical_on:
                typical = typical if coder.bit(0x195 if two else 0x0E5) else not typical
                if typical:
                    rows.append(up)
                    up2 = up
                    continue
            row, x = bytearray(width + 8), 4
            while x < width + 4:
                free = (row[x - move] if x - move >= 4 else 0) if move else up[x + 2]
                if two:
                    cx = (row[x - 1] | row[x - 2] << 1 | row[x - 3] << 2 | row[x - 4] << 3 | free << 4 | up[x + 1] << 5 | up[x] << 6
                          | up[x - 1] << 7 | up[x - 2] << 8 | up[x - 3] << 9)
                else:
                    cx = (row[x - 1] | row[x - 2] << 1 | free << 2 | up[x + 1] << 3 | up[x] << 4 | up[x - 1] << 5 | up[x - 2] << 6
                          | up2[x + 1] << 7 | up2[x] << 8 | up2[x - 1] << 9)
                if not cx and not coder.guess[0]:       # blank paper: skip to where a dot comes into view
                    ahead = [a.find(1, x - 3) - 2 for a in ((up,) if two else (up, up2)) if a.find(1, x - 3) >= 0]
                    if move and row.find(1, max(4, x - move)) >= 0:
                        ahead.append(row.find(1, max(4, x - move)) + move)
                    n = coder.as_guessed(0, min(ahead + [width + 4]) - x)
                    if n:
                        x += n
                        continue
                row[x] = coder.bit(cx)
                x += 1
            rows.append(row)
            up2, up = up, row
    assert len(rows) == tall, "%d rows, not %d" % (len(rows), tall)
    return np.frombuffer(b"".join(rows), np.uint8).reshape(tall, width + 8)[:, 4:width + 4].astype(bool)


def _after(data, words):
    i = data.index(words)
    return data[:i], i + len(words)


def zjs(data):
    """ZjStream: records of size, type, items and data."""
    _, i = _after(data, b"JZJZ")
    sides, doc = [], None
    while True:
        size, kind, count, told, sign = struct.unpack(">3IH2s", data[i:i + 16])
        assert sign == b"ZZ" and size >= 16
        body, i, j, items = data[i + 16:i + size], i + size, 0, {}
        for _ in range(count):
            n, number, form, pad = struct.unpack(">IHBB", body[j:j + 8])
            items[number] = struct.unpack(">I", body[j + 8:j + 12])[0] if n == 12 else body[j + 12:j + n]
            assert pad == 0 and form == (1 if n == 12 else 4)
            j += n
        assert told in (0, j)
        rest = body[j:]
        if kind == 0:
            doc = items
        elif kind == 1:
            return doc, sides, data[i:]
        elif kind == 2:
            sides.append({"items": items, "inks": {}, "copies": items[4], "paper": items[3], "tray": items[5]})
            heads, parts, ink = {}, {}, K
        elif kind == 9:
            ink = items[20]
        elif kind == 4:
            heads[ink], parts[ink] = rest, []
        elif kind == 5:
            parts[ink].append(rest)
        elif kind == 12:                                # all inks together, 100 rows at a time
            ink = items[20]
            if 0x66 in items:
                heads[ink], parts[ink] = items[0x66], None
                sides[-1]["inks"][ink] = []
            else:
                sides[-1]["inks"][ink].append(jbig(heads[ink], rest, items.get(0x69, 100)))
        elif kind == 3:
            side = sides[-1]
            for ink, head in heads.items():
                side["inks"][ink] = np.vstack(side["inks"][ink]) if parts[ink] is None else jbig(head, b"".join(parts[ink]))
                assert side["inks"][ink].shape[0] == items_height(side["items"])
        else:
            assert kind in (6, 10), kind


def items_height(items):
    return items[13]


def xqx(data):
    setup, i = _after(data, b",XQX")
    sides, parts = [], []
    while True:
        kind, count = struct.unpack(">2I", data[i:i + 8])
        i += 8
        if kind == 7:
            parts.append(data[i:i + count])
            i += count
            continue
        items = {}
        for _ in range(count):
            number, size = struct.unpack(">2I", data[i:i + 8])
            items[number] = data[i + 8:i + 8 + size]
            i += 8 + size
        number = {k: struct.unpack(">I", v)[0] for k, v in items.items() if len(v) == 4}
        assert not count or number[0x80000001] == 0xDEADBEEF
        if kind == 2:
            assert data[i:i + 9] == UEL
            return setup, sides
        if kind == 3:
            page, parts, head = number, [], b""
        elif kind == 5 and 0x40000002 in items:
            head = items[0x40000002]
        elif kind == 4:
            picture = jbig(head, b"".join(parts))
            assert picture.shape == (page[0x2000000E], page[0x2000000D])
            sides.append({"inks": {K: picture}, "paper": page[0x20000001], "tray": page[0x20000006], "copies": 1})


def qpdl(data, height):
    """The format does not say how tall the picture is, so the reader has to be told."""
    setup, i = _after(data, b"ENTER LANGUAGE = QPDL\r\n")
    sides = []
    while data[i] != 9:
        kind = data[i]
        if kind == 0:
            dpi, copies, paper, w, h, tray, _, two = struct.unpack(">BHBHHBBB", data[i + 1:i + 12])
            assert dpi == 6
            sides.append({"inks": {}, "copies": copies, "paper": paper, "size": (w * 2, h * 2), "tray": tray, "two": two})
            head, heads, parts = b"", {}, {}
            i += 17
        elif kind == 0x13:
            i += 15
        elif kind == 0x14 and data[i + 1] == 0x10:
            i += 8
        elif kind == 0x14:
            head = data[i + 1:i + 21]
            i += 25
        elif kind == 0x0C:
            stripe, width, lines, ink, form, n = struct.unpack(">BHHBBI", data[i + 1:i + 12])
            body = data[i + 12:i + 8 + n]
            assert lines == 128 and struct.unpack(">I", data[i + 8 + n:i + 12 + n])[0] == sum(body)
            i += 12 + n
            if form == 0x15:
                rows = parts.setdefault(ink, [])
                assert stripe == len(rows)
                rows.append(jbig(head, body, min(128, height - 128 * stripe)))
            else:
                magic, size, part = struct.unpack(">3I", body[:12])
                assert form == 0x13 and magic == 0x39ABCDEF and size == len(body) - 32
                if part == 0:
                    heads[ink], parts[ink] = body[32:], b""
                else:
                    parts[ink] += body[32:]
                    if part == 0x02000000:
                        sides[-1]["inks"][ink] = jbig(heads[ink], parts[ink])
        else:
            assert kind == 1 and struct.unpack(">H", data[i + 1:i + 3])[0] == sides[-1]["copies"]
            for ink, rows in parts.items():
                if isinstance(rows, list):
                    sides[-1]["inks"][ink] = np.vstack(rows)
            i += 3
    assert data[i + 1:] == UEL
    return setup, sides


def hbpl(data):
    setup, i = _after(data, b"ENTER LANGUAGE=HBPL\r\n")
    sides = []
    while data[i:i + 9] != UEL:
        assert data[i] == 0x1B
        name, size = data[i + 1:i + 3], data[i + 3]
        body = data[i + 4:i + 4 + size]
        i += 4 + size
        if name == b"PS":
            w, h, _, total, paper, _, color, _, dpi, *sizes = struct.unpack("<4I4BH4I", body[:38])
            assert dpi == 600 and total == sum(sizes)
            sides.append({"inks": {}, "paper": paper, "color": color})
            for ink, n in zip((Y, M, C, K), sizes):
                if n:
                    sides[-1]["inks"][ink] = jbig(data[i:i + 20], data[i + 20:i + n])
                    assert sides[-1]["inks"][ink].shape == (h, w)
                    i += n
        else:
            assert name in (b"JP", b"DM", b"PE")
    return setup, sides


def lavaflow(data):
    setup, i = _after(data, b"ENTER LANGUAGE=LAVAFLOW\n")
    sides, now = [], {}
    while data[i:i + 9] != UEL:
        if data[i:i + 2] == b"\x1bE":
            i += 2
            continue
        m = re.compile(rb"\x1b([*&][a-z])(-?\d*)([A-Z])").match(data, i)
        assert m, data[i:i + 20]
        word, value = m.group(1) + m.group(3), int(m.group(2) or 0)
        i = m.end()
        if word in (b"*bV", b"*bW", b"*gW"):
            body = data[i:i + value]
            i += value
            if word == b"*bV" and value == 20:
                head, parts = body, []
            elif word != b"*gW":
                parts.append(body)
        elif word in (b"*xC", b"*xM", b"*xY", b"*xK"):
            ink = {b"C": C, b"M": M, b"Y": Y, b"K": K}[m.group(3)]
            now.setdefault("inks", {})[ink] = picture = jbig(head, b"".join(parts))
            assert picture.sum() == value and picture.shape == (now[b"*rT"], now[b"*rS"])
        elif word == b"*rC":
            sides.append({"inks": now.pop("inks"), "paper": now[b"&lA"], "tray": now[b"&lH"], "copies": now[b"&lX"], "two": now[b"&lS"]})
        else:
            now[word] = value
    return setup, sides


def opl(data):
    """The magicolor 2480MF: names and values in plain text, with pictures in between."""
    sides, i, now, inks = [], 0, {}, {}
    while i < len(data):
        m = re.compile(rb"([\w.]+)(?:#(\d+))?=").match(data, i)
        end = m.end() + int(m.group(2)) if m.group(2) else data.index(b";", m.end())
        name, value = m.group(1).decode(), data[m.end():end]
        assert data[end:end + 1] == b";"
        i = end + 1
        if name == "RasterObject.Planes":
            ink = {b"00FFFF": C, b"FF00FF": M, b"FFFF00": Y, b"000000": K}[value[:6]]
            inks[ink] = b""
        elif name == "RasterObject.Data":
            inks[ink] += value
        elif value == b"EndOfPage":
            sides.append({"inks": {k: jbig(v[:20], v[20:]) for k, v in inks.items()}, "paper": now["MediaSize"]})
            inks = {}
        else:
            now[name] = value.decode()
    return now, sides


def hiperc(data):
    setup, i = _after(data, b"ENTER LANGUAGE=HIPERC\n")
    sides, new = [], True
    while data[i:i + 9] != UEL:
        size, kind = struct.unpack(">2I", data[i:i + 8])
        body, i = data[i + 8:i + size], i + size
        if kind == 0:
            if new:
                sides.append({"inks": {}})
                new = False
            _, what, width, _, side, _, _, _, lines, band, _ = struct.unpack(">11I", body)
            sides[-1].update(planes=what >> 24, lines=lines, two=side)
            sides[-1]["inks"][(what >> 16 & 255) + 1] = b""
        elif kind == 1:
            four, ink, n = struct.unpack(">3I", body[:12])
            assert four == 4 and n == len(body) - 12 == width // 8 * band
            sides[-1]["inks"][(ink >> 24) + 1] += body[12:]
        else:
            assert (size, kind) == (8, 255)
            new = True
            inks = sides[-1]["inks"]
            assert len(inks) == sides[-1]["planes"]
            for ink, rows in inks.items():
                inks[ink] = np.unpackbits(np.frombuffer(rows, np.uint8)).reshape(-1, width).astype(bool)
                assert len(inks[ink]) == sides[-1]["lines"]
    return setup, sides


def oakt(data):
    i, sides, job = 0, [], {}
    while i < len(data):
        magic, size, kind = struct.unpack("<4s2I", data[i:i + 12])
        assert magic == b"OAKT" and size % 16 == 0
        body, i = data[i + 12:i + size], i + size
        if kind == 0x14:
            sides.append({"inks": {}})
        elif kind == 0x28:
            sides[-1]["tray"] = struct.unpack("<I", body[:4])[0]
        elif kind == 0x2A:
            sides[-1]["copies"], sides[-1]["two"] = struct.unpack("<2I", body[:8])
        elif kind == 0x2B:
            sides[-1]["paper"] = struct.unpack("<I", body[:4])[0]
        elif kind in (0x32, 0x33):
            sides[-1]["color"] = kind == 0x32
        elif kind == 0x3C:
            n, padded, _, top, plane, _ = struct.unpack("<6I", body[20:44])
            little = struct.unpack("<4B3I4B", body[:20])        # the JBIG header, with its numbers the other way round
            ink = (Y, M, C, K)[plane] if sides[-1]["color"] else K
            rows = sides[-1]["inks"].setdefault(ink, [])
            assert top == sum(map(len, rows)) and little[9] in (3, 8)
            rows.append(jbig(struct.pack(">4B3I4B", *little[:9], 3, little[10]), data[i:i + n]))
            i += padded
        elif kind == 0x17:
            sides[-1]["inks"] = {k: np.vstack(v) for k, v in sides[-1]["inks"].items()}
        elif kind == 0x0F:
            job["two"] = struct.unpack("<2I", body[:8])
        elif kind == 0x0A:
            job["title"] = body[:64].rstrip(b"\0")
        elif kind == 0x0B:
            assert i == len(data)
    return job, sides


def slx(data):
    assert data[:4] == b"\xa5SLX"
    i, sides = 4, []
    while i < len(data):
        size, kind, count, _, sign = struct.unpack(">3IHH", data[i:i + 16])
        assert sign == 0xA5A5
        body, i = data[i + 16:i + size], i + size
        if kind == 2:
            items = {struct.unpack(">H", body[j + 4:j + 6])[0]: struct.unpack(">I", body[j + 8:j + 12])[0] for j in range(0, 12 * count, 12)}
            planes = []
        elif kind == 4:
            head, parts = body, []
        elif kind == 5:
            parts.append(body)
        elif kind == 6:
            planes.append(jbig(head, b"".join(parts)))
        elif kind == 3:
            assert len(planes) == (4 if items[0x104] else 1) and planes[0].shape[0] == items[0x10A]
            sides.append({"inks": dict(zip((K, C, M, Y), planes)), "copies": items[0x101], "paper": items[0x100], "tray": items[0x102]})
        elif kind == 1:
            assert i == len(data)
    return sides
