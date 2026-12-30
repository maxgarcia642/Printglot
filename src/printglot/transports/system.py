"""Printers this computer already knows how to use.

If any driver on this computer can reach the printer, Printglot can too, and can
then share it with every phone, tablet and computer in the house.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Dict, List

from ..errors import PrintglotError, SendFailed, Unreachable
from .base import Transport

_ENV = dict(os.environ, LC_ALL="C")


def system_queues() -> List[Dict[str, str]]:
    if os.name == "nt":
        from . import windows
        return windows.queues()
    exe = shutil.which("lpstat")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=10, env=_ENV)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.splitlines():
        m = re.match(r"^device for (.+?): (\S+)$", line)
        if m:
            out.append({"name": m.group(1), "device": m.group(2)})
    return out


class Queue(Transport):
    scheme = "queue"
    title = "A printer already set up on this computer"

    def __init__(self, a):
        super().__init__(a)
        self.name = a.plain.strip("/") if os.name != "nt" else a.plain
        if not self.name or len(self.name) > 220 or self.name.startswith("-"):
            raise PrintglotError("A queue address looks like queue://Printer Name.")

    def send(self, chunks, ctx):
        document = ctx.content_type == "application/pdf"
        if os.name == "nt":
            from . import windows
            if document:
                with tempfile.TemporaryDirectory(prefix="pg-") as d:
                    p = os.path.join(d, "job.pdf")
                    with open(p, "wb") as f:
                        for c in chunks:
                            f.write(c)
                    return windows.print_pdf(self.name, p, ctx)
            return windows.write_queue(self.name, chunks, ctx)
        lp = shutil.which("lp")
        if not lp:
            raise Unreachable("This computer has no print system (CUPS) installed.")
        cmd = [lp, "-s", "-d", self.name, "-t", re.sub(r"[^\w .\-]", "_", ctx.job.title)[:100] or "job"]
        if document:
            j = ctx.job
            cmd += ["-n", str(max(1, j.copies)), "-o", "sides=" + j.sides]
            if j.media:
                cmd += ["-o", "media=" + j.media]
            if j.color == "monochrome":
                cmd += ["-o", "print-color-mode=monochrome"]
        else:
            cmd += ["-o", "raw"]
        with tempfile.NamedTemporaryFile(prefix="pg-", suffix=".pdf" if document else ".prn", delete=False) as f:
            try:
                for c in chunks:
                    ctx.check()
                    f.write(c)
                size = f.tell()
                f.close()
                ctx.begin()
                r = subprocess.run(cmd + [f.name], capture_output=True, text=True, timeout=300, env=_ENV)
                ctx.sent += size
            finally:
                os.unlink(f.name)
        if r.returncode:
            text = r.stderr.lower()
            if "does not exist" in text or "no such" in text or "unknown" in text:
                raise Unreachable("This computer has no printer called '%s'." % self.name)
            raise SendFailed("The computer's print system refused the job.")


