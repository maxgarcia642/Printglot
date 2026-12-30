"""Printers on a cable: USB, serial and parallel, plus files and folders."""
from __future__ import annotations

import glob
import os
import re
import select
import sys
import time
from typing import Dict, List, Optional
from urllib.parse import quote

from ..deviceid import parse
from ..errors import Canceled, PrintglotError, SendFailed, Unreachable
from ..talk import in_turns
from .base import Sending, Transport, pieces


# ---------------------------------------------------------------- Unix device files

def _open_device(path: str):
    try:
        return os.open(path, os.O_RDWR | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
    except PermissionError:
        raise Unreachable("This account may not use %s. On Linux, run: sudo usermod -aG lp,dialout $USER, "
                          "then log out and in again." % path)
    except FileNotFoundError:
        raise Unreachable("Nothing is connected at %s." % path)
    except OSError as e:
        raise Unreachable("%s cannot be opened (%s). It may be in use by another program." % (path, e.strerror))


def _write_fd(fd: int, chunks, ctx: Sending, size: int = 8192):
    for piece in pieces(chunks, size):
        view = memoryview(piece)
        ctx.begin()
        while view:
            ctx.check()
            _, w, _ = select.select([], [fd], [], 1.0)
            n = 0
            if w:
                try:
                    n = os.write(fd, view)
                except BlockingIOError:
                    n = 0
                except OSError:
                    raise SendFailed("The printer was disconnected in the middle of the job.")
            if n:
                view = view[n:]
                ctx.sent += n
            else:
                ctx.waits()


def _see_out(fd: int, ctx: Sending) -> None:
    """Wait until the last bytes have left through a serial port.

    tcdrain does that, but it cannot be canceled and says nothing when the printer has stopped, and in Python 3.9
    no other thread runs meanwhile.  So it is only left to wait for the few bytes that the port itself holds.
    """
    import fcntl
    import termios
    before = None
    while True:
        ctx.check()
        try:
            left = int.from_bytes(fcntl.ioctl(fd, termios.TIOCOUTQ, bytes(4)), sys.byteorder)
        except (OSError, AttributeError):                # this port or this system does not count them
            break
        if not left:
            break
        if left == before:
            ctx.waits()
        else:
            ctx.moves()
        before = left
        time.sleep(0.05)
    ctx.moves()
    try:
        termios.tcdrain(fd)
    except termios.error:
        raise SendFailed("The printer was disconnected in the middle of the job.")


def _read_fd(fd: int, seconds: float) -> bytes:
    if not select.select([fd], [], [], seconds)[0]:
        return b""
    try:
        return os.read(fd, 4096)
    except BlockingIOError:
        return b""
    except OSError:
        raise SendFailed("The printer was disconnected in the middle of the job.")


def linux_device_id(path: str) -> Optional[Dict[str, str]]:
    """Read the IEEE 1284 ID through the kernel's usblp driver."""
    try:
        import fcntl
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except (ImportError, OSError):
        return None
    try:
        buf = bytearray(1024)
        fcntl.ioctl(fd, (2 << 30) | (len(buf) << 16) | (ord("P") << 8) | 1, buf)     # LPIOC_GET_DEVICE_ID
        return parse(bytes(buf)) or None
    except OSError:
        return None
    finally:
        os.close(fd)


# ---------------------------------------------------------------- USB

def usb_printers() -> List[Dict[str, object]]:
    """Every USB printer this computer can see, on any system."""
    found = []
    if sys.platform.startswith("linux"):
        for path in sorted(glob.glob("/dev/usb/lp*")):
            found.append({"path": path, "id": linux_device_id(path) or {}})
    elif os.name == "nt":
        from . import windows
        found += windows.usb_printers()
    if not found:
        found += _pyusb_printers()
    for f in found:
        did = f["id"]
        uri = "usb://%s/%s" % (quote(did.get("MFG", "Unknown"), safe=""), quote(did.get("MDL", "Printer"), safe=""))
        if did.get("SN"):
            uri += "?serial=" + quote(did["SN"], safe="")
        f["uri"] = uri
    return found


def _pyusb_printers():
    try:
        import usb.core
        import usb.util
        try:
            from libusb_package import get_libusb1_backend       # macOS has no libusb of its own
            backend = get_libusb1_backend()
        except ImportError:
            backend = None                                       # look for the system's
        out = []
        for dev in usb.core.find(find_all=True, backend=backend) or []:
            for cfg in dev:
                for intf in cfg:
                    if intf.bInterfaceClass == 7:
                        try:
                            raw = bytes(dev.ctrl_transfer(0xA1, 0, cfg.bConfigurationValue - 1,
                                                          intf.bInterfaceNumber << 8 | intf.bAlternateSetting, 1024, 2000))
                        except usb.core.USBError:
                            raw = b""
                        did = parse(raw) or {"MFG": "USB", "MDL": "%04x:%04x" % (dev.idVendor, dev.idProduct)}
                        out.append({"path": (dev, cfg, intf), "id": did, "pyusb": True})
                        break
        return out
    except Exception:                    # pyusb or libusb is not installed: nothing to add
        return []


class USB(Transport):
    scheme = "usb"
    title = "USB"

    def __init__(self, a):
        super().__init__(a)
        parts = [p for p in a.plain.split("/") if p]
        if not parts:
            raise PrintglotError("A USB address looks like usb://HP/LaserJet. Run 'printglot discover' to find yours.")
        self.make, self.model = parts[0], "/".join(parts[1:])
        self.serial = a.query.get("serial")

    def _find(self):
        near = None
        for f in usb_printers():
            did = f["id"]
            if self.serial and did.get("SN") == self.serial:
                return f
            if did.get("MFG", "").lower() == self.make.lower() and did.get("MDL", "").lower() == self.model.lower():
                near = near or f
        if near:
            return near
        raise Unreachable("The USB printer %s %s is not connected, or it is switched off." % (self.make, self.model))

    def device_id(self):
        try:
            return self._find()["id"]
        except Unreachable:
            return None

    def send(self, chunks, ctx):
        f = self._find()
        if f.get("pyusb"):
            return self._send_pyusb(f["path"], chunks, ctx)
        if os.name == "nt":
            from . import windows
            return windows.write_device(f["path"], chunks, ctx)
        fd = _open_device(f["path"])
        try:
            _write_fd(fd, chunks, ctx)
        finally:
            os.close(fd)

    @staticmethod
    def _send_pyusb(where, chunks, ctx):
        import usb.core
        import usb.util
        dev, cfg, intf = where
        num = intf.bInterfaceNumber
        detached = False
        try:
            if dev.is_kernel_driver_active(num):
                dev.detach_kernel_driver(num)
                detached = True
        except (NotImplementedError, usb.core.USBError):
            pass
        try:
            usb.util.claim_interface(dev, num)
            out = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(
                e.bEndpointAddress) == usb.util.ENDPOINT_OUT)
            for piece in pieces(chunks):
                view = memoryview(piece)
                ctx.begin()
                while view:
                    ctx.check()
                    try:
                        n = out.write(view, timeout=5000)
                    except usb.core.USBTimeoutError:
                        ctx.waits()
                        continue
                    except usb.core.USBError:
                        raise SendFailed("The USB printer was disconnected in the middle of the job.")
                    view = view[n:]
                    ctx.sent += n
        finally:
            usb.util.release_interface(dev, num)
            if detached:
                try:
                    dev.attach_kernel_driver(num)
                except usb.core.USBError:
                    pass


# ---------------------------------------------------------------- parallel and other device files

class Parallel(Transport):
    scheme = "parallel"
    title = "Parallel port (Centronics, LPT)"

    def __init__(self, a):
        super().__init__(a)
        self.path = a.plain
        if os.name == "nt":
            if not re.match(r"^/?LPT[1-9]$", self.path, re.I):
                raise PrintglotError("A parallel address looks like parallel://LPT1.")
            self.path = "\\\\.\\" + self.path.strip("/").upper()
        elif not re.match(r"^/dev/[A-Za-z0-9/_.\-]+$", self.path) or ".." in self.path:
            raise PrintglotError("A parallel address looks like parallel:///dev/lp0.")

    def device_id(self):
        return linux_device_id(self.path) if sys.platform.startswith("linux") else None

    def send(self, chunks, ctx):
        if os.name == "nt":
            from . import windows
            return windows.write_device(self.path, chunks, ctx)
        fd = _open_device(self.path)
        try:
            _write_fd(fd, chunks, ctx, 1024)
        finally:
            os.close(fd)


# ---------------------------------------------------------------- serial

class Serial(Transport):
    scheme = "serial"
    title = "Serial port (RS-232, current loop with an adapter)"

    def __init__(self, a):
        super().__init__(a)
        self.path = a.plain
        if os.name == "nt":
            if not re.match(r"^/?COM\d{1,3}$", self.path, re.I):
                raise PrintglotError("A serial address looks like serial://COM3?baud=9600.")
            self.path = self.path.strip("/").upper()
        elif not re.match(r"^/dev/[A-Za-z0-9/_.\-]+$", self.path) or ".." in self.path:
            raise PrintglotError("A serial address looks like serial:///dev/ttyUSB0?baud=9600.")
        q = a.query
        self.baud = int(a.number("baud", 9600))
        self.bits = int(a.number("bits", 8))
        self.stop = a.number("stop", 1)
        self.parity = q.get("parity", "n").lower()[:1]
        self.flow = q.get("flow", "rtscts").lower()
        if not (45 <= self.baud <= 4000000 and self.bits in (5, 6, 7, 8) and self.stop in (1, 1.5, 2)
                and self.parity in "noe" and self.flow in ("rtscts", "xonxoff", "none")):
            raise PrintglotError("Serial settings are baud, bits (5 to 8), parity (n, o, e), stop (1, 1.5, 2) and "
                                 "flow (rtscts, xonxoff, none).")

    def send(self, chunks, ctx):
        if os.name == "nt":
            from . import windows
            return windows.write_serial(self, chunks, ctx)
        import termios
        fd = _open_device(self.path)
        try:
            try:
                attrs = termios.tcgetattr(fd)
            except termios.error:
                raise PrintglotError("%s is not a serial port." % self.path)
            speed = getattr(termios, "B%d" % self.baud, None)
            cflag = {5: termios.CS5, 6: termios.CS6, 7: termios.CS7, 8: termios.CS8}[self.bits]
            cflag |= termios.CREAD | termios.CLOCAL
            if self.stop > 1:
                cflag |= termios.CSTOPB
            if self.parity != "n":
                cflag |= termios.PARENB | (termios.PARODD if self.parity == "o" else 0)
            if self.flow == "rtscts":
                cflag |= getattr(termios, "CRTSCTS", 0)
            iflag = (termios.IXON | termios.IXOFF) if self.flow == "xonxoff" else 0
            attrs[0], attrs[1], attrs[2], attrs[3] = iflag, 0, cflag, 0
            if speed is not None:
                attrs[4] = attrs[5] = speed
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            if speed is None:
                self._odd_speed(fd)
            # Small pieces, so a full printer buffer stops us quickly.
            in_turns(chunks, lambda part: _write_fd(fd, part, ctx, 256), lambda seconds: _read_fd(fd, seconds), ctx)
            _see_out(fd, ctx)
        except Canceled:
            try:
                termios.tcflush(fd, termios.TCOFLUSH)    # closing the port would wait for a printer that has stopped
            except termios.error:
                pass
            raise
        finally:
            os.close(fd)

    def _odd_speed(self, fd):
        """Unusual speeds, such as 45 baud for five-bit teletypes (Linux only)."""
        if not sys.platform.startswith("linux"):
            raise PrintglotError("%d baud is not available on this computer." % self.baud)
        import fcntl
        import struct
        TCGETS2, TCSETS2, BOTHER, CBAUD = 0x802C542A, 0x402C542B, 0o010000, 0o010017
        buf = bytearray(44)
        try:
            fcntl.ioctl(fd, TCGETS2, buf)
            v = list(struct.unpack("4IB19sII", buf))
            v[2] = v[2] & ~CBAUD | BOTHER
            v[6] = v[7] = self.baud
            fcntl.ioctl(fd, TCSETS2, struct.pack("4IB19sII", *v))
        except OSError:
            raise PrintglotError("This serial adapter cannot run at %d baud." % self.baud)


# ---------------------------------------------------------------- files

class File(Transport):
    scheme = "file"
    title = "Save to a file or folder"
    EXT = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/urf": ".urf", "image/pwg-raster": ".pwg",
           "application/PCLm": ".pclm", "application/postscript": ".ps", "text/plain": ".txt"}

    def __init__(self, a):
        super().__init__(a)
        self.path = a.plain
        if os.name == "nt":
            self.path = re.sub(r"^/+([A-Za-z]:)", r"\1", self.path)
        if not (os.path.isabs(self.path) or self.path.startswith(("/", "\\"))):      # on Windows, "/x" is a folder on the current drive
            raise PrintglotError("A file address needs a full path, for example file:///home/me/prints/")

    def send(self, chunks, ctx):
        path = self.path
        if path.endswith(("/", "\\")) or os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
            stem = re.sub(r"[^A-Za-z0-9._\- ]", "_", os.path.splitext(ctx.job.title)[0]).strip(" .")[:80] or "print"
            if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)$", stem.split(".")[0].strip(), re.I):
                stem = "print " + stem               # Windows keeps these names for its devices
            ext = self.EXT.get(ctx.content_type, ".prn")
            n = 1
            path = os.path.join(self.path, stem + ext)
            while os.path.exists(path):
                n += 1
                path = os.path.join(self.path, "%s-%d%s" % (stem, n, ext))
        # Finish under another name first, so a canceled job never leaves half a file.
        # Devices and pipes are written directly: they are not files to replace.
        special = os.path.exists(path) and not os.path.isfile(path)
        part = path if special else path + ".part"
        try:
            with open(part, "wb") as f:
                for c in chunks:
                    ctx.check()
                    ctx.begin()
                    f.write(c)
                    ctx.sent += len(c)
            if not special:
                os.replace(part, path)
                part = None
        except OSError as e:
            raise Unreachable("The file %s cannot be written (%s)." % (path, e.strerror))
        finally:
            if part and not special and os.path.exists(part):
                os.unlink(part)
        ctx.report("Saved to " + path)
