"""Networks and buses that no current computer speaks by itself.

AppleTalk leads to old LaserWriters and ImageWriters, and Commodore's serial bus to the MPS printers.  A free
program still speaks each of them, and Printglot hands the job over to it.
"""
from __future__ import annotations

import errno
import re
import shutil
import subprocess
import tempfile

from ..errors import PrintglotError, SendFailed, Unreachable
from .base import Transport, pieces, shut


def _hand_over(command, chunks, ctx, seconds: float = 600) -> None:
    """Pour the job into another program and wait until that has passed it on."""
    with tempfile.TemporaryFile() as said:
        p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=said)
        try:
            try:
                for part in pieces(chunks, 1024):
                    ctx.check()
                    ctx.begin()
                    p.stdin.write(part)
                    p.stdin.flush()
                    ctx.sent += len(part)
                p.stdin.close()
            except OSError as e:                         # it gave up; its exit code says so
                if e.errno not in (errno.EPIPE, errno.EINVAL):       # Windows has two names for a closed pipe
                    raise
            code = p.wait(seconds)
        except subprocess.TimeoutExpired:
            raise SendFailed("The printer stopped taking data.")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            shut(p.stdin)
        if code:
            said.seek(0)
            why = "".join(c for c in said.read(2000).decode("utf-8", "replace").strip().split("\n")[-1] if c.isprintable())
            raise (SendFailed if ctx.sent > 4096 else Unreachable)("The printer could not be reached%s." % (": " + why[:200].rstrip(".") if why else ""))


class AppleTalk(Transport):
    scheme = "appletalk"
    title = "AppleTalk (old LaserWriters and ImageWriters on a network), through Netatalk"

    def __init__(self, a):
        super().__init__(a)
        self.name = a.plain.strip("/")
        part = r"[^:@*=\x00-\x1f]{1,32}"
        if not re.match(r"^(?!-)%s(:%s)?(@(%s|\*))?$" % (part, part, part), self.name):
            raise PrintglotError("An AppleTalk address looks like appletalk://Office Printer or appletalk://Office Printer:LaserWriter@Zone.")

    def send(self, chunks, ctx):
        exe = shutil.which("pap")
        if not exe:
            raise Unreachable("AppleTalk needs the 'pap' program from Netatalk, on Linux or NetBSD. A computer on LocalTalk's round "
                              "plugs also needs a bridge to Ethernet.")
        patient = self.address.query.get("eof", "yes") != "no"      # some printers never say that they are done
        _hand_over([exe] + ([] if patient else ["-E"]) + ["-p", self.name], chunks, ctx)


class CommodoreBus(Transport):
    scheme = "cbm"
    title = "Commodore's serial bus, through a USB adapter such as ZoomFloppy and OpenCBM"

    def __init__(self, a):
        super().__init__(a)
        m = re.match(r"^([4-7])(?:/(\d{1,2}))?/?$", a.plain or "4")
        if not m or int(m.group(2) or 0) > 15:
            raise PrintglotError("A Commodore address is the number set on the printer: cbm://4 or cbm://5.")
        self.device, self.channel = m.group(1), m.group(2) or "0"

    def send(self, chunks, ctx):
        exe = shutil.which("cbmctrl")
        if not exe:
            raise Unreachable("Commodore printers need OpenCBM (its program cbmctrl) and a USB adapter for their serial bus, such as ZoomFloppy.")

        def say(*words):
            try:
                r = subprocess.run([exe, *words], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                return False
            return r.returncode == 0
        if not say("lock"):
            raise Unreachable("The adapter for the Commodore bus does not answer. Check its USB cable.")
        try:
            if not say("listen", self.device, self.channel):
                raise Unreachable("No Commodore printer answers as number %s. Check that it is on, and the number switch on its back." % self.device)
            try:
                _hand_over([exe, "write"], chunks, ctx, 1800)
            finally:
                say("unlisten")
        finally:
            say("unlock")
