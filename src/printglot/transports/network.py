"""Printers on the network: raw port 9100, LPD, Windows shares, and Bluetooth."""
from __future__ import annotations

import os
import re
import select
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Dict, Iterable, Optional

from ..deviceid import clean, parse
from ..errors import CHECK, PrintglotError, SendFailed, Unreachable
from ..talk import in_turns
from .base import Sending, Transport, pieces, shut


def connect(host: str, port: int, timeout: float = 8.0) -> socket.socket:
    try:
        return socket.create_connection((host, port), timeout)
    except socket.gaierror:
        raise Unreachable("The name %s was not found on the network." % host)
    except (OSError, socket.timeout):
        raise Unreachable("The printer at %s (port %d) is not answering. %s" % (host, port, CHECK))


def push(sock: socket.socket, chunks: Iterable[bytes], ctx: Sending) -> None:
    """Send everything, waiting as long as the printer needs (it may be out of paper)."""
    sock.setblocking(False)
    for piece in pieces(chunks):
        view = memoryview(piece)
        since = time.monotonic()
        warned = False
        ctx.begin()
        while view:
            ctx.check()
            r, w, _ = select.select([sock], [sock], [], 1.0)
            if r:
                try:
                    if not sock.recv(4096) and not w:
                        raise SendFailed("The printer closed the connection in the middle of the job.")
                except BlockingIOError:
                    pass
                except OSError:
                    raise SendFailed("The connection to the printer was lost in the middle of the job.")
            if w:
                try:
                    n = sock.send(view)
                except BlockingIOError:
                    n = 0
                except OSError:
                    raise SendFailed("The connection to the printer was lost in the middle of the job.")
                if n:
                    view = view[n:]
                    ctx.sent += n
                    since = time.monotonic()
                    if warned:
                        ctx.report("")
                        warned = False
                    continue
            if not warned and time.monotonic() - since > 20:
                ctx.report("The printer has stopped accepting data. Check for a paper or cover problem.")
                warned = True


def converse(sock: socket.socket, chunks: Iterable[bytes], ctx: Sending) -> None:
    """Send a job, and listen where the job says that the printer has to answer first."""
    def read(seconds: float) -> bytes:
        if not select.select([sock], [], [], seconds)[0]:
            return b""
        try:
            said = sock.recv(4096)
        except BlockingIOError:
            return b""
        except OSError:
            said = b""
        if not said:
            raise SendFailed("The printer closed the connection in the middle of the job.")
        return said
    in_turns(chunks, lambda part: push(sock, part, ctx), read, ctx)


def finish(sock: socket.socket, wait: float) -> None:
    """Close politely, so the last bytes are not thrown away."""
    try:
        sock.shutdown(socket.SHUT_WR)
        sock.settimeout(1.0)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                if not sock.recv(4096):
                    break
            except socket.timeout:
                continue
    except OSError:
        pass
    finally:
        sock.close()


class Socket(Transport):
    scheme = "socket"
    title = "Network, raw port 9100 (JetDirect, AppSocket)"

    def __init__(self, a):
        super().__init__(a)
        self.host = a.need_host()
        self.port = a.port or 9100

    def send(self, chunks, ctx):
        s = connect(self.host, self.port)
        try:
            converse(s, chunks, ctx)
        except BaseException:
            s.close()
            raise
        finish(s, self.address.number("wait", 5))

    def device_id(self) -> Optional[Dict[str, str]]:
        """Ask in PJL.  Printers without PJL stay silent (or, rarely, print the question)."""
        try:
            s = connect(self.host, self.port, 4)
        except Unreachable:
            return None
        try:
            s.sendall(b"\x1b%-12345X@PJL INFO ID\r\n\x1b%-12345X")
            s.settimeout(2.5)
            data = b""
            while b"\x0c" not in data and len(data) < 4096:
                b = s.recv(1024)
                if not b:
                    break
                data += b
        except OSError:
            data = b"" if "data" not in locals() else data
        finally:
            s.close()
        m = re.search(rb'INFO ID\s*"?([^"\s][^"\r\n]*)', data)
        if not m:
            return None
        name = clean(m.group(1).decode("latin-1"))
        if "MDL:" in name.upper():
            return parse(name)
        make = name.split(" ")[0]
        if make.upper() in ("LASERJET", "DESKJET", "OFFICEJET", "DESIGNJET", "COLOR"):
            make = "HP"
        return {"MFG": make, "MDL": name}


class LPD(Transport):
    scheme = "lpd"
    title = "Network, LPD/LPR (RFC 1179)"

    def __init__(self, a):
        super().__init__(a)
        self.host = a.need_host()
        self.port = a.port or 515
        self.queue = a.path.strip("/") or "lp"
        if not re.match(r"^[\w.\-/ ]{1,100}$", self.queue):
            raise PrintglotError("The LPD queue name has characters that are not allowed.")

    def _ack(self, s, what):
        try:
            b = s.recv(1)
        except OSError:
            b = b""
        if b != b"\0":
            raise Unreachable("The printer refused the job (%s). Check the queue name '%s'." % (what, self.queue))

    def send(self, chunks, ctx):
        host = re.sub(r"[^A-Za-z0-9\-]", "", socket.gethostname())[:31] or "printglot"
        num = "%03d" % (int(time.time() * 10) % 1000)
        user = clean(ctx.job.user, 31).replace(" ", "_") or "user"
        title = clean(ctx.job.title, 99).encode("ascii", "replace").decode("ascii")
        # LPD wants the size before the data, so the job is prepared in full first.
        with tempfile.TemporaryFile() as f:
            for c in chunks:
                ctx.check()
                f.write(c)
            size = f.tell()
            f.seek(0)
            s = connect(self.host, self.port)
            try:
                s.settimeout(60)
                s.sendall(b"\x02" + self.queue.encode() + b"\n")
                self._ack(s, "queue")
                name = num + host
                control = ("H%s\nP%s\nJ%s\nldfA%s\nUdfA%s\nN%s\n" % (host, user, title, name, name, title)).encode()
                s.sendall(b"\x02%d cfA%s\n" % (len(control), name.encode()))
                self._ack(s, "control file")
                s.sendall(control + b"\0")
                self._ack(s, "control file")
                s.sendall(b"\x03%d dfA%s\n" % (size, name.encode()))
                self._ack(s, "data file")
                push(s, iter(lambda: f.read(65536), b""), ctx)
                s.setblocking(True)
                s.settimeout(600)
                s.sendall(b"\0")
                try:
                    ok = s.recv(1)
                except OSError:
                    ok = b""
                if ok not in (b"\0", b""):
                    raise SendFailed("The printer reported a problem after receiving the job.")
            finally:
                s.close()


class SMB(Transport):
    scheme = "smb"
    title = "Printer shared by a Windows computer"

    def __init__(self, a):
        super().__init__(a)
        parts = [p for p in a.plain.replace("\\", "/").split("/") if p]
        ok = re.compile(r"^[\w.\- $]{1,80}$")
        if len(parts) != 2 or not all(ok.match(p) and not p.startswith("-") for p in parts):
            raise PrintglotError("A shared printer address looks like smb://computer/printer.")
        self.server, self.share = parts

    def send(self, chunks, ctx):
        if os.name == "nt":
            try:
                f = open("\\\\%s\\%s" % (self.server, self.share), "wb", buffering=0)
            except OSError:
                raise Unreachable("The shared printer \\\\%s\\%s is not available." % (self.server, self.share))
            with f:
                for p in pieces(chunks):
                    ctx.check()
                    ctx.begin()
                    f.write(p)
                    ctx.sent += len(p)
            return
        exe = shutil.which("smbclient")
        if not exe:
            raise PrintglotError("Printing to a Windows share needs the 'smbclient' program (Samba).")
        auth = os.environ.get("PRINTGLOT_SMB_AUTH_FILE")        # never a password in the address
        cmd = [exe, "//%s/%s" % (self.server, self.share)] + (["-A", auth] if auth else ["-N"]) + ["-c", "print -"]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for c in pieces(chunks):
                ctx.check()
                ctx.begin()
                p.stdin.write(c)
                ctx.sent += len(c)
            p.stdin.close()
        except BrokenPipeError:
            pass
        except BaseException:
            p.kill()
            raise
        finally:
            shut(p.stdin)
        said = p.stdout.read().decode("utf-8", "replace")
        name = "The shared printer //%s/%s" % (self.server, self.share)
        if p.wait(120) or "NT_STATUS_" in said:
            why = re.search(r"NT_STATUS_(\w+)", said)
            why = why.group(1) if why else ""
            if why in ("ACCESS_DENIED", "LOGON_FAILURE", "ACCOUNT_DISABLED", "PASSWORD_EXPIRED"):
                raise PrintglotError(name + " needs a user name and password. Put them in a Samba credentials file "
                                     "and set PRINTGLOT_SMB_AUTH_FILE to its path.")
            if why in ("BAD_NETWORK_NAME", "OBJECT_NAME_NOT_FOUND", "BAD_DEVICE_TYPE"):
                raise Unreachable("%s has no shared printer called '%s'." % (self.server, self.share))
            raise Unreachable(name + " is not available" + (" (%s)." % why.replace("_", " ").lower() if why else "."))


class Bluetooth(Transport):
    scheme = "bluetooth"
    title = "Bluetooth (serial port profile)"

    def __init__(self, a):
        super().__init__(a)
        m = re.match(r"^((?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2})(?:/(\d{1,2}))?/?$", a.plain)
        if not m:
            raise PrintglotError("A Bluetooth address looks like bluetooth://00:11:22:33:44:55 "
                                 "(add /2 for channel 2).")
        self.mac = m.group(1).replace("-", ":").upper()
        self.channel = int(m.group(2) or 1)

    def send(self, chunks, ctx):
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise PrintglotError("This computer's Python has no Bluetooth support. On a Mac, pair the printer and "
                                 "use its serial port instead: serial:///dev/cu.PrinterName")
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        s.settimeout(15)
        try:
            s.connect((self.mac, self.channel))
        except OSError:
            s.close()
            raise Unreachable("The Bluetooth printer is not answering. Switch it on and pair it with this computer first.")
        try:
            converse(s, chunks, ctx)
            time.sleep(1.5)                      # cheap modules drop data still in their buffer
        finally:
            s.close()
