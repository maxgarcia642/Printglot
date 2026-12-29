"""Pocket printers: the small battery-powered ones made for a phone app.

Their makers publish nothing.  What is here was put together from the notes of people who
listened to their own printers; NOTICE names them.  Most of these want a conversation, so
their jobs are made of steps (see talk.py) and work best over ble:// or bluetooth://.
"""
from __future__ import annotations

import io
import re
import struct
import zlib
from typing import Callable, Dict, Optional, Tuple

import numpy as np
from PIL import Image

from ..errors import SendFailed, Unreachable
from ..halftone import ink_bits
from ..media import lookup
from ..talk import Step
from .base import Language, each_copy, number

_FLIP = np.packbits(np.unpackbits(np.arange(256, dtype=np.uint8)[:, None], axis=1)[:, ::-1], axis=1)[:, 0]


def _crc8_table():
    out = []
    for v in range(256):
        for _ in range(8):
            v = (v << 1 ^ 0x07) & 0xFF if v & 0x80 else v << 1
        out.append(v)
    return out


_CRC8 = _crc8_table()


def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c = _CRC8[c ^ b]
    return c


def full_width(bits: np.ndarray, wide: int) -> np.ndarray:
    """Rows of exactly this many bytes, with the picture in the middle."""
    have = bits.shape[1]
    if have >= wide:
        return bits[:, :wide]
    left = (wide - have) // 2
    return np.pad(bits, ((0, 0), (left, wide - have - left)))


class _Pocket(Language):
    group = "Pocket"
    mono_mode = "1"
    dpis = (203, 300)
    default_dpi = 203
    roll = True
    head_dots = 384
    default_media = "roll_58mm"
    media_names = ("roll_58mm",)
    edge = 0

    def _head(self, printer) -> int:
        return number(printer, "head_dots", self.head_dots, 32, 4096)


_HEAD = "Dots across the head: 384 for 58 mm paper, 576 for 80 mm, 1728 for letter-size models."


class Cat(_Pocket):
    id = "cat"
    title = "Cat printer"
    examples = "GB01, GB02, GB03, GT01, MX05, MX06, MX08, MX10, YT01, Peripage look-alikes; MXW01 with dialect 22"
    options = {"darkness": "1 to 5 (default 3).", "head_dots": _HEAD,
               "dialect": "51 for most models (default), 22 for the MXW01, X1, X2 and C17."}

    def encode(self, pages, job, printer):
        wide = self._head(printer) // 8
        dark = number(printer, "darkness", 3, 1, 5)
        talk = self._newer if str(printer.options.get("dialect", "")).strip().lower() in ("22", "2221", "mxw01") else self._older
        for p in each_copy(pages, job.copies):
            yield from talk(_FLIP[full_width(ink_bits(p.image), wide)], dark)

    @staticmethod
    def frame(cmd: int, data: bytes = b"\0", head: bytes = b"\x51\x78") -> bytes:
        return head + bytes((cmd, 0, len(data) & 255, len(data) >> 8)) + data + bytes((crc8(data), 0xFF))

    def _older(self, rows, dark):
        f = self.frame
        energy = 3000 + (dark - 1) * 2250
        yield (f(0xA3) + f(0xA4, bytes((0x30 + dark,))) + f(0xAF, struct.pack("<H", energy)) + f(0xBE) + f(0xBD, b"\x0a")
               + f(0xA6, bytes.fromhex("aa551738445f5f5f44382c")))
        out = []
        for r in rows:
            raw = r.tobytes()
            runs = self.runs(r)
            out.append(f(0xBF, runs) if len(runs) < len(raw) else f(0xA2, raw))
            if len(out) >= 64:
                yield b"".join(out)
                out = []
        yield b"".join(out) + f(0xBD, b"\x19") + f(0xA1, b"\x30\0") * 2 + f(0xA6, b"\xaa\x55\x17" + bytes(7) + b"\x17")
        yield Step(f(0xA3), wait=lambda said: b"\x51\x78\xa3" in said, timeout=30)

    @staticmethod
    def runs(row: np.ndarray) -> bytes:
        """A row as lengths of one color: the top bit says black, the other seven count dots."""
        dots = np.unpackbits(_FLIP[row])
        edges = np.concatenate(([0], np.flatnonzero(dots[1:] != dots[:-1]) + 1, [dots.size]))
        out = bytearray()
        for a, b in zip(edges[:-1].tolist(), edges[1:].tolist()):
            color, n = (0x80 if dots[a] else 0), b - a
            while n > 0:
                out.append(color | min(n, 127))
                n -= 127
        return bytes(out)

    def _newer(self, rows, dark):
        def f(cmd, data=b"\0"):
            return self.frame(cmd, data, b"\x22\x21")

        def heard(cmd):
            return lambda said: said.find(bytes((0x22, 0x21, cmd))) >= 0

        def ready(said):
            i = said.find(b"\x22\x21\xa1")
            if i < 0 or len(said) < i + 20:
                return False
            flag, why = said[i + 18], said[i + 19]
            if flag and why in (1, 9):
                raise Unreachable("The printer says it has no paper, or its cover is open.")
            if flag and why == 4:
                raise Unreachable("The printer is too hot. Let it cool down for a few minutes.")
            if flag and why == 8:
                raise Unreachable("The printer's battery is too low to print.")
            return True

        def taken(said):
            i = said.find(b"\x22\x21\xa9")
            if i < 0 or len(said) < i + 7:
                return False
            if said[i + 6]:
                raise SendFailed("The printer refused the page.")
            return True

        if len(rows) < 90:                               # it starts only once it holds this many
            rows = np.vstack([rows, np.zeros((90 - len(rows), rows.shape[1]), np.uint8)])
        yield f(0xA2, bytes((0x2D + 0x10 * dark,)))
        yield Step(f(0xA1), wait=ready, timeout=5)
        yield Step(f(0xA9, struct.pack("<H", len(rows)) + b"\x30\0"), wait=taken, timeout=5)
        yield Step(rows.tobytes(), lane="data")
        yield Step(f(0xAD), wait=heard(0xAA), timeout=30 + len(rows) / 40.0)


# ---------------------------------------------------------------- Niimbot

# model -> (way of talking, dots across the head, dots per inch, page goes in sideways, darkness, darkest)
NIIMBOT: Dict[str, Tuple[str, int, int, bool, int, int]] = {
    "D11": ("d11", 96, 203, True, 2, 3), "D11S": ("d11", 96, 203, True, 2, 3), "D110": ("d110", 96, 203, True, 2, 3),
    "D101": ("b1", 192, 203, True, 2, 3), "D110_M": ("v5", 120, 203, True, 3, 5), "D11_H": ("v5", 178, 300, True, 3, 5),
    "D11_PRO": ("v5", 142, 300, True, 3, 5), "B16": ("b1", 96, 203, True, 2, 3), "B18": ("b1", 120, 203, True, 2, 3),
    "N1": ("b1", 120, 203, True, 2, 3), "H1": ("b1", 96, 203, True, 2, 3), "H1S": ("h1s", 96, 203, True, 2, 3),
    "B1": ("b1", 384, 203, False, 3, 5), "B1_PRO": ("b1", 567, 300, False, 3, 5), "B2": ("b1", 384, 203, False, 3, 5),
    "B2_PRO": ("v5", 567, 300, False, 3, 5), "B21": ("b1", 384, 203, False, 3, 5), "B21S": ("d110", 384, 203, False, 3, 5),
    "B21_C2B": ("b21", 384, 203, False, 3, 5), "B21_L2B": ("b21", 384, 203, False, 3, 5),
    "B21_PRO": ("v5", 591, 300, False, 3, 5), "B203": ("b1", 400, 203, False, 3, 5), "B3S": ("b1", 576, 203, False, 3, 5),
    "B3": ("b1", 600, 203, False, 3, 5), "B31": ("b1", 600, 203, False, 3, 5), "B4": ("b1", 832, 203, False, 3, 5),
    "B32": ("b1", 851, 300, False, 10, 15), "Z401": ("b1", 851, 300, False, 10, 15), "K2": ("b1", 480, 203, False, 3, 5),
    "K3": ("b1", 656, 203, False, 3, 5), "M2_H": ("b1", 591, 300, False, 3, 5), "M3": ("b1", 851, 300, False, 3, 5),
    "S6": ("b1", 576, 203, False, 3, 5), "A8": ("b1", 600, 203, False, 3, 5), "ET10": ("b1", 1600, 203, False, 3, 3),
}
_TROUBLE = {1: "Its cover is open.", 2: "It has no labels.", 3: "Its battery is too low.", 4: "Its battery has a fault.",
            5: "Somebody pressed its button.", 7: "It is too hot. Let it cool down.", 8: "It has no labels.",
            9: "It is still busy with another job.", 10: "Its print head is loose.", 12: "Its print head is loose.",
            13: "It has no ribbon.", 14: "It has the wrong ribbon.", 15: "Its ribbon is used up.", 16: "It has the wrong labels."}


def niimbot_model(name: str) -> str:
    key = re.sub(r"[^A-Z0-9]+", "_", str(name).upper().replace("NIIMBOT", "")).strip("_")
    while key and key not in NIIMBOT:
        key = key.rpartition("_")[0]
    return key


class Niimbot(_Pocket):
    id = "niimbot"
    title = "Niimbot"
    examples = "Niimbot B1, B21, B3S, B18, D11, D110, D101 and N1; name yours in the model option"
    roll = False
    default_media = "om_50x30-label_50x30mm"
    media_names = ("om_50x30-label_50x30mm", "om_40x30-label_40x30mm", "om_50x80-label_50x80mm", "om_12x40-label_12x40mm",
                   "om_14x30-label_14x30mm", "om_15x50-label_15x50mm", "om_75x60-label_75x60mm")
    options = {"model": "The model on the printer, such as B1, B21 or D110 (default B1).",
               "darkness": "1 to 5; most small models stop at 3.",
               "media_tracking": "gap (default), mark, continuous or transparent."}

    def model(self, printer):
        return NIIMBOT[niimbot_model(printer.options.get("model", "")) or "B1"]

    def resolution(self, printer, job=None):
        return (self.model(printer)[2],) * 2

    def target(self, printer, job):
        t = super().target(printer, job)
        _, head, _, sideways, _, _ = self.model(printer)
        t.max_dots = head
        t.wide = 270 if sideways else 90
        return t

    # -- messages
    @staticmethod
    def message(cmd: int, data: bytes = b"\1") -> bytes:
        body = bytes((cmd, len(data))) + data
        check = 0
        for b in body:
            check ^= b
        return b"\x55\x55" + body + bytes((check,)) + b"\xaa\xaa"

    @staticmethod
    def answer(said: bytes, cmd: int) -> Optional[bytes]:
        """What the last whole message with this number carried.  Raises when the printer reports trouble."""
        i, found = 0, None
        while True:
            i = said.find(b"\x55\x55", i)
            if i < 0 or len(said) < i + 7 or len(said) < i + 7 + said[i + 3]:
                return found
            n = said[i + 3]
            if said[i + 5 + n:i + 7 + n] != b"\xaa\xaa":
                i += 1
                continue
            data = said[i + 4:i + 4 + n]
            if said[i + 2] == 0xDB:
                raise SendFailed("The label maker stopped. " + _TROUBLE.get(data[0] if data else 0, "It gave no reason it can name."))
            if said[i + 2] == cmd:
                found = data
            i += 7 + n

    def _printed(self, said: bytes) -> int:
        """How many labels it says are done, in answer to a question (B3) or by itself (E0)."""
        return max((struct.unpack(">H", d[:2])[0] for d in (self.answer(said, 0xB3), self.answer(said, 0xE0)) if d and len(d) > 1),
                   default=0)

    def ask(self, cmd: int, data: bytes, reply: int, good: Callable[[bytes], bool] = lambda d: True, **how) -> Step:
        def wait(said):
            got = self.answer(said, reply)
            return got is not None and good(got)
        how.setdefault("timeout", 6)
        how.setdefault("need", True)
        return Step(self.message(cmd, data), wait=wait, **how)

    def encode(self, pages, job, printer):
        way, head, _, _, dark, darkest = self.model(printer)
        dark = number(printer, "darkness", dark, 1, darkest)
        kind = {"mark": 2, "continuous": 3, "transparent": 5}.get(str(printer.options.get("media_tracking", "")).lower(), 1)
        pages = list(pages)
        copies = max(1, min(999, job.copies))
        if way in ("d11", "d110", "b21"):                # these take one page to a job
            jobs = [([p], 1 if way == "b21" else copies) for p in pages for _ in range(copies if way == "b21" else 1)]
        else:
            jobs = [(pages, copies)]
        yield Step(b"\x03" + self.message(0xC1), wait=lambda said: self.answer(said, 0xC2) is not None, timeout=6, need=True)
        for sheets, n in jobs:
            total = len(sheets) * n
            yield self.ask(0x21, bytes((dark,)), 0x31)
            yield self.ask(0x23, bytes((kind,)), 0x33)
            start = {"b1": struct.pack(">HIB", total, 0, 0), "v5": struct.pack(">HIBBB", total, 0, 0, 1, 0),
                     "h1s": struct.pack(">H", total)}.get(way, b"\1")
            yield self.ask(0x01, start, 0x02)
            for p in sheets:
                yield from self._page(p, way, head, n)
            if way != "b21":
                yield Step(self.message(0xA3), wait=lambda said, total=total: self._printed(said) >= total, again=0.5,
                           timeout=30 + sum(p.height for p in sheets) * n / 30.0)
            yield self.ask(0xF3, b"\1", 0xF4, lambda d: bool(d and d[0]), again=0.5, timeout=60, need=False)

    def _page(self, p, way, head, copies):
        bits = ink_bits(p.image)
        rows, wide = bits.shape
        size = struct.pack(">HH", rows, wide * 8)
        if way == "v5":
            yield self.message(0xA3)                     # it swallows the first message after the start
            size += struct.pack(">HHBBBH", copies, 0, 0, 0, 0, 0)
        else:
            if way in ("d11", "d110"):
                yield self.ask(0x20, b"\1", 0x30, need=False, timeout=2)
            yield self.ask(0x03, b"\1", 0x04, lambda d: bool(d and d[0]), again=0.5)
            if way == "d11":
                size = size[:2]
            elif way == "b1":
                size += struct.pack(">H", copies)
            elif way == "h1s":
                size += struct.pack(">HHB", copies, 0, 0)
        yield self.ask(0x13, size, 0x14)
        if way in ("d11", "d110"):
            yield self.ask(0x15, struct.pack(">H", copies), 0x16)
        out = []
        third = head // 24
        y = 0
        same = np.flatnonzero(np.concatenate(([True], (bits[1:] != bits[:-1]).any(axis=1), [True])))
        ink = np.unpackbits(bits, axis=1)
        for a, b in zip(same[:-1].tolist(), same[1:].tolist()):
            y = a
            while y < b:
                n = min(255, b - y)
                if not bits[a].any():
                    out.append(self.message(0x84, struct.pack(">HB", y, n)))
                else:
                    if wide <= third * 3 and way != "b21":
                        counts = bytes(min(255, int(ink[a, k * third * 8:(k + 1) * third * 8].sum())) for k in range(3))
                    else:
                        black = int(ink[a].sum())
                        counts = bytes((0, black & 255, black >> 8))
                    out.append(self.message(0x85, struct.pack(">H", y) + counts + bytes((n,)) + bits[a].tobytes()))
                y += n
            if len(out) >= 32:
                yield b"".join(out)
                out = []
        yield b"".join(out)
        yield self.ask(0xE3, b"\1", 0xE4, lambda d: bool(d and d[0]), again=0.5, timeout=20 + rows / 40.0)


# ---------------------------------------------------------------- Phomemo, Peripage, Paperang

def _blocks(bits: np.ndarray, most: int = 255):
    """A picture as the bit-image command of receipt printers, a stretch at a time."""
    h, bw = bits.shape
    for y in range(0, h, most):
        n = min(most, h - y)
        yield b"\x1dv0\0" + struct.pack("<HH", bw, n) + bits[y:y + n].tobytes()


class Phomemo(_Pocket):
    id = "phomemo"
    title = "Phomemo"
    examples = "Phomemo M02, M02S, M02 Pro, T02; M110, M120, M200, M220 (kind m110); D30, D35, Q30 (kind d30)"
    media_names = ("roll_58mm", "roll_80mm", "om_40x30-label_40x30mm", "om_50x30-label_50x30mm", "om_12x40-label_12x40mm")
    options = {"kind": "m02 for paper rolls (default), m110 for label printers, d30 for the narrow label makers.",
               "head_dots": "Dots across the head: 384 for M02 and M110, 624 for M02 Pro, 576 for M220, 96 for D30.",
               "darkness": "1 to 5 (default 3).", "media_tracking": "gap (default), mark or continuous."}

    def target(self, printer, job):
        t = super().target(printer, job)
        if self._kind(printer) == "d30":
            t.wide = 270
            t.max_dots = number(printer, "head_dots", 96, 32, 384)
        return t

    @staticmethod
    def _kind(printer) -> str:
        k = str(printer.options.get("kind", "m02")).lower()
        return k if k in ("m02", "m110", "d30") else "m02"

    def encode(self, pages, job, printer):
        kind = self._kind(printer)
        dark = number(printer, "darkness", 3, 1, 5)
        track = str(printer.options.get("media_tracking", "")).lower()
        for p in each_copy(pages, job.copies):
            bits = ink_bits(p.image)
            paper = 0x0B if track == "continuous" or p.media.is_roll else 0x26 if track == "mark" else 0x0A
            if kind == "m02":
                # A line feed inside a picture upsets these, so that one byte moves over by a dot.
                rows = np.where((wide := full_width(bits, self._head(printer) // 8)) == 0x0A, 0x14, wide).astype(np.uint8)
                yield b"\x1b@\x1ba\x01\x1f\x11\x02" + bytes((dark,))
                for b in _blocks(rows):
                    yield Step(b, pause=0.05)
                yield b"\x1bd\x02\x1bd\x02\x1f\x11\x08\x1f\x11\x0e\x1f\x11\x07\x1f\x11\x09"
            elif kind == "m110":
                yield b"\x1bN\x0d\x03\x1bN\x04" + bytes((dark * 3,)) + b"\x1f\x11" + bytes((paper,))
                yield from _blocks(bits)
                yield b"\x1f\xf0\x05\0\x1f\xf0\x03\0"
            else:
                yield b"\x1f\x11" + bytes((paper,)) + b"\x1b@\x1dv0\0" + struct.pack("<HH", bits.shape[1], bits.shape[0]) + bits.tobytes()
                yield b"\x1bd\0"


class Peripage(_Pocket):
    id = "peripage"
    title = "PeriPage"
    examples = "PeriPage A6 and P6, A6+ (head_dots 576), A40 (head_dots 1728), A40+ (head_dots 1848)"
    media_names = ("roll_58mm", "roll_80mm", "roll_210mm")
    options = {"darkness": "1 to 3 (default 2).", "head_dots": _HEAD}

    def encode(self, pages, job, printer):
        wide = self._head(printer) // 8
        yield b"\x10\xff\xfe\x01" + b"\0" * 12 + b"\x10\xff\x10\0" + bytes((number(printer, "darkness", 2, 1, 3) - 1,))
        for p in each_copy(pages, job.copies):
            for b in _blocks(full_width(ink_bits(p.image), wide)):
                yield Step(b, pause=0.05)
            yield b"\x1bJ\x60"


class Paperang(_Pocket):
    id = "paperang"
    title = "Paperang"
    examples = "Paperang P1 and P1S; P2 and P2S with head_dots 576 and 300 dpi"
    options = {"darkness": "1 to 5 (default 3).", "head_dots": _HEAD}
    KEY = 0x35769521                                     # what the printer starts out with
    OURS = 0x6968634 ^ 0x2E696D

    @staticmethod
    def message(cmd: int, data: bytes, key: int, index: int = 0) -> bytes:
        return bytes((2, cmd, index)) + struct.pack("<H", len(data)) + data + struct.pack("<I", zlib.crc32(data, key)) + b"\3"

    def encode(self, pages, job, printer):
        wide = self._head(printer) // 8

        def say(cmd, data, index=0):
            return self.message(cmd, data, self.OURS, index)
        yield Step(self.message(24, struct.pack("<I", self.OURS ^ self.KEY), self.KEY), wait=lambda said: b"\2" in said, timeout=2)
        yield say(25, bytes((15 + 20 * number(printer, "darkness", 3, 1, 5),))) + say(44, b"\0")
        for p in each_copy(pages, job.copies):
            data = full_width(ink_bits(p.image), wide).tobytes()
            most = 2016 // wide * wide
            for i in range(0, len(data), most):
                yield Step(say(0, data[i:i + most], i // most & 255), pause=0.05)
            yield say(26, struct.pack("<H", 280))


# ---------------------------------------------------------------- Fujifilm Instax Link

class Instax(Language):
    id = "instax"
    title = "Fujifilm Instax Link"
    group = "Pocket"
    examples = "Instax mini Link 1 to 3, Instax Square Link, Instax Link Wide"
    color_mode = "RGB"
    mono_mode = "RGB"
    dpis = (331,)
    default_dpi = 331
    default_media = "om_instax-mini_46x62mm"
    media_names = ("om_instax-mini_46x62mm", "om_instax-square_62x62mm", "om_instax-wide_62x99mm")
    edge = 0
    options = {"film": "mini (default), square or wide.", "max_kb": "Largest picture the printer takes, in kilobytes (default 105; 55 for mini Link 3)."}
    FILM = {"mini": (600, 800, 900, 0), "square": (800, 800, 1808, 1), "wide": (840, 1260, 900, 2)}

    def _film(self, printer) -> str:
        f = str(printer.options.get("film", "mini")).lower()
        return f if f in self.FILM else "mini"

    def media(self, printer, job):
        return lookup(self.media_names[self.FILM[self._film(printer)][3]])

    @staticmethod
    def message(op: int, data: bytes = b"") -> bytes:
        m = b"\x41\x62" + struct.pack(">HH", 7 + len(data), op) + data
        return m + bytes((255 - sum(m) & 255,))

    @staticmethod
    def answered(op: int) -> Callable[[bytes], bool]:
        def wait(said):
            i = said.find(b"\x61\x42")
            while i >= 0:
                if said[i + 4:i + 6] == struct.pack(">H", op) and len(said) > i + 7:
                    if said[i + 6]:
                        raise SendFailed("The printer refused the picture. Check that it has film left and that no cover is open.")
                    return True
                i = said.find(b"\x61\x42", i + 1)
            return False
        return wait

    def encode(self, pages, job, printer):
        film = self._film(printer)
        w, h, piece, _ = self.FILM[film]
        most = number(printer, "max_kb", 105, 20, 400) * 1000

        def ask(op, data=b"", **how):
            return Step(self.message(op, data), wait=self.answered(op), timeout=how.pop("timeout", 8), need=True)
        for p in each_copy(pages, job.copies):
            img = p.image.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
            if film == "wide":
                img = img.transpose(Image.Transpose.ROTATE_90)       # its pictures lie on their side
            for quality in range(95, 20, -5):
                f = io.BytesIO()
                img.save(f, "JPEG", quality=quality, subsampling=0 if quality > 80 else 2)
                if f.tell() <= most:
                    break
            jpeg = f.getvalue()
            yield ask(0x1000, b"\2\0\0\0" + struct.pack(">I", len(jpeg)))
            for i in range(0, len(jpeg), piece):
                yield ask(0x1001, struct.pack(">I", i // piece) + jpeg[i:i + piece].ljust(piece, b"\0"))
            yield ask(0x1002)
            yield Step(ask(0x1080), wait=self.answered(0x1080), timeout=30, need=True, pause=12)
