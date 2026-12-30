"""Printers that take a job as an upload: FTP, e-mail and Bluetooth object push."""
from __future__ import annotations

import ftplib
import os
import re
import smtplib
import socket
import ssl
import struct
import time
from email.message import EmailMessage
from typing import Dict, Tuple

from ..deviceid import clean
from ..errors import PrintglotError, SendFailed, Unreachable
from ..mdns import local_addresses
from .base import Sending, Transport
from .network import connect


def _secrets(variable: str) -> Dict[str, str]:
    """User name and password from a file that only its owner reads.  Never from the address, which ends up in logs."""
    path = os.environ.get(variable)
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            pairs = (line.partition("=") for line in f if "=" in line)
            return {k.strip().lower(): v.strip() for k, _, v in pairs}
    except OSError:
        raise PrintglotError("The file named in %s cannot be read." % variable)


class _Reader:
    """The job as a file, for libraries that want to read one."""

    def __init__(self, chunks, ctx: Sending):
        self.chunks, self.ctx, self.buf = iter(chunks), ctx, b""

    def read(self, n: int = 65536) -> bytes:
        self.ctx.check()
        while len(self.buf) < n:
            c = next(self.chunks, None)
            if c is None:
                break
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        if out:
            self.ctx.begin()
            self.ctx.sent += len(out)
        return out


EXTENSION = {"application/pdf": "pdf", "image/jpeg": "jpg", "application/postscript": "ps", "image/png": "png",
             "image/pwg-raster": "pwg", "image/urf": "urf"}


class FTP(Transport):
    scheme = "ftp"
    title = "Network, FTP upload (many office, label and mainframe printers)"

    def __init__(self, a):
        super().__init__(a)
        self.host = a.need_host()
        self.port = a.port or 21
        self.folder = a.path.strip("/")
        if any(ord(c) < 32 for c in self.folder) or ".." in self.folder:
            raise PrintglotError("The folder in the FTP address has characters that are not allowed.")

    def send(self, chunks, ctx):
        login = _secrets("PRINTGLOT_FTP_AUTH_FILE")
        name = "printglot-%d.%s" % (int(time.time() * 100) % 10 ** 8, EXTENSION.get(ctx.content_type, "prn"))
        ftp = ftplib.FTP(timeout=60)
        try:
            ftp.connect(self.host, self.port, timeout=10)
            ftp.login(login.get("username", "anonymous"), login.get("password", "printglot@"))
            if self.folder:
                ftp.cwd(self.folder)
        except ftplib.error_perm as e:
            ftp.close()
            raise PrintglotError("The printer refused the FTP login or folder (%s). Put a user name and password in a file and set "
                                 "PRINTGLOT_FTP_AUTH_FILE to its path." % clean(str(e), 60))
        except (OSError, EOFError, ftplib.Error):
            ftp.close()
            raise Unreachable("The printer at %s is not answering FTP. Check that it is on and that FTP printing is enabled." % self.host)
        try:
            ftp.storbinary("STOR " + name, _Reader(chunks, ctx), 16384)
            try:
                ftp.quit()
            except (OSError, EOFError, ftplib.Error):
                pass
        except (OSError, EOFError, ftplib.Error) as e:
            if ctx.sent:
                raise SendFailed("The FTP upload to the printer broke off (%s)." % clean(str(e), 60))
            raise Unreachable("The printer did not take the FTP upload (%s)." % clean(str(e), 60))
        finally:
            ftp.close()


class Mail(Transport):
    scheme = "mail"
    title = "E-mail to a printer that has its own address (Epson Email Print, HP ePrint)"

    def __init__(self, a):
        super().__init__(a)
        self.to = a.plain.strip("/")
        self.server, _, port = a.query.get("server", "").partition(":")
        self.sender = a.query.get("from", "")
        address = re.compile(r"^[\w.+\-]{1,64}@[\w\-]+(\.[\w\-]+)+$")
        if not address.match(self.to) or not address.match(self.sender) or not re.match(r"^[\w.\-]+$", self.server):
            raise PrintglotError("A mail address for a printer looks like "
                                 "mail://my-printer@print.epsonconnect.com?server=smtp.example.com:587&from=me@example.com")
        if port and not port.isdigit():
            raise PrintglotError("The port of the mail server must be a number.")
        self.port = int(port or 587)

    def send(self, chunks, ctx):
        login = _secrets("PRINTGLOT_MAIL_AUTH_FILE")
        body = b"".join(self._checked(chunks, ctx))
        if len(body) > 20_000_000:
            raise PrintglotError("This document is too large to send by e-mail (over 20 MB).")
        kind = ctx.content_type if "/" in ctx.content_type else "application/octet-stream"
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.sender, self.to, clean(ctx.job.title, 80) or "Document"
        m.set_content("")
        stem = re.sub(r"[^A-Za-z0-9 _\-]", "_", os.path.splitext(ctx.job.title)[0]).strip()[:60] or "document"
        m.add_attachment(body, maintype=kind.split("/")[0], subtype=kind.split("/")[1],
                         filename="%s.%s" % (stem, EXTENSION.get(kind, "prn")))
        safe = ssl.create_default_context()
        here = "[%s]" % (local_addresses() or ["127.0.0.1"])[0]       # else Python asks a name server who this computer is
        try:
            box = smtplib.SMTP_SSL(self.server, self.port, here, timeout=30, context=safe) if self.port == 465 else \
                smtplib.SMTP(self.server, self.port, here, timeout=30)
        except (OSError, smtplib.SMTPException):
            raise Unreachable("The mail server %s is not answering." % self.server)
        try:
            box.ehlo()
            if self.port != 465 and box.has_extn("starttls"):
                box.starttls(context=safe)
                box.ehlo()
            elif self.port != 465 and login:
                raise PrintglotError("The mail server offers no encryption, so the password was not sent.")
            if login:
                box.login(login.get("username", ""), login.get("password", ""))
            ctx.check()
            ctx.begin()
            box.send_message(m)
            ctx.sent += len(body)
        except smtplib.SMTPAuthenticationError:
            raise PrintglotError("The mail server did not accept the user name or password. Put them in a file and set "
                                 "PRINTGLOT_MAIL_AUTH_FILE to its path.")
        except ssl.SSLError:
            raise PrintglotError("The mail server's certificate could not be checked, so nothing was sent.")
        except (OSError, smtplib.SMTPException) as e:
            refused = isinstance(e, smtplib.SMTPException) and not isinstance(e, smtplib.SMTPServerDisconnected)
            if ctx.begun and not refused:                    # it may have arrived all the same
                raise SendFailed("The connection to the mail server was lost while it took the message.")
            raise Unreachable("The mail server did not take the message (%s)." % clean(type(e).__name__, 40))
        finally:
            try:
                box.close()
            except OSError:
                pass

    @staticmethod
    def _checked(chunks, ctx):
        for c in chunks:
            ctx.check()
            yield c


class OBEX(Transport):
    """What a phone does when it "shares a picture by Bluetooth".  Small photo printers take JPEG files this way."""
    scheme = "obex"
    title = "Bluetooth object push (Polaroid PoGo and other small photo printers)"

    def __init__(self, a):
        super().__init__(a)
        m = re.match(r"^((?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2})(?:/(\d{1,2}))?/?$", a.plain)
        self.mac = m.group(1).replace("-", ":").upper() if m else ""
        self.channel = int(m.group(2) or 0) if m else 0
        if not m:
            self.host = a.need_host()
            self.port = a.port or 650

    def _open(self) -> Tuple[socket.socket, int]:
        if not self.mac:
            s = connect(self.host, self.port)
            s.settimeout(60)
            return s, self._hello(s)
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise PrintglotError("This computer's Python has no Bluetooth support, so it cannot push files to a printer.")
        for channel in [self.channel] if self.channel else range(1, 13):       # the printer knows the number; try until it says hello
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            s.settimeout(8)
            try:
                s.connect((self.mac, channel))
                size = self._hello(s)
                s.settimeout(60)
                return s, size
            except (OSError, SendFailed):
                s.close()
        raise Unreachable("The Bluetooth printer is not answering. Switch it on and pair it with this computer first.")

    @staticmethod
    def _reply(s: socket.socket) -> bytes:
        out = b""
        try:
            while len(out) < 3 or len(out) < struct.unpack(">H", out[1:3])[0]:
                b = s.recv(4096)
                if not b:
                    raise OSError("closed")
                out += b
        except OSError:
            raise SendFailed("The printer closed the connection in the middle of the job.")
        return out

    def _hello(self, s: socket.socket) -> int:
        s.sendall(b"\x80" + struct.pack(">HBBH", 7, 0x10, 0, 8192))
        r = self._reply(s)
        if r[0] != 0xA0 or len(r) < 7:
            raise SendFailed("The printer did not accept the Bluetooth file transfer.")
        return max(255, min(8192, struct.unpack(">H", r[5:7])[0]))

    def send(self, chunks, ctx):
        data = b"".join(Mail._checked(chunks, ctx))
        ext = EXTENSION.get(ctx.content_type, "jpg" if data[:2] == b"\xff\xd8" else "prn")
        kind = {"jpg": b"image/jpeg", "png": b"image/png", "pdf": b"application/pdf"}.get(ext, b"application/octet-stream") + b"\0"
        name = ("print." + ext).encode("utf-16-be") + b"\0\0"
        s, size = self._open()
        try:
            head = (b"\x01" + struct.pack(">H", 3 + len(name)) + name + b"\x42" + struct.pack(">H", 3 + len(kind)) + kind
                    + b"\xc3" + struct.pack(">I", len(data)))
            at = 0
            while True:
                ctx.check()
                room = size - 3 - len(head) - 3
                part, at = data[at:at + room], at + room
                last = at >= len(data)
                packet = head + (b"\x49" if last else b"\x48") + struct.pack(">H", 3 + len(part)) + part
                ctx.begin()
                s.sendall((b"\x82" if last else b"\x02") + struct.pack(">H", 3 + len(packet)) + packet)
                answer = self._reply(s)[0]
                if answer != (0xA0 if last else 0x90):
                    raise SendFailed("The printer refused the picture. It may be busy, or it may not know this format.")
                ctx.sent += len(part)
                head = b""
                if last:
                    break
            s.sendall(b"\x81\x00\x03")
            try:
                self._reply(s)
            except SendFailed:
                pass
        except OSError:
            raise SendFailed("The Bluetooth connection was lost in the middle of the job.")
        finally:
            s.close()
