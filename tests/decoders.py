"""Readers for printer languages, written from the published command formats.

These are kept apart from the encoders on purpose: nothing here imports
printglot.langs.  Each one turns printer data back into dots (True = ink), so a
test can compare what would land on paper with what the renderer drew.
"""
import re
import zlib
import base64

import numpy as np


def bits(data, width_bytes):
    a = np.frombuffer(data, np.uint8).reshape(-1, width_bytes)
    return np.unpackbits(a, axis=1).astype(bool)


def packbits(data, pos, need):
    """TIFF PackBits; returns (bytes, next position)."""
    out = bytearray()
    while len(out) < need:
        c = data[pos]
        pos += 1
        if c < 128:
            out += data[pos:pos + c + 1]
            pos += c + 1
        elif c > 128:
            out += data[pos:pos + 1] * (257 - c)
            pos += 1
    assert len(out) == need, "run crosses the end of a row"
    return bytes(out), pos


class Paper:
    """A growing sheet that dots are stamped onto."""

    def __init__(self, width, height=400):
        self.a = np.zeros((height, width), bool)

    def stamp(self, x, y, block):
        h, w = block.shape
        if y + h > self.a.shape[0]:
            self.a = np.vstack([self.a, np.zeros((y + h - self.a.shape[0] + 400, self.a.shape[1]), bool)])
        w = min(w, self.a.shape[1] - x)
        self.a[y:y + h, x:x + w] |= block[:, :w]


# ---------------------------------------------------------------- Epson ESC/P and IBM

DENSITY = {0: 60, 1: 120, 2: 120, 3: 240, 4: 80, 5: 72, 6: 90, 7: 144,      # ESC * modes of 8 dots
           32: 60, 33: 120, 38: 90, 39: 180, 40: 360}                        # and of 24 dots
NO_NEIGHBORS = (2, 3, 40)                        # "adjacent dot printing: no" in Epson's tables


def escp(data, dpi_x, width, pins, vertical=216, scale=1, other=False):
    """9-pin and 24-pin bit images: ESC *, ESC J, ESC C NUL, ESC K/L/Y/Z, LF, CR, FF.

    vertical is the unit of ESC J (216 or 180 per inch); scale is how many of
    those units one output row covers.  Like the real head, it drops a dot next to
    one just printed in the modes that cannot fire twice in a row.  With other=True
    it also accepts the setup commands that other people's drivers send.
    """
    pages, paper = [], Paper(width)
    x = y = 0
    i = 0
    line = 36 if vertical == 216 else 30
    n_bytes = pins // 8

    def image(n, raw, mode):
        nonlocal x
        size = 3 if mode >= 32 else 1
        assert size == n_bytes and DENSITY[mode] == dpi_x, "a mode for another head or density"
        assert n <= 8191, "ESC * takes at most 31 x 256 + 255 columns"
        col = np.unpackbits(np.frombuffer(raw, np.uint8).reshape(n, size), axis=1).T.astype(bool)
        pitch = 3 if vertical == 216 else 1
        for k in range(pins):
            row = y + k * pitch
            assert row % scale == 0, "dot row falls between output rows"
            dots = col[k].copy()
            if mode in NO_NEIGHBORS:
                for c in np.flatnonzero(dots):
                    if c and dots[c - 1]:
                        dots[c] = False
            if dots.any():
                paper.stamp(x, row // scale, dots[None])
        x += n

    while i < len(data):
        c = data[i]
        if c == 0x1B:
            k = data[i + 1:i + 2]
            if k == b"@":
                i += 2
            elif k == b"U":
                i += 3
            elif k == b"C":
                assert data[i + 2] == 0 or other
                i += 4 if data[i + 2] == 0 else 3
            elif k == b"J":
                y += data[i + 2]
                i += 3
            elif k == b"3":
                line = data[i + 2]
                i += 3
            elif k == b"2":
                line = 36 if vertical == 216 else 30
                i += 2
            elif k == b"*":
                mode, n = data[i + 2], data[i + 3] + 256 * data[i + 4]
                size = n * (3 if mode >= 32 else 1)
                image(n, data[i + 5:i + 5 + size], mode)
                i += 5 + size
            elif k in (b"K", b"L", b"Y", b"Z"):
                n = data[i + 2] + 256 * data[i + 3]
                image(n, data[i + 4:i + 4 + n], b"KLYZ".index(k))
                i += 4 + n
            elif other and k in b"PO":                  # 10 characters per inch; cancel bottom margin
                i += 2
            elif other and k in b"xlQN":                # quality; left, right and bottom margins
                i += 3
            elif other and k == b"$":                   # move to n/60 inch from the left
                at = (data[i + 2] + 256 * data[i + 3]) * dpi_x
                assert at % 60 == 0
                x = at // 60
                i += 4
            else:
                raise AssertionError("unknown command ESC %r at %d" % (k, i))
        elif c == 13:
            x = 0
            i += 1
        elif c == 10:
            y += line
            x = 0 if other else x
            i += 1
        elif c == 12:
            pages.append(paper.a)
            paper, x, y = Paper(width), 0, 0
            i += 1
        elif other and c in (0x11, 0x12):                # select printer, cancel condensed print
            i += 1
        else:
            raise AssertionError("stray byte %r at %d would print as text" % (data[i:i + 1], i))
    return pages


def escp2(data, dpi, width, other=False):
    """ESC/P 2 raster: returns pages as {color code: dots}.

    With other=True it also accepts the commands other people's drivers use to move around.
    """
    pages, sheets = [], {}
    x = y = line = 0
    color = 0
    i = 0
    unit = None
    page_len = None
    top = 0
    weave = graphics = False
    while i < len(data):
        c = data[i]
        if c == 0x1B:
            k = data[i + 1:i + 2]
            if k == b"@":
                weave = graphics = False
                i += 2
            elif k == b"(":
                op = data[i + 2:i + 3]
                n = data[i + 3] + 256 * data[i + 4]
                arg = data[i + 5:i + 5 + n]
                if op == b"U":
                    unit = arg[0]
                    assert 3600 // unit == dpi
                elif op == b"v":
                    y += arg[0] + 256 * arg[1]
                elif other and op == b"V":
                    assert top + arg[0] + 256 * arg[1] >= y, "raster mode cannot move up"
                    y = top + arg[0] + 256 * arg[1]
                elif op == b"C":
                    page_len = arg[0] + 256 * arg[1]
                elif op == b"c":
                    top, bottom = arg[0] + 256 * arg[1], arg[2] + 256 * arg[3]
                    assert (top == 0 or other) and bottom <= page_len
                elif op == b"G":
                    assert arg == b"\x01"
                    graphics, weave = True, False
                elif op == b"i":
                    assert (arg == b"\x01" or other) and graphics
                    weave = arg == b"\x01"
                else:
                    raise AssertionError(op)
                i += 5 + n
            elif k == b"r":
                color = data[i + 2]
                assert color in (0, 1, 2, 4)
                i += 3
            elif k == b".":
                comp, v, h, m = data[i + 2:i + 6]
                n = data[i + 6] + 256 * data[i + 7]
                assert graphics and (comp, v, h) == (1, unit, unit) and (n == width or other) and n <= 0x7FFF
                assert m == 1 if weave else m in (1, 8, 24), "a height Epson's manual does not allow"
                i += 8
                bw = (n + 7) // 8
                rows = []
                for _ in range(m):
                    r, i = packbits(data, i, bw)
                    rows.append(r)
                sheets.setdefault(color, Paper(width)).stamp(x, y, bits(b"".join(rows), bw)[:, :n])
                x += n
            elif other and k == b"+":                    # line feeds of n/360 inch
                assert data[i + 2] * dpi % 360 == 0
                line = data[i + 2] * dpi // 360
                i += 3
            elif other and k == b"U":
                i += 3
            elif other and k == b"\\":                   # move right
                x += data[i + 2] + 256 * data[i + 3]
                i += 4
            else:
                raise AssertionError(k)
        elif c == 13:
            x = 0
            i += 1
        elif other and c == 10:
            y += line
            i += 1
        elif c == 12:
            if sheets or not other:
                pages.append({k: v.a for k, v in sheets.items()})
            sheets, x, y = {}, 0, 0
            i += 1
        else:
            raise AssertionError("stray byte at %d" % i)
    return pages


# ---------------------------------------------------------------- Epson ESC/P-R

def escpr(data):
    """An Epson ESC/P-R job as (pages, commands).

    Pages are the RGB pixels of the printed area.  Commands are everything else, in
    order, so that two drivers can be compared without caring how rows were packed.
    """
    commands, pages = [], []
    size = page = None
    at = 0
    while at < len(data):
        if data[at:at + 5] == b"\0\0\0\x1b\x01":                # "exit packet mode"
            commands.append(data[at:at + 27])
            at += 27
            continue
        assert data[at] == 0x1B, "lost at byte %d: %r" % (at, data[at:at + 16])
        kind = data[at + 1:at + 2]
        if kind == b"@":
            commands.append(b"reset")
            at += 2
            continue
        if kind == b"(":                                        # mode switches: ESC ( R length data
            n = int.from_bytes(data[at + 3:at + 5], "little")
            mode = data[at + 5:at + 5 + n]
            assert data[at + 2:at + 3] == b"R" and mode in (b"\0REMOTE1", b"\0ESCPR"), mode
            commands.append(mode[1:])
            at += 5 + n
            while mode == b"\0REMOTE1" and data[at] != 0x1B:
                n = int.from_bytes(data[at + 2:at + 4], "little")
                commands.append((data[at:at + 2], data[at + 4:at + 4 + n]))
                at += 4 + n
            if mode == b"\0REMOTE1":
                assert data[at:at + 4] == b"\x1b\0\0\0"
                at += 4
            continue
        n = int.from_bytes(data[at + 2:at + 6], "little")
        name, body = data[at + 6:at + 10], data[at + 10:at + 10 + n]
        assert len(body) == n
        at += 10 + n
        if name != b"dsnd":
            commands.append((kind + name, body))
        if name == b"setj":
            assert n == 22
            size = int.from_bytes(body[16:20], "big"), int.from_bytes(body[12:16], "big")
        elif name == b"sttp":
            page = np.full(size + (3,), 255, np.uint8)
            pages.append(page)
        elif name == b"endp":
            page = None
        elif name == b"dsnd":
            x, y, packed, n = (int.from_bytes(body[a:b], "big") for a, b in ((0, 2), (2, 4), (4, 5), (5, 7)))
            row = body[7:]
            assert len(row) == n and kind == b"d" and packed in (0, 1)
            if packed:
                out, k = bytearray(), 0
                while k < n:                                    # runs count whole pixels of three bytes
                    c = row[k]
                    k += 1
                    if c < 128:
                        out += row[k:k + 3 * (c + 1)]
                        k += 3 * (c + 1)
                    else:
                        out += row[k:k + 3] * (257 - c)
                        k += 3
                assert k == n, "a run passes the end of the row"
                row = bytes(out)
            assert len(row) % 3 == 0 and x + len(row) // 3 <= size[1] and y < size[0]
            page[y, x:x + len(row) // 3] = np.frombuffer(row, np.uint8).reshape(-1, 3)
    assert page is None, "the last page was never finished"
    return pages, commands


# ---------------------------------------------------------------- HP DeskJet planes

def pcl3(data, planes):
    """DeskJet raster: returns pages as a list of planes in the order sent."""
    pages, rows = [], []
    i = 0
    rx = re.compile(rb"\x1b([&*])([a-z])(-?\d+)([A-Z])")
    while i < len(data):
        if data[i:i + 2] == b"\x1bE":
            i += 2
            continue
        if data[i] == 12:
            pages.append([np.array(r) for r in rows])
            i += 1
            continue
        if data[i:i + 4] == b"\x1b*rC":
            i += 4
            continue
        m = rx.match(data, i)
        assert m, data[i:i + 20]
        g, s, v, t = m.groups()
        v = int(v)
        i = m.end()
        k = g + s + t
        if k == b"*rS":
            w = v
        elif k == b"*rU":
            assert abs(v) == planes
        elif k == b"*rA":
            rows = [[] for _ in range(planes)]
            cur = 0
        elif k == b"*bM":
            assert v == 2
        elif k == b"*bY":
            for r in rows:
                r += [np.zeros(w, bool)] * v
        elif k in (b"*bV", b"*bW"):
            bw = (w + 7) // 8
            raw = packbits(data[i:i + v], 0, bw)[0] if v else bytes(bw)
            rows[cur].append(bits(raw, bw)[0][:w])
            i += v
            cur = 0 if t == b"W" else cur + 1
        elif k == b"&lH" and v == 0:                    # eject, which some drivers use for form feed
            pages.append([np.array(r) for r in rows])
    return pages


# ---------------------------------------------------------------- receipts

def escpos(data, width, pictures=None):
    """The dots of a receipt and the number of cuts.  Given a list as `pictures`, it reads a receipt with text and collects those."""
    out, i, cuts = [], 0, 0
    bw = (width + 7) // 8
    while i < len(data):
        if data[i:i + 2] == b"\x1b@":
            i += 2
        elif data[i:i + 3] == b"\x1dv0" and data[i + 3] < 4 and (pictures is not None or data[i + 3] == 0):
            x = data[i + 4] + 256 * data[i + 5]
            y = data[i + 6] + 256 * data[i + 7]
            assert x == bw and i + 8 + x * y <= len(data)
            dots = bits(data[i + 8:i + 8 + x * y], x)
            if pictures is None:
                out.append(dots)
            else:                                        # 1 is twice as wide, 2 twice as high, 3 both
                pictures.append(dots.repeat(1 + (data[i + 3] >> 1), 0).repeat(1 + (data[i + 3] & 1), 1))
            i += 8 + x * y
        elif pictures is not None and (data[i] == 10 or 32 <= data[i] < 127):
            i += 1
        elif pictures is not None and data[i:i + 3] == b"\x1dVA":
            cuts += 1
            i += 4
        elif data[i:i + 3] == b"\x1dVB":
            cuts += 1
            i += 4
        elif data[i:i + 2] == b"\x1bd":
            i += 3
        elif data[i:i + 2] == b"\x1bp":
            i += 5
        elif data[i:i + 2] == b"\x1b3":
            assert data[i + 2] == 24
            i += 3
        elif data[i:i + 2] == b"\x1b2":
            i += 2
        elif data[i:i + 3] == b"\x1b*\x21":
            n = data[i + 3] + 256 * data[i + 4]
            raw = np.frombuffer(data[i + 5:i + 5 + 3 * n], np.uint8).reshape(n, 3)
            out.append(np.unpackbits(raw, axis=1).T.astype(bool))
            i += 5 + 3 * n
            assert data[i] == 10
            i += 1
        else:
            raise AssertionError(data[i:i + 8])
    return np.vstack(out)[:, :width] if out else None, cuts


def star_raster(data, width):
    """Star raster mode: returns (pages of dots, page cut code, document cut code).

    Insists on the order in Star's CUPS driver: settings, then for each page a NUL,
    rows, ESC * r Y 1 NUL and ESC FF, and at the end EOT and ESC * r B.
    """
    m = re.match(rb"\x1b@\x1b\*rR\x1b\*rA\x1b\*rP0\0\x1b\*rF(\d+)\0\x1b\*rE(\d+)\0", data)
    i, pages = m.end(), []
    while data[i:i + 1] == b"\0":
        i += 1
        rows = []
        while data[i:i + 2] != b"\x1b\x0c":
            if data[i:i + 4] == b"\x1b*rY":
                j = data.index(b"\0", i)
                rows += [np.zeros(width, bool)] * int(data[i + 4:j])
                i = j + 1
            else:
                assert data[i:i + 1] == b"b"
                n = data[i + 1] + 256 * data[i + 2]
                raw = data[i + 3:i + 3 + n].ljust((width + 7) // 8, b"\0")
                rows.append(bits(raw, len(raw))[0][:width])
                i += 3 + n
        assert data[i - 6:i] == b"\x1b*rY1\0"
        pages.append(np.array(rows[:-1]))
        i += 2
    assert data[i:] == b"\x04\x1b*rB", "a job without EOT is never cut"
    return pages, m.group(1), m.group(2)


def star_prnt(data, width):
    """StarPRNT graphics blocks: ESC GS S 1 xL xH yL yH 0 data, then ESC d 3 to cut."""
    assert data.startswith(b"\x1b@")
    i, pages, part = 2, [], []
    while i < len(data):
        if data[i:i + 4] == b"\x1b\x1dS\x01":
            x, y = data[i + 4] + 256 * data[i + 5], data[i + 6] + 256 * data[i + 7]
            assert data[i + 8] == 0 and x == (width + 7) // 8
            part.append(bits(data[i + 9:i + 9 + x * y], x)[:, :width])
            i += 9 + x * y
        else:
            assert data[i:i + 3] == b"\x1bd\x03"
            pages.append(np.vstack(part))
            part = []
            i += 3
    return pages


# ---------------------------------------------------------------- labels

def zpl(data):
    """Returns [(dots, copies)] from ^GFA fields, plain, compressed or Z64."""
    out = []
    for lab in re.findall(rb"\^XA(.*?)\^XZ", data, re.S):
        w = int(re.search(rb"\^PW(\d+)", lab).group(1))
        h = int(re.search(rb"\^LL(\d+)", lab).group(1))
        n = int(re.search(rb"\^PQ(\d+)", lab).group(1))
        dots = np.zeros((h, w), bool)
        for m in re.finditer(rb"\^FO0,(\d+)\^GFA,(\d+),(\d+),(\d+),(.*?)\^FS", lab, re.S):
            y, count, total, bw = map(int, m.group(1, 2, 3, 4))
            assert count == total <= 99999, "the ZPL II manual allows 1 to 99999 bytes"
            raw = _zpl_field(m.group(5), bw)
            assert len(raw) == total
            part = bits(raw, bw)[:, :w]
            dots[y:y + len(part)] = part
        out.append((dots, n))
    return out


def zpl_stored(data):
    """Labels sent as a stored picture (~DG) and then recalled, the way CUPS does it."""
    out = []
    for m in re.finditer(rb"~DGR:\w+\.GRF,(\d+),(\d+),\n(.*?)\^XA(.*?)\^XZ", data, re.S):
        total, bw = int(m.group(1)), int(m.group(2))
        raw = _zpl_field(m.group(3).replace(b"\n", b""), bw)
        assert len(raw) == total and b"^XGR:" in m.group(4)
        out.append(bits(raw, bw))
    return out


def _zpl_field(body, bw):
    if body.startswith(b":Z64:"):
        b64, crc = body[5:].split(b":")
        c = 0
        for b in b64:                               # CRC-16/XMODEM, bit by bit
            for k in range(8):
                bit = (b >> (7 - k) & 1) ^ (c >> 15 & 1)
                c = (c << 1) & 0xFFFF
                if bit:
                    c ^= 0x1021
        assert c == int(crc, 16)
        return zlib.decompress(base64.b64decode(b64))
    rows, cur, rep = [], "", 0
    for ch in body.decode("ascii"):
        if ch == ":":
            assert not cur
            rows.append(rows[-1])
        elif ch in ",!":
            rows.append(cur + ("0" if ch == "," else "F") * (bw * 2 - len(cur)))
            cur = ""
        elif "G" <= ch <= "Y":
            rep += ord(ch) - 70
            continue
        elif "g" <= ch <= "z":
            rep += 20 * (ord(ch) - 102)
            continue
        else:
            cur += ch * (rep or 1)
        rep = 0
        if len(cur) == bw * 2:
            rows.append(cur)
            cur = ""
        assert len(cur) < bw * 2
    return bytes.fromhex("".join(rows))


def epl2(data, height=None):
    """One label of GWx,y,bytes,rows graphics; 0 means ink.  Returns (dots, what follows)."""
    w = int(re.search(rb"\nq(\d+)\n", data).group(1))
    h = height or int(re.search(rb"\nQ(\d+),", data).group(1))
    dots = np.zeros((h, w), bool)
    i = data.index(b"GW")
    rx = re.compile(rb"GW0,(\d+),(\d+),(\d+)\n")
    while True:
        m = rx.match(data, i)
        if not m:
            return dots, data[i:]
        y, bw, n = map(int, m.groups())
        i = m.end()
        dots[y:y + n] = ~bits(data[i:i + bw * n], bw)[:, :w]
        i += bw * n
        assert data[i:i + 1] == b"\n"
        i += 1


def cpcl(data):
    """Labels of CG width height x y graphics: returns (dots, copies)."""
    out, i = [], 0
    head = re.compile(rb"! 0 \d+ \d+ (\d+) (\d+)\r\nPAGE-WIDTH (\d+)\r\n(?:PAGE-HEIGHT \d+\r\n)?")
    block = re.compile(rb"CG (\d+) (\d+) (\d+) (\d+) ")
    while i < len(data):
        m = head.match(data, i)
        assert m, data[i:i + 40]
        h, copies, w = map(int, m.groups())
        dots, i = np.zeros((h, w), bool), m.end()
        while True:
            m = block.match(data, i)
            if not m:
                break
            bw, n, x, y = map(int, m.groups())
            i = m.end()
            assert x == 0
            dots[y:y + n] = bits(data[i:i + bw * n], bw)[:, :w]
            i += bw * n
            assert data[i:i + 2] == b"\r\n"
            i += 2
        end = data.index(b"PRINT\r\n", i) + 7
        out.append((dots, copies))
        i = end
    return out


def pcx(data):
    """A one-bit PCX picture: (dots, bytes used)."""
    assert data[0] == 10 and data[2] == 1 and data[3] == 1 and data[65] == 1
    x0, y0, x1, y1 = (int.from_bytes(data[k:k + 2], "little") for k in (4, 6, 8, 10))
    width, height, row = x1 - x0 + 1, y1 - y0 + 1, int.from_bytes(data[66:68], "little")
    assert row % 2 == 0 and row * 8 >= width
    out, at = bytearray(), 128
    while len(out) < row * height:
        b, at = data[at], at + 1
        if b >= 0xC0:
            assert len(out) // row == (len(out) + b - 0xC0 - 1) // row, "a run crosses into the next row"
            out += data[at:at + 1] * (b - 0xC0)
            at += 1
        else:
            out.append(b)
    a = np.unpackbits(np.frombuffer(bytes(out), np.uint8).reshape(height, row), axis=1)
    assert a[:, width:].all(), "the padding at the end of a row is not white"
    return a[:, :width] == 0, at


def dpl(data):
    """Datamax labels: [(dots, copies)] and every command that is not a picture."""
    labels, commands, pictures = [], [], {}
    while data.lstrip(b"\0"):                                # some drivers send zeros first to wake the printer
        data = data.lstrip(b"\0")
        assert data[:1] == b"\x02", data[:20]
        line, data = data[1:].split(b"\r", 1)
        commands.append(line)
        if line[:2] == b"ID":                               # load a picture into memory
            assert line[2:3] == b"P"
            pictures[line[3:]], used = pcx(data)
            data = data[used:]
            assert data[:1] == b"\r"
            data = data[1:]
        elif line == b"L":                                  # a label: plain lines up to E
            copies, dots = 1, None
            while True:
                line, data = data.split(b"\r", 1)
                commands.append(line)
                if line[:1] == b"Q":
                    copies = int(line[1:])
                elif line[:1] == b"1":                      # picture, at row 0 and column 0 of the label
                    assert line[:15] == b"1Y1100000000000"
                    dots = pictures[line[15:]]
                elif line == b"E":
                    break
                else:
                    assert line in (b"D11", b"R0000", b"A2"), line
            labels.append((dots, copies))
        elif line[:3] == b"xDG":
            del pictures[line[3:]]
    assert not pictures, "a picture stays in the printer's memory"
    return labels, commands


def framed(data, pattern, invert):
    """Binary bitmap after a textual header; pattern groups are (width bytes, height)."""
    m = re.search(pattern, data)
    w, h = int(m.group(1)), int(m.group(2))
    raw = data[m.end():m.end() + w * h]
    assert len(raw) == w * h
    b = bits(raw, w)
    return (~b if invert else b), data[m.end() + w * h:]


def brother(data, head_bytes):
    """Brother QL and P-touch raster: returns [(dots as printed, info bytes)]."""
    labels, rows, info, i = [], [], None, 0
    tiff = False
    while i < len(data):
        c = data[i]
        if c == 0:
            i += 1
        elif c == 0x1B:
            k = data[i + 1:i + 3]
            if k[:1] == b"@":
                i += 2
            elif k == b"iz":
                info = data[i + 3:i + 13]
                i += 13
            elif k == b"id":
                i += 5
            elif k in (b"ia", b"iM", b"iA", b"iK", b"i!"):
                i += 4
            else:
                raise AssertionError(k)
        elif c == 0x4D:
            tiff = data[i + 1] == 2
            i += 2
        elif c == 0x67:
            n = data[i + 2]
            assert n == head_bytes
            rows.append(data[i + 3:i + 3 + n])
            i += 3 + n
        elif c == 0x47:
            n = data[i + 1] + 256 * data[i + 2]
            raw = data[i + 3:i + 3 + n]
            rows.append(packbits(raw, 0, head_bytes)[0] if tiff else raw)
            i += 3 + n
        elif c == 0x5A:
            rows.append(bytes(head_bytes))
            i += 1
        elif c in (0x0C, 0x1A):
            a = bits(b"".join(rows), head_bytes)[:, ::-1]
            assert int.from_bytes(info[4:8], "little") == len(rows)
            labels.append((a, info))
            rows = []
            i += 1
        else:
            raise AssertionError((c, i))
    return labels


def dymo(data, other=False):
    """LabelWriter rows.  With other=True it accepts blank-row skips and roll selection too."""
    labels, rows, i, n = [], [], 0, None
    while i < len(data):
        if data[i] == 0x1B:
            k = data[i + 1:i + 2]
            if k == b"\x1b":
                i += 1
                continue
            if k == b"D":
                n = data[i + 2]
                i += 3
            elif k == b"B":
                i += 3
            elif k == b"L":
                length = data[i + 2] * 256 + data[i + 3]
                i += 4
            elif other and k == b"q":                    # left or right roll
                i += 3
            elif other and k == b"f":                    # skip rows
                assert data[i + 2] == 1
                rows += [bytes(n)] * data[i + 3]
                i += 4
            elif k == b"E":
                assert len(rows) == length or (other and len(rows) <= length)
                labels.append(bits(b"".join(rows), n))
                rows = []
                i += 2
            elif k in (b"@", b"e"):
                i += 2
            else:
                raise AssertionError(k)
        else:
            assert data[i] == 0x16
            rows.append(data[i + 1:i + 1 + n])
            i += 1 + n
    return labels


# ---------------------------------------------------------------- plotters and text

def hpgl(data, dpi, width, height):
    """Replay pen strokes onto a grid of dots."""
    a = np.zeros((height, width), bool)
    unit = 1016.0 / dpi
    x = y = 0
    travel = 0.0
    for op, args in re.findall(rb"([A-Z]{2})([-\d,]*);", data):
        if op in (b"PU", b"PD") and args:
            nx, ny = map(int, args.split(b","))
            travel += abs(nx - x) + abs(ny - y)
            if op == b"PD":
                assert ny == y, "strokes are horizontal"
                lo, hi = sorted((x, nx))
                a[height - 1 - int(y / unit), int(round(lo / unit)):int(round(hi / unit))] = True
            x, y = nx, ny
    return a, travel


def baudot(data, ita2=False):
    letters = " E\nA SIU\rDRJNFCKTZLWHYPQOBG MXV "
    figures = (" 3\n- '87\r 4 ,!:(5+)2 6019?& ./= " if ita2 else " 3\n- \a87\r$4',!:(5\")2#6019?& ./; ")
    out, shift = [], False
    for c in data:
        assert c < 32
        if c == 31:
            shift = False
        elif c == 27:
            shift = True
        elif c:
            out.append((figures if shift else letters)[c])
            if c == 4:
                shift = False                       # worst case: a machine that unshifts on space
    return "".join(out).replace("\r", "")


def braille(text):
    """Grade 1 ASCII braille back to print, for the characters the tests use."""
    marks = {"1": ",", "2": ";", "3": ":", "4": ".", "6": "!", "8": "?", "'": "'", "-": "-"}
    out = []
    for word in re.split(r"(\s+)", text):
        i, num, caps = 0, False, False
        if word.startswith(",,"):
            caps, i = True, 2
        while i < len(word):
            c = word[i]
            if c == "#":
                num = True
            elif c == ",":
                out.append(word[i + 1])
                i += 1
                num = False
            elif c == ";":
                num = False
            elif c.isalpha():
                out.append("JABCDEFGHI".index(c).__str__() if num else (c if caps else c.lower()))
            elif c in marks:
                out.append(marks[c])
                num = num and c in "14"
            else:
                out.append(c)
            i += 1
    return "".join(out)
