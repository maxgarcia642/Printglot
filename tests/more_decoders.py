"""Decoders for pocket, ticket and tape printers, written from the notes on their formats.

They share no code with the encoders.  Those for two-way printers are small stand-ins: they
take the messages one by one, answer as the real thing would, and keep the page they were sent.
"""
import base64
import io
import re
import struct
import xml.etree.ElementTree as ET
import zlib

import numpy as np
from PIL import Image


def rows(data, wide, lsb=False):
    a = np.frombuffer(data, np.uint8).reshape(-1, wide)
    return np.unpackbits(a, axis=1, bitorder="little" if lsb else "big").astype(bool)


# ---------------------------------------------------------------- cat printers

def crc8(data):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c << 1) ^ 0x107 if c & 0x80 else c << 1
    return c & 0xFF


def cat_frames(data, head=b"\x51\x78"):
    """[(command, payload)] of a stream that holds nothing else."""
    i, out = 0, []
    while i < len(data):
        assert data[i:i + 2] == head, (i, data[i:i + 8])
        cmd, zero, n = data[i + 2], data[i + 3], data[i + 4] | data[i + 5] << 8
        body = data[i + 6:i + 6 + n]
        assert zero == 0 and len(body) == n and data[i + 6 + n] == crc8(body) and data[i + 7 + n] == 0xFF
        out.append((cmd, body))
        i += 8 + n
    return out


def cat(data, dots):
    page, fed = [], 0
    for cmd, body in cat_frames(data):
        if cmd == 0xA2:
            assert len(body) == dots // 8
            page.append(rows(body, len(body), lsb=True)[0])
        elif cmd == 0xBF:
            line = np.concatenate([np.full(b & 0x7F, bool(b & 0x80)) for b in body])
            assert len(line) == dots
            page.append(line)
        elif cmd == 0xA1:
            fed += body[0] | body[1] << 8
    return np.array(page), fed


class MXW01:
    """The 22 21 kind: commands on one channel, the picture on another."""

    def __init__(self, trouble=0):
        self.trouble, self.picture, self.lines, self.pages, self.log = trouble, b"", 0, [], []

    def hear(self, data, lane=""):
        if lane == "data":
            self.picture += data
            return b""
        out = b""
        for cmd, body in cat_frames(data, b"\x22\x21"):
            self.log.append(cmd)
            if cmd == 0xA1:
                state = bytes(12) + bytes((1 if self.trouble else 0, self.trouble)) + b"\0"
                out += b"\x22\x21\xa1\x03" + struct.pack("<H", len(state)) + state + b"\xff"
            elif cmd == 0xA9:
                self.lines, self.picture = struct.unpack("<H", body[:2])[0], b""
                assert body[2:] == b"\x30\0"
                out += b"\x22\x21\xa9\0\1\0\0\xff"
            elif cmd == 0xAD:
                assert len(self.picture) == self.lines * 48 >= 90 * 48
                self.pages.append(rows(self.picture, 48, lsb=True))
                out += b"\x22\x21\xaa\0\1\0\0\xff"
        return out


# ---------------------------------------------------------------- Niimbot

def niimbot_messages(data):
    i, out = 0, []
    while i < len(data):
        if data[i] == 3 and data[i + 1:i + 4] == b"\x55\x55\xc1":
            i += 1
        assert data[i:i + 2] == b"\x55\x55", (i, data[i:i + 8])
        n = data[i + 3]
        body = data[i + 2:i + 4 + n]
        check = 0
        for b in body:
            check ^= b
        assert data[i + 4 + n] == check and data[i + 5 + n:i + 7 + n] == b"\xaa\xaa"
        out.append((data[i + 2], data[i + 4:i + 4 + n]))
        i += 7 + n
    return out


def niimbot_reply(cmd, body):
    check = cmd ^ len(body)
    for b in body:
        check ^= b
    return b"\x55\x55" + bytes((cmd, len(body))) + body + bytes((check,)) + b"\xaa\xaa"


class NiimbotPrinter:
    """Answers like a label maker and refuses messages that come in the wrong order."""
    REPLY = {0xC1: 0xC2, 0x21: 0x31, 0x23: 0x33, 0x01: 0x02, 0x20: 0x30, 0x03: 0x04, 0x13: 0x14, 0x15: 0x16, 0xE3: 0xE4, 0xF3: 0xF4}

    def __init__(self, head=384, answers=True, counts=True):
        self.head, self.answers, self.counts, self.deaf = head, answers, counts, False
        self.pages, self.copies, self.settings, self.log = [], [], {}, []
        self.total = 0
        self.page = None
        self.asked = 0
        self.buf = b""

    def hear(self, data, lane=""):
        self.buf += data
        out = b""
        while True:
            if self.buf[:1] == b"\3":
                self.buf = self.buf[1:]
            if len(self.buf) < 7 or len(self.buf) < 7 + self.buf[3]:
                return out if self.answers else b""
            n = 7 + self.buf[3]
            (cmd, body), = niimbot_messages(self.buf[:n])
            self.buf = self.buf[n:]
            out += self.one(cmd, body)

    def one(self, cmd, body):
        self.log.append(cmd)
        if self.deaf:                                    # some swallow the first message after the start
            self.deaf = False
            if cmd != 0x01:
                return b""
        if cmd == 0x01:
            self.total = struct.unpack(">H", body[:2])[0] if len(body) > 1 else 0
            self.deaf = len(body) == 9
        elif cmd in (0x21, 0x23):
            self.settings[cmd] = body[0]
        elif cmd == 0x13:
            size = struct.unpack(">H", body[:2])[0], struct.unpack(">H", body[2:4])[0] if len(body) > 2 else self.head
            self.page = np.zeros(size, bool)
            self.count = struct.unpack(">H", body[4:6])[0] if len(body) > 4 else 1
        elif cmd == 0x15:
            self.count = struct.unpack(">H", body)[0]
        elif cmd == 0x84:
            y, n = struct.unpack(">HB", body)
            assert y + n <= len(self.page)
        elif cmd == 0x85:
            y, n = struct.unpack(">H", body[:2])[0], body[5]
            line = rows(body[6:], len(body) - 6)[0]
            third = self.head // 24
            if self.counts and body[2:] and (body[2], body[3] | body[4] << 8) != (0, line.sum()):
                assert list(body[2:5]) == [int(line[k * third * 8:(k + 1) * third * 8].sum()) for k in range(3)]
            self.page[y:y + n] = line[:self.page.shape[1]]
        elif cmd == 0xE3:
            self.pages.append(self.page)
            self.copies.append(self.count)
        elif cmd == 0xA3:
            self.asked += 1                              # the first answers say that it is still printing
            done = sum(self.copies) if self.asked % 3 == 0 else 0
            return niimbot_reply(0xB3, struct.pack(">HBB", done, 100, 100))
        return niimbot_reply(self.REPLY[cmd], b"\1") if cmd in self.REPLY else b""


# ---------------------------------------------------------------- the bit-image kinds

def bit_images(data):
    """Every GS v 0 picture in a stream, joined; and what stood between them."""
    page, rest, i = [], b"", 0
    while i < len(data):
        if data[i:i + 4] == b"\x1dv0\0":
            w, h = struct.unpack("<HH", data[i + 4:i + 8])
            page.append(rows(data[i + 8:i + 8 + w * h], w))
            i += 8 + w * h
        else:
            rest += data[i:i + 1]
            i += 1
    return np.vstack(page), rest


def paperang(data):
    """Messages with their checksum; the first one changes the key."""
    key, i, page, seen = 0x35769521, 0, b"", []
    while i < len(data):
        start, cmd, index, n = struct.unpack("<BBBH", data[i:i + 5])
        body = data[i + 5:i + 5 + n]
        assert start == 2 and data[i + 9 + n] == 3
        assert struct.unpack("<I", data[i + 5 + n:i + 9 + n])[0] == zlib.crc32(body, key)
        if cmd == 24:
            key ^= struct.unpack("<I", body)[0]
        elif cmd == 0:
            page += body
        seen.append(cmd)
        i += 10 + n
    return page, seen


class InstaxPrinter:
    def __init__(self, film_left=10):
        self.pictures, self.film, self.buf, self.jpeg, self.size = [], film_left, b"", b"", 0

    def hear(self, data, lane=""):
        self.buf += data
        out = b""
        while len(self.buf) >= 7:
            size = struct.unpack(">H", self.buf[2:4])[0]
            if len(self.buf) < size:
                break
            m, self.buf = self.buf[:size], self.buf[size:]
            assert m[:2] == b"Ab" and sum(m) & 255 == 255
            op, body, state = struct.unpack(">H", m[4:6])[0], m[6:-1], 0
            if op == 0x1000:
                assert body[:4] == b"\2\0\0\0"
                self.size, self.jpeg, self.next = struct.unpack(">I", body[4:])[0], b"", 0
            elif op == 0x1001:
                assert struct.unpack(">I", body[:4])[0] == self.next and len(body) - 4 in (900, 1808)
                self.next += 1
                self.jpeg += body[4:]
            elif op == 0x1080:
                if self.film < 1:
                    state = 0xB2
                else:
                    self.film -= 1
                    self.pictures.append(Image.open(io.BytesIO(self.jpeg[:self.size])))
                    self.pictures[-1].load()
            answer = b"aB" + struct.pack(">HHB", 8, op, state)
            out += answer + bytes((255 - sum(answer) & 255,))
        return out


# ---------------------------------------------------------------- tickets and labels

def fgl(data, height, width):
    """[(page, cut)]: columns of eight dots, top dot highest, placed by row and column."""
    out, page, i, at = [], np.zeros((height, width), bool), 0, (0, 0)
    while i < len(data):
        m = re.compile(rb"<(RC(\d+),(\d+)|G(\d+)|p|q|lve(-?\d+))>").match(data, i)
        assert m, data[i:i + 20]
        i = m.end()
        if m.group(2):
            at = int(m.group(2)), int(m.group(3))
        elif m.group(4):
            n = int(m.group(4))
            strip = np.unpackbits(np.frombuffer(data[i:i + n], np.uint8)[None, :], axis=0).astype(bool)
            page[at[0]:at[0] + 8, at[1]:at[1] + n] |= strip[:max(0, height - at[0])]
            i += n
        elif m.group(1) in (b"p", b"q"):
            out.append((page, m.group(1) == b"p"))
            page = np.zeros((height, width), bool)
    return out


def tpcl(data, height):
    """{ ... |} commands.  Returns ([page], [settings of each XS])."""
    pages, issues, i, size = [], [], 0, None
    page = None
    while i < len(data):
        if data[i] in b"\r\n":
            i += 1
            continue
        assert data[i:i + 1] == b"{", data[i:i + 20]
        if data[i + 1:i + 4] == b"SG;":
            m = re.compile(rb"\{SG;(\d{4}),(\d{4})(D?),(\d{4}),(\d{4}),(\d),").match(data, i)
            x, y, unit, w, h, mode = int(m[1]), int(m[2]), m[3], int(m[4]), int(m[5]), int(m[6])
            assert x == 0 and (y == 0 or unit == b"D") and w % 8 == 0
            i = m.end()
            if mode == 1:
                got = rows(data[i:i + w // 8 * h], w // 8)
                i += w // 8 * h
            else:
                assert mode == 3
                n = struct.unpack(">H", data[i:i + 2])[0]
                got = _topix(data[i + 2:i + 2 + n], w // 8)
                i += 2 + n
            page[y:y + len(got), :w] = got[:, :page.shape[1]]
            assert data[i:i + 2] == b"|}", data[i:i + 10]
            i += 2
            continue
        end = data.index(b"|}", i)
        cmd = data[i + 1:end]
        i = end + 2
        if cmd[:1] == b"D":
            size = [int(v) for v in cmd[1:].split(b",")]
        elif cmd == b"C":
            page = np.zeros((height, 4096), bool)
        elif cmd[:3] == b"XS;":
            pages.append(page)
            issues.append((size, cmd.decode()))
    return pages, issues


def _topix(data, wide):
    prev, out, i = np.zeros(512, np.uint8), [], 0
    bit = lambda b, k: b >> (7 - k) & 1
    while i < len(data):
        line = np.zeros(512, np.uint8)
        top = data[i]
        i += 1
        for a in range(8):
            if bit(top, a):
                mid = data[i]
                i += 1
                assert mid
                for b in range(8):
                    if bit(mid, b):
                        low = data[i]
                        i += 1
                        assert low
                        for c in range(8):
                            if bit(low, c):
                                line[a * 64 + b * 8 + c] = data[i]
                                i += 1
        prev = prev ^ line
        assert not prev[wide:].any()
        out.append(np.unpackbits(prev[:wide]).astype(bool))
    return np.array(out)


def jscript(data):
    """cab: pictures loaded by name, then labels that show them.  [(picture, size line, copies, cut)]"""
    store, out, i = {}, [], 0
    size, shown, cut = None, None, False
    while i < len(data):
        end = data.index(b"\n", i)
        line = data[i:end].rstrip(b"\r")
        i = end + 1
        if line.startswith(b"d BMP;"):
            assert data[i:i + 2] == b"\x1b."
            i += 2
            raw = bytearray()
            while True:
                j = data.index(b"\x1b", i)
                raw += data[i:j]
                i = j + 2
                if data[j + 1:j + 2] == b".":
                    break
                assert data[j + 1:j + 2] == b"\x1b"
                raw += b"\x1b"
            i = data.index(b"\n", i) + 1
            im = Image.open(io.BytesIO(bytes(raw)))
            store[line[6:]] = ~np.asarray(im.convert("1"), bool)
        elif line == b"m m":
            pass                                         # millimeters from here on
        elif line == b"J":
            size, shown, cut = None, None, False
        elif line[:2] == b"S ":
            size = line[2:].decode()
        elif line[:2] == b"C ":
            cut = True
        elif line[:2] == b"I ":
            place, name = line[2:].split(b";")
            assert place == b"0,0,0"
            shown = store[name]
        elif line[:2] == b"A ":
            out.append((shown, size, int(line[2:]), cut))
        else:
            assert re.match(rb"^(H \d+(,-?\d+)?|e IMG;\w+)$", line), line
    return out


def ipl(data):
    """Intermec: blocks between STX and ETX, with the picture as numbered runs."""
    blocks = re.findall(rb"\x02([^\x03]*)\x03", data, re.S)
    assert b"".join(b"\x02" + b + b"\x03" for b in blocks) == data and max(map(len, blocks)) <= 253
    pages, graphic = [], None
    for b in blocks:
        if b.startswith(b"\x1bE") and b.endswith(b"\x18"):
            graphic = b""
        elif b == b"\x17":
            assert graphic.startswith(b"\x1bg0")
            pages.append(_ipl_picture(graphic[3:]))
            graphic = None
        elif graphic is not None:
            graphic += b
    return pages


def _ipl_picture(d, empty=False):
    def number(i):
        if d[i] & 0x80:
            return d[i] & 0x7F, i + 1
        assert d[i] & 0x40
        return (d[i] & 0x3F) << 7 | d[i + 1] & 0x7F, i + 2
    i, lines, line, wide = 0, [], None, 0
    while d[i] != 0x28:
        c = d[i]
        i += 1
        if c == 0x21:
            _, i = number(i)
            last, i = number(i)
            wide = last + 1
            line = []
        elif c in (0x25, 0x26):
            black = c == 0x25
            while d[i] >= 0x40:
                n, i = number(i)
                line += [black] * n
                black = not black
        elif c == 0x27:
            while d[i] & 0x80:
                line += [bool(d[i] >> k & 1) for k in range(7)]
                i += 1
        elif c == 0x22:
            assert (line or empty) and not any(line[wide:])
            lines.append((line + [False] * wide)[:wide])
            line = []
        elif c == 0x24:
            n, i = number(i)
            lines += [lines[-1]] * n
        else:
            raise AssertionError(hex(c))
    assert i == len(d) - 1
    return np.array(lines, bool)


def dymo_tape(data):
    """LabelManager: SYN and a line of bytes at a time.  Returns (picture, blank lines after it)."""
    i, wide, page, blank, asked = 0, 0, [], 0, 0
    while i < len(data):
        if data[i] == 0x16:
            if wide:
                page.append(rows(data[i + 1:i + 1 + wide], wide)[0])
            else:
                blank += 1
            i += 1 + wide
            continue
        assert data[i] == 0x1B
        c = data[i + 1:i + 2]
        if c == b"A":
            asked += 1
            i += 2
        elif c == b"E":
            i += 2
        else:
            assert c in b"BCD"
            if c == b"D":
                wide = data[i + 2]
            i += 3
    return np.array(page), blank, asked


class LetraTagPrinter:
    """Takes a label in numbered pieces, checks the frame and answers ESC R."""

    def __init__(self, result=0):
        self.head, self.body, self.labels, self.result, self.count = None, b"", [], result, 0

    def hear(self, data, lane=""):
        if self.head is None:
            assert data[:4] == b"\xff\xf0\x12\x34" and len(data) == 9 and sum(data[:8]) & 255 == data[8]
            self.head, self.body, self.count = struct.unpack("<I", data[4:8])[0], b"", 0
            return b""
        assert data[0] == (self.count + 1 if self.count >= 27 else self.count) and len(data) <= 503
        self.count += 1
        self.body += data[1:]
        if len(self.body) < self.head:
            return b""
        assert self.body[-2:] == b"\x12\x34" and len(self.body) == self.head + 2
        b, self.head = self.body[:-2], None
        assert b[:6] == b"\x1bs\x9a\x02\0\0" and b[6:10] == b"\x1bD\1\2" and b[-6:] == b"\x1bE\x1bA\x1bQ"
        w, h = struct.unpack("<II", b[10:18])
        assert h == 32
        a = np.frombuffer(b[18:-6], np.uint8).reshape(w, 4)
        label = np.zeros((30, w), bool)                  # as somebody reads it: y down, x along the tape
        for y in range(30):
            q = y + 1
            label[y] = a[:, 3 - q // 8] >> (7 - q % 8) & 1
        self.labels.append(label)
        return b"\x1bR\1" + bytes((0x1B, 0x52, self.result))


# ---------------------------------------------------------------- old Apple printers, Graphtec, ePOS

def imagewriter(data, dpi, pins, width, twice=False, home=False):
    """ImageWriter and C.Itoh 8510 jobs as pages of dots (pin 1 is the lowest bit).  Lines are 1/6 inch until told otherwise.

    twice: a second pass over the same line stands for the rows in between, as Ghostscript does it for the 8510.
    home: a line feed also takes the print head back to the left, on which Ghostscript relies since version 10.06.
    """
    unit = dpi[1] / 144.0                                # rows for each 1/144 inch of paper feed
    pages, page, y, x, pitch, i, passes = [], {}, 0.0, 0, 24, 0, 0

    def put(cols):
        nonlocal x
        low = int(twice and passes % 2)
        for col in cols:
            for p in range(pins):
                if col[p // 8] >> p % 8 & 1:
                    page[(int(round(y * unit)) + low + p * (dpi[1] // (216 if pins == 24 else 72)), x)] = True
            x += 1

    def flush():
        nonlocal page, y, x
        a = np.zeros((int(11 * dpi[1]), width), bool)
        for (r, c) in page:
            if r < a.shape[0] and c < width:
                a[r, c] = True
        pages.append(a)
        page, y, x = {}, 0.0, 0
    step = pins // 8
    while i < len(data):
        b = data[i]
        if b == 0x0D:
            x, i, passes = 0, i + 1, passes + 1
        elif b == 0x0A:
            y, i, passes = y + pitch, i + 1, 0
            x = 0 if home else x
        elif b == 0x0C:
            flush()
            i += 1
        elif b != 0x1B:
            raise AssertionError((i, data[i:i + 12]))
        else:
            c = data[i + 1:i + 2]
            if c == b"T":
                pitch, i = int(data[i + 2:i + 4]), i + 4
            elif c in b"VU":                             # one column again and again
                n = int(data[i + 2:i + 6])
                put([data[i + 6:i + 6 + step]] * n)
                i += 6 + step
            elif c in b"GC":
                n = int(data[i + 2:i + 6])
                put([data[k:k + step] for k in range(i + 6, i + 6 + n * step, step)])
                i += 6 + n * step
            elif c == b"g":
                n = int(data[i + 2:i + 5]) * 8
                put([data[k:k + 1] for k in range(i + 5, i + 5 + n)])
                i += 5 + n
            elif c in b"AB":                             # 6 or 8 lines to the inch
                pitch, i = 24 if c == b"A" else 18, i + 2
            elif c in b"acm@":                           # with one more character: @ and the tray
                i += 3
            else:
                assert c in b"<>PqErfN", c
                i += 2
    if page:
        flush()
    return pages


def gpgl(data, dpi, width, height):
    """Pen strokes back into dots.  Down the page comes first, 20 steps to a millimeter."""
    page, pos, unit = np.zeros((height, width), bool), (0, 0), 508.0 / dpi
    assert data.startswith(b"\x1b\x04") and data.endswith(b"\x03")
    for cmd in data[2:-1].split(b"\x03"):
        if cmd[:1] in b"MD":
            to = tuple(int(v) for v in cmd[1:].split(b","))
            if cmd[:1] == b"D":
                assert to[0] == pos[0]
                a, b = sorted((pos[1], to[1]))
                page[int(to[0] / unit), int(round(a / unit)):int(round(b / unit))] = True
            pos = to
        else:
            assert re.match(rb"^(J\d|!\d+,\d|FX\d+,\d|F\d+)$", cmd), cmd
    return page


def epos(data):
    """[pages] of an ePOS-Print document, and how many times it cuts."""
    root = ET.fromstring(data)
    ns = "{http://www.epson-pos.com/schemas/2011/03/epos-print}"
    assert root.tag == ns + "epos-print"
    pages, parts = [], []
    for e in root:
        if e.tag == ns + "image":
            w, h = int(e.get("width")), int(e.get("height"))
            a = rows(base64.b64decode(e.text), w // 8)
            assert len(a) == h
            parts.append(a)
        elif e.tag in (ns + "cut", ns + "feed"):
            pages.append(np.vstack(parts))
            parts = []
    return pages


# ---------------------------------------------------------------- labels made by another program

def golden(path):
    """Bytes of a file that writes them as \\xNN."""
    with open(path, "rb") as f:
        text = f.read()
    return re.sub(rb"\\(x[0-9A-F]{2}|\\)", lambda m: b"\\" if m[1] == b"\\" else bytes((int(m[1][1:], 16),)), text)


def drawn_label(data, language, height, width):
    """A label of lines and pictures in EPL2, TSPL or SBPL, as dots."""
    page = np.zeros((height, width), bool)

    def box(x, y, w, h):
        page[y:y + h, x:x + w] = True

    def picture(x, y, dots):
        page[y:y + len(dots), x:x + dots.shape[1]] |= dots
    if language == "epl2":
        for m in re.finditer(rb"LO(\d+),(\d+),(\d+),(\d+)\n", data):
            box(*map(int, m.groups()))
        for m in re.finditer(rb"GW(\d+),(\d+),(\d+),(\d+),", data):
            x, y, w, h = map(int, m.groups())
            picture(x, y, ~rows(data[m.end():m.end() + w * h], w))
    elif language == "tspl":
        for m in re.finditer(rb"BAR (\d+),(\d+),(\d+),(\d+)\r\n", data):
            box(*map(int, m.groups()))
        for m in re.finditer(rb"BITMAP (\d+),(\d+),(\d+),(\d+),\d,", data):
            x, y, w, h = map(int, m.groups())
            picture(x, y, tspl_dots(data[m.end():m.end() + w * h], w))
    else:
        x = y = i = 0
        one = re.compile(rb"\x1b(?:H(\d{4})|V(\d{4})|FW(\d\d)([HV])(\d{4})|G([HB])(\d{3})(\d{3})|A1\d{8}|A|#E\d|CS\d|Q\d+|Z)")
        while i < len(data):
            m = one.match(data, i)
            assert m, data[i:i + 20]
            i = m.end()
            if m[1]:
                x = int(m[1])
            elif m[2]:
                y = int(m[2])
            elif m[3]:
                thick, long = int(m[3]), int(m[5])
                box(x, y, *((long, thick) if m[4] == b"H" else (thick, long)))
            elif m[6]:
                w, h = int(m[7]), int(m[8]) * 8
                size = w * h * (2 if m[6] == b"H" else 1)
                raw = data[i:i + size]
                picture(x, y, rows(bytes.fromhex(raw.decode()) if m[6] == b"H" else raw, w))
                i += size
    return page


def tspl_dots(raw, w):
    return ~rows(raw, w)                                 # in TSPL a zero prints


def commodore(data):
    """The dots of a Commodore MPS-803 job, 480 to a row.  A line feed in picture mode moves the paper by exactly 7 dots."""
    rows, line, picture = [], [], False
    for c in data:
        if c == 8:
            picture = True
        elif c == 15:
            assert not line
            picture = False
        elif c == 13:
            assert picture and len(line) <= 480, "a line feed outside picture mode moves the paper too far"
            rows.append(line + [0] * (480 - len(line)))
            line = []
        else:
            assert picture and c & 128, c
            line.append(c & 127)
    assert not line and not picture
    cols = np.array(rows, np.uint8)
    return np.stack([(cols >> k & 1).astype(bool) for k in range(7)], 1).reshape(-1, 480)
