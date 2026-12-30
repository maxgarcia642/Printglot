"""Printers that only know letters: line printers, daisy wheels, teletypes, braille embossers."""
from __future__ import annotations

import unicodedata
from typing import Iterator, List

from .base import Language, flag, number

_SWAP = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
         "\u2026": "...", "\u2022": "*", "\u00a0": " ", "\u00d7": "x", "\u20ac": "EUR",
         "\ufb01": "fi", "\ufb02": "fl"}


def plain(s: str) -> str:
    """Closest plain-ASCII spelling."""
    s = "".join(_SWAP.get(c, c) for c in s)
    s = unicodedata.normalize("NFKD", s)
    return "".join(c if " " <= c <= "~" else ("" if unicodedata.combining(c) else "?") for c in s)


def _drop_tail(lines: List[str]) -> List[str]:
    lines = list(lines)
    while lines and not lines[-1]:
        lines.pop()
    return lines


class TextLanguage(Language):
    """Encoders in this file receive lines of text instead of pictures."""
    group = "Text only"
    text_only = True
    mono_mode = "1"
    dpis = (72,)
    default_dpi = 72
    cols, rows = 80, 66

    def grid(self, printer):
        return number(printer, "columns", self.cols, 10, 255), number(printer, "lines", self.rows, 10, 255)

    def encode_text(self, pages: Iterator[List[str]], job, printer) -> Iterator[bytes]:
        raise NotImplementedError


class PlainText(TextLanguage):
    id = "text"
    title = "Plain text"
    examples = "Daisy-wheel printers (Diablo 630, Qume), line printers, printing terminals, anything in text mode"
    options = {"columns": "Characters per line (default 80; 132 for wide line printers).",
               "lines": "Lines per page (default 66).",
               "newline": "crlf (default), lf or cr.",
               "formfeed": "false sends blank lines instead of a form feed.",
               "uppercase": "true for printers without lower case."}

    def encode_text(self, pages, job, printer):
        nl = {"lf": b"\n", "cr": b"\r"}.get(str(printer.options.get("newline", "crlf")).lower(), b"\r\n")
        ff = flag(printer, "formfeed", True)
        up = flag(printer, "uppercase")
        _, rows = self.grid(printer)
        for page in pages:
            lines = _drop_tail([plain(s) for s in page])
            body = nl.join((s.upper() if up else s).encode("ascii") for s in lines)
            for _ in range(max(1, job.copies)):
                yield body + nl + (b"\x0c" if ff else nl * max(0, rows - len(lines)))


_LTRS = {"E": 1, "A": 3, "S": 5, "I": 6, "U": 7, "D": 9, "R": 10, "J": 11, "N": 12, "F": 13, "C": 14, "K": 15,
         "T": 16, "Z": 17, "L": 18, "W": 19, "H": 20, "Y": 21, "P": 22, "Q": 23, "O": 24, "B": 25, "G": 26,
         "M": 28, "X": 29, "V": 30}
_FIGS_US = {"3": 1, "-": 3, "8": 6, "7": 7, "$": 9, "4": 10, "'": 11, ",": 12, "!": 13, ":": 14, "(": 15,
            "5": 16, '"': 17, ")": 18, "2": 19, "#": 20, "6": 21, "0": 22, "1": 23, "9": 24, "?": 25, "&": 26,
            ".": 28, "/": 29, ";": 30}
_FIGS_ITA2 = {"3": 1, "-": 3, "'": 5, "8": 6, "7": 7, "4": 10, ",": 12, ":": 14, "(": 15, "5": 16, "+": 17,
              ")": 18, "2": 19, "6": 21, "0": 22, "1": 23, "9": 24, "?": 25, ".": 28, "/": 29, "=": 30}
LTRS, FIGS, SPACE, CR, LF = 31, 27, 4, 8, 2
_NEAR = {"%": "/", "*": ".", "=": "-", "+": "&", "&": "+", "[": "(", "]": ")", "{": "(", "}": ")", "<": "(",
         ">": ")", "_": "-", ";": ",", '"': "'", "#": "/", "!": ".", "|": "/", "\\": "/", "~": "-", "^": "'",
         "`": "'", "$": "S", "@": "A"}


class Teletype(TextLanguage):
    id = "teletype"
    title = "Teletype"
    examples = "Teletype Model 33 and 35 (ASCII); Model 15, 19, 28 and 32, Siemens T100, Creed (five-bit)"
    cols, rows = 72, 66
    options = {"code": "ascii (Model 33/35), us (American five-bit) or ita2 (international five-bit).",
               "columns": "Characters per line (default 72).",
               "fill": "Extra non-printing characters after each line while the carriage returns (default 2)."}

    def encode_text(self, pages, job, printer):
        code = str(printer.options.get("code", "ascii")).lower()
        fill = number(printer, "fill", 2, 0, 20)
        for page in pages:
            lines = _drop_tail([plain(s).upper() for s in page])
            for _ in range(max(1, job.copies)):
                if code == "ascii":
                    yield (b"".join(s.encode("ascii") + b"\r\n" + b"\0" * fill for s in lines) + b"\r\n" * 6)
                else:
                    yield self.five_bit(lines, _FIGS_US if code == "us" else _FIGS_ITA2, fill)

    @staticmethod
    def five_bit(lines, figs, fill) -> bytes:
        """One byte per five-bit character, ready for a 5-bit serial port."""
        out = bytearray((LTRS, LTRS))              # twice, so the machine starts in a known state
        shifted = False
        for s in lines:
            for c in s:
                if c == " ":
                    out.append(SPACE)
                    if shifted:                    # many machines drop back to letters on a space
                        out.append(FIGS)
                    continue
                if c not in _LTRS and c not in figs:
                    c = _NEAR.get(c, "?")
                    if c not in _LTRS and c not in figs:
                        c = "?"
                want = c not in _LTRS
                if want != shifted:
                    out.append(FIGS if want else LTRS)
                    shifted = want
                out.append(figs[c] if want else _LTRS[c])
            out += bytes((CR, LF)) + bytes((LTRS,)) * max(1, fill)
            shifted = False
        out += bytes((LF,)) * 6
        return bytes(out)


# Unified English Braille, written in the ASCII code that embossers expect.
_BRF = {",": "1", ";": "2", ":": "3", ".": "4", "!": "6", "?": "8", "'": "'", "-": "-", "(": '"<', ")": '">',
        "/": "_/", '"': ",7", "&": "@&", "*": '"9', "+": '"6', "=": '"7', "@": "@A", "$": "@S", "%": ".0",
        "#": "_?", "_": ".-", "<": "@<", ">": "@>", "[": ".<", "]": ".>", "{": "_<", "}": "_>", "|": "_\\",
        "\\": "_*", "^": "@5", "~": "@9", "`": ".*"}


class Braille(TextLanguage):
    id = "braille"
    title = "Braille embosser (BRF)"
    examples = "Index Basic-D, ViewPlus, Enabling Technologies and Braillo embossers"
    cols, rows = 40, 25
    options = {"columns": "Cells per line (default 40).", "lines": "Lines per page (default 25)."}

    def grid(self, printer):
        return 100, 90                             # read the page generously; wrapping happens below

    @staticmethod
    def cells(word: str) -> str:
        """One word in uncontracted (grade 1) braille."""
        out, digits, i = [], False, 0
        while i < len(word):
            c = word[i]
            if c.isdigit():
                if not digits:
                    out.append("#")
                    digits = True
                out.append("JABCDEFGHI"[int(c)])
            elif digits and c in ".,":
                out.append(_BRF[c])
            elif c.isalpha():
                run = i
                while run < len(word) and word[run].isalpha() and word[run].isupper():
                    run += 1
                if run - i > 1:                        # several capitals share one sign
                    out.append(",," + word[i:run])
                    if run < len(word) and word[run].isalpha():
                        out.append(",'")
                    digits, i = False, run
                    continue
                if digits and "a" <= c <= "j":
                    out.append(";")                    # otherwise a-j would read as digits
                digits = False
                out.append(("," if c.isupper() else "") + c.upper())
            else:
                digits = False
                between = word[max(0, i - 1):i].isalpha() and word[i + 1:i + 2].isalpha()
                if word == "?" or (between and c in "!,;:?"):
                    out.append(";")                    # otherwise it would read as a contraction
                if c == '"' and len(word) > 1:
                    opening = not any(x.isalnum() for x in word[:i])
                    closing = not any(x.isalnum() for x in word[i:])
                    out.append("8" if opening else "0" if closing else ",7")
                else:
                    out.append(_BRF.get(c, "8"))
            i += 1
        return "".join(out)

    def encode_text(self, pages, job, printer):
        cols = number(printer, "columns", self.cols, 10, 80)
        rows = number(printer, "lines", self.rows, 5, 60)
        for page in pages:
            lines: List[str] = []
            for s in page:
                line = ""
                for w in (self.cells(w) for w in plain(s).split()):
                    if line and len(line) + 1 + len(w) > cols:
                        lines.append(line)
                        line = ""
                    while len(w) > cols:           # a word longer than the line is split
                        lines.append(w[:cols])
                        w = w[cols:]
                    line = (line + " " + w) if line else w
                if line or (lines and lines[-1]):
                    lines.append(line)
            lines = _drop_tail(lines)
            for _ in range(max(1, job.copies)):
                for i in range(0, max(1, len(lines)), rows):
                    yield "\r\n".join(lines[i:i + rows]).encode("ascii") + b"\r\n\x0c"
