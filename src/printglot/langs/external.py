"""Borrowing an existing driver for printers whose own language is private.

Many cheap lasers ("host-based", "GDI" or "Winprinters") have no public command
language.  People have worked out a good number of them, and those drivers ship
with Linux and can be installed on macOS: brlaser, foo2zjs, SpliX, Gutenprint,
HPLIP and more.  This encoder runs them as separate programs through CUPS's
"cupsfilter" tool, so any of them can feed any connection Printglot supports.
Because they stay separate programs, their GPL terms do not extend to Printglot.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Dict, Iterator, List, Optional, Tuple

from ..errors import LanguageError
from ..page import SHORT_EDGE
from .base import Language

_BIN = ("/usr/lib/cups", "/usr/libexec/cups", "/usr/lib64/cups", "/opt/homebrew/lib/cups")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.,:/+()\-]{0,250}$")


def _driverd() -> Optional[str]:
    for b in _BIN:
        p = os.path.join(b, "daemon", "cups-driverd")
        if os.path.exists(p):
            return p
    return None


def _env(cache: str) -> dict:
    exe = _driverd() or "/usr/lib/cups/daemon/cups-driverd"
    return {"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin", "CUPS_DATADIR": "/usr/share/cups",
            "CUPS_SERVERBIN": os.path.dirname(os.path.dirname(exe)), "CUPS_SERVERROOT": "/etc/cups",
            "CUPS_CACHEDIR": cache, "TMPDIR": cache, "LANG": "C.UTF-8"}


def available() -> bool:
    return bool(shutil.which("cupsfilter") or os.path.exists("/usr/sbin/cupsfilter"))


_list: Tuple[float, List[Tuple[str, str]]] = (0.0, [])
_started: Dict[str, Optional[str]] = {}


def installed_drivers() -> List[Tuple[str, str]]:
    """Every classic driver on this computer: [(driver, description)].  Remembered for a minute."""
    global _list
    exe = _driverd()
    if not exe:
        return []
    if _list[1] and time.monotonic() - _list[0] < 60:
        return _list[1]
    with tempfile.TemporaryDirectory(prefix="pg-drv-") as tmp:
        r = subprocess.run([exe, "list", "0", "0", ""], env=_env(tmp), capture_output=True, timeout=120)
    found = (re.match(r"^(\S+) \((.*)\)$", line) for line in r.stdout.decode("utf-8", "replace").splitlines())
    _list = (time.monotonic(), [(m.group(1), m.group(2)) for m in found if m])
    _started.clear()                                     # a missing program may have been installed since
    return _list[1]


def search_drivers(words: str, limit: int = 50) -> List[Tuple[str, str]]:
    """Installed drivers whose description contains every word."""
    want = words.lower().split()
    return [d for d in installed_drivers() if all(w in d[1].lower() for w in want)][:limit]


_SAME = [(r"\bdai nippon printing\b", "dnp"), (r"\bokidata\b", "oki"), (r"\bhewlett[ -]packard\b", "hp")]
_FILLER = {"series", "printer", "pro", "professional", "aio", "easyshare"}


def _words(model: str) -> List[str]:
    text = model.lower()
    for long, short in _SAME:
        text = re.sub(long, short, text)
    return [w for w in re.split(r"[^a-z0-9]+", text) if w and w not in _FILLER]


_SHELL = re.compile(r"^((if|then|else|elif|do|while|until|exec|eval|[A-Za-z_]\w*=\S*)\s+)*")


def needs(ppd: str) -> Tuple[List[str], List[str], List[str]]:
    """What a driver description starts: CUPS filters, other programs, and drivers inside Ghostscript."""
    filters = [line.split()[-1] for line in re.findall(r'^\*cupsFilter2?:\s*"([^"]+)"', ppd, re.M) if line.strip()]
    programs: List[str] = []
    devices: List[str] = []
    for line in re.findall(r'^\*FoomaticRIPCommandLine:\s*"([^"]*)"', ppd, re.M):
        line = html.unescape(re.sub(r"&&\r?\n", "", line))     # that is how a description writes a long line
        devices += re.findall(r"-sDEVICE=(\w+)", line)
        programs += re.findall(r"-sIjsServer=([\w./+-]+)", line)
        line = re.sub(r"'[^']*'|\"[^\"]*\"|\$\{?\w+\}?", '"', line)
        for part in re.split(r"[|;&()\n]+", re.sub(r"%[A-Z]", " ", line)):
            start = re.match(r"([\w./+-]*[A-Za-z][\w./+-]*)(\s|$)", _SHELL.sub("", part.strip()))
            if start:
                programs.append(start.group(1))
    known = {"echo", "printf", "test", "set", "cd", "exit", "read", "export", "true", "false", "fi", "done", "for", "case", "esac"}
    return [f for f in filters if f != "-"], [p for p in programs if p not in known], devices


def starts(driver: str) -> Optional[str]:
    """The programs that a driver starts, or None when it lacks one.  Foomatic lists drivers for thousands of printers
    without bringing those programs along."""
    if driver not in _started:
        _started[driver] = None
        with tempfile.TemporaryDirectory(prefix="pg-drv-") as tmp:
            env = _env(tmp)
            try:
                with open(ClassicDriver._ppd(driver, tmp), "rb") as f:
                    filters, programs, devices = needs(f.read(5_000_000).decode("latin-1"))
            except (LanguageError, OSError, subprocess.SubprocessError):
                return None
        if (all(shutil.which(os.path.join(env["CUPS_SERVERBIN"], "filter", f)) for f in filters)
                and all(shutil.which(p, path=env["PATH"]) for p in programs)
                and (not devices or set(devices) <= set(_all_devices()))):
            _started[driver] = " ".join(filters + programs + devices)
    return _started[driver]


# What the guide calls a driver, and other words by which its parts are known.  The second line says nothing about which one.
_ALSO = {"hplip": {"hpcups", "hpijs"}, "splix": {"rastertoqpdl", "rastertospl"}, "foo2zjs": {"foo2"}}
_ANY = {"driver", "foomatic", "linux", "models", "print", "program", "software", "some", "unified"}


def driver_for(model: str) -> Optional[Tuple[str, str]]:
    """The installed driver made for exactly this model, if there is one that can run."""
    from ..guide import lookup
    want = _words(model)
    if len(want) < 2 or not available():
        return None

    def fits(driver: Tuple[str, str]) -> bool:
        names = _words(re.split(r" - | foomatic|, ", driver[1], flags=re.I)[0])
        if names == want:
            return True
        # Some say in their own name that they serve a whole range, such as "ESP_52xx_Series".
        span = re.search(r"_([a-z]?\d+)(x+)_series", driver[0].lower())
        return bool(span) and names[:-1] == want[:-1] and re.fullmatch(span.group(1) + r"\d" * len(span.group(2)), want[-1]) is not None

    answer = lookup(model)
    named = set(re.findall(r"[a-z0-9]{4,}", re.sub(r"\b\w+'s\b", " ", answer.driver.lower())) if answer else ()) - _ANY
    named = named.union(*(_ALSO.get(word, ()) for word in named))
    found = []
    for driver in filter(fits, installed_drivers()):
        programs = starts(driver[0])
        if programs is not None:
            text = " ".join((*driver, programs)).lower()
            # Some need a file that only the maker may hand out, so those come last.  Then what the guide names comes first, and
            # a driver made for this printer before Foomatic's, which are often for a language that the printer knows only in part.
            found.append((("plugin" in text, not any(word in text for word in named), "foomatic" in text, "recommended" not in text), driver))
    return min(found, key=lambda f: f[0])[1] if found else None


def borrowed(model: str, device: str = "") -> Tuple[str, Dict[str, str], str]:
    """A driver on this computer that fits: (language, options, description), or three empty things.

    `device` is the name of a driver inside Ghostscript, as the brand guide gives it.
    """
    fit = driver_for(model)
    if fit:
        return "ppd", {"driver": fit[0]}, fit[1]
    if device and (device in ghostscript_devices() or device.endswith(".upp") and ghostscript()):
        return "ghostscript", {"device": device}, "Ghostscript's %s driver" % device
    return "", {}, ""


def _reason(log: bytes) -> str:
    """The last thing that went wrong, in the drivers' own words and without the folders of this computer."""
    lines = [x.strip() for x in re.findall(r"^(?:ERROR|CRIT|ALERT|EMERG):(.*)$", log.decode("utf-8", "replace"), re.M)]
    last = next(filter(None, reversed(lines)), "")
    text = "".join(c for c in re.sub(r"(?<![\w.-])/(?:[^/\s]+/)*(?=[^/\s])", "", last) if c.isprintable())
    return " (%s)" % text.rstrip(".")[:160] if text else ""


class ClassicDriver(Language):
    id = "ppd"
    title = "Existing Linux/macOS driver"
    group = "Borrowed driver"
    examples = "Host-based lasers through brlaser, foo2zjs, SpliX, c2esp; inkjets through Gutenprint, HPLIP, ESC/P-R"
    file_based = True
    color_mode = "RGB"
    duplex = True
    options = {"driver": "A driver name from 'printglot drivers', or the path of a .ppd file on this computer.",
               "settings": "Driver settings, for example 'MediaType=Plain,PrintQuality=High'."}

    def encode_file(self, pdf_path: str, job, printer) -> Iterator[bytes]:
        exe = shutil.which("cupsfilter") or ("/usr/sbin/cupsfilter" if os.path.exists("/usr/sbin/cupsfilter") else None)
        if not exe:
            raise LanguageError("This printer needs an existing driver, and CUPS is not installed on this computer. "
                                "On Windows, use the connection type 'queue' with the maker's driver instead.")
        with tempfile.TemporaryDirectory(prefix="pg-ppd-") as tmp:
            ppd = self._ppd(str(printer.options.get("driver", "")), tmp)
            media = self.media(printer, job)
            args = [exe, "-e", "-p", ppd, "-m", "printer/foo", "-i", "application/pdf",
                    "-n", str(max(1, min(999, job.copies))), "-t", "printglot"]
            if media.ps:
                args += ["-o", "PageSize=" + media.ps]
            args += ["-o", "Duplex=" + ("DuplexTumble" if job.sides == SHORT_EDGE else "DuplexNoTumble")
                     if job.duplex else "Duplex=None"]
            for item in str(printer.options.get("settings", "")).split(","):
                if re.match(r"^\s*[A-Za-z0-9_\-]+=[A-Za-z0-9_.\-]+\s*$", item):
                    args += ["-o", item.strip()]
            args.append(pdf_path)
            out = os.path.join(tmp, "out")
            with open(out, "wb") as f:
                r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.PIPE,
                                   env=_env(tmp), timeout=600)
            if r.returncode or not os.path.getsize(out):
                raise LanguageError("The borrowed driver could not prepare this page%s." % _reason(r.stderr))
            with open(out, "rb") as f:
                while True:
                    b = f.read(65536)
                    if not b:
                        return
                    yield b

    @staticmethod
    def _ppd(name: str, tmp: str) -> str:
        """Find the driver description.  Only local files: a description can run
        commands, so one offered by a printer or a web page is never used."""
        if not name:
            raise LanguageError("Choose a driver first: run 'printglot drivers' followed by the model name.")
        if name.lower().endswith((".ppd", ".ppd.gz")) and os.path.isabs(name) and os.path.isfile(name):
            return name
        exe = _driverd()
        if not exe or not _NAME.match(name) or ".." in name:
            raise LanguageError("The driver '%s' is not installed on this computer." % name[:80])
        r = subprocess.run([exe, "cat", name], env=_env(tmp), capture_output=True, timeout=120)
        if r.returncode or b"*PPD-Adobe" not in r.stdout[:200]:
            raise LanguageError("The driver '%s' is not installed on this computer." % name[:80])
        p = os.path.join(tmp, "driver.ppd")
        with open(p, "wb") as f:
            f.write(r.stdout)
        return p


_devices: Tuple[float, List[str]] = (0.0, [])
# These draw on a screen, write documents, or start other programs, so they are no way to reach a printer.
_NOT_PRINTERS = re.compile(r"^(ijs|opvp|oprp|cups|pwgraster|urf.*|appleraster|x11.*|display|nullpage|bbox|.*write|pdfimage.*|pclm.*|png.*|"
                           r"jpeg.*|tiff.*|bmp.*|pcx.*|p[bgnpk]m.*|pam.*|pnm.*|psd.*|spotcmyk|devicen|ink.*|fpng|bit.*|plan.*|txt.*|docx.*|"
                           r"xcf.*|pgnm.*|pksm.*|plib.*|h?ocr|[cd]fax.*|rinkj|pdf.*|ps2.*|faxg.*|miff.*|cif|inferno|mgr.*|sgirgb|sun.*|mswin.*|tty.*|alc.*_test|xps.*)$")


def ghostscript() -> Optional[str]:
    from ..render import find_program
    return find_program("gs", "gswin64c", "gswin32c")


def _all_devices() -> List[str]:
    """Everything that the Ghostscript on this computer can write.  Remembered for a minute."""
    global _devices
    exe = ghostscript()
    if not exe:
        return []
    if _devices[1] and time.monotonic() - _devices[0] < 60:
        return _devices[1]
    try:
        r = subprocess.run([exe, "-h"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    text = r.stdout.decode("utf-8", "replace")
    part = text[text.find("Available devices"):].partition("\n")[2].partition("Search path")[0]
    _devices = (time.monotonic(), sorted(d for d in part.split() if re.match(r"^[A-Za-z][A-Za-z0-9]*$", d)))
    return _devices[1]


def ghostscript_devices() -> List[str]:
    """The printers that the Ghostscript on this computer can drive by itself."""
    return [d for d in _all_devices() if not _NOT_PRINTERS.match(d)]


class Ghostscript(Language):
    id = "ghostscript"
    title = "A driver inside Ghostscript"
    group = "Borrowed driver"
    examples = "Older Canon, Epson, HP, Lexmark, NEC, Oki, Ricoh, Samsung and Tektronix printers; on Linux and macOS, some also on Windows"
    file_based = True
    color_mode = "RGB"
    options = {"device": "The driver's name, such as bjc800 or gdi. 'printglot drivers --ghostscript' lists them.",
               "settings": "More of its settings, for example 'BitsPerPixel=24,Quality=1'."}
    _NEVER = {"outputfile", "device", "safer", "nosafer", "delaysafer", "ijsserver", "ijsparams", "driver", "server", "library", "model"}

    def _device(self, printer) -> str:
        name = str(printer.options.get("device", ""))
        exe = ghostscript()
        if not exe:
            raise LanguageError("This printer needs Ghostscript, which is free. Install it from ghostscript.com, or on a Mac with "
                                "'brew install ghostscript'.")
        if name.endswith(".upp") and re.match(r"^[a-z0-9_]+\.upp$", name):
            return name
        if name not in ghostscript_devices():
            raise LanguageError("The Ghostscript on this computer has no driver called '%s'. "
                                "Run 'printglot drivers --ghostscript' for the list." % name[:40])
        return name

    def command(self, pdf_path: str, out: str, printer, media) -> List[str]:
        name = self._device(printer)
        args = [ghostscript() or "gs"] + (["@" + name] if name.endswith(".upp") else ["-sDEVICE=" + name])
        args += ["-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dFIXEDMEDIA", "-dPDFFitPage",
                 "-dDEVICEWIDTHPOINTS=%d" % round(media.width_pt), "-dDEVICEHEIGHTPOINTS=%d" % round(media.height_pt)]
        if printer.dpi:
            args.append("-r%d" % printer.dpi if isinstance(printer.dpi, int) else "-r%dx%d" % tuple(printer.dpi))
        for item in str(printer.options.get("settings", "")).split(","):
            m = re.match(r"^\s*([A-Za-z][A-Za-z0-9]*)=([A-Za-z0-9.\-]+)\s*$", item)
            if m and m.group(1).lower() not in self._NEVER and not m.group(1).lower().startswith("permit"):
                value = m.group(2)
                args.append(("-d%s=%s" if re.match(r"^(-?[0-9.]+|true|false)$", value) else "-s%s=%s") % (m.group(1), value))
        return args + ["-sOutputFile=" + out, pdf_path]

    def encode_file(self, pdf_path: str, job, printer) -> Iterator[bytes]:
        with tempfile.TemporaryDirectory(prefix="pg-gs-") as tmp:
            out = os.path.join(tmp, "out")
            args = self.command(pdf_path, out.replace("%", "%%"), printer, self.media(printer, job))
            r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
            if r.returncode or not os.path.exists(out) or not os.path.getsize(out):
                raise LanguageError("Ghostscript's driver could not prepare this page.")
            for _ in range(max(1, min(999, job.copies))):
                with open(out, "rb") as f:
                    while True:
                        b = f.read(65536)
                        if not b:
                            break
                        yield b


class SystemDriver(Language):
    id = "system"
    title = "This computer's own driver"
    group = "Borrowed driver"
    examples = "Any printer this computer can already print to; use it with a queue:// address"
    file_based = True
    color_mode = "RGB"
    duplex = True

    def encode_file(self, pdf_path: str, job, printer) -> Iterator[bytes]:
        with open(pdf_path, "rb") as f:
            while True:
                b = f.read(65536)
                if not b:
                    return
                yield b
