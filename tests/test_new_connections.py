"""Bluetooth Low Energy, Canon's BJNP, FTP, e-mail, Bluetooth object push, and printers that fetch their jobs."""
import gc
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np
import pytest

import fake_bleak as F
import more_decoders as M
from printglot import langs
from printglot.errors import Canceled, PrintglotError, SendFailed, Unreachable
from printglot.page import JobOptions
from printglot.talk import Step
from printglot.transports import Sending, ble, canon, oldbus, open_transport, pickup
from test_languages import ink, make, same
from test_new_languages import steps

BASE = "0000%s-0000-1000-8000-00805f9b34fb"


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(what, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.05)
    return False


# ---------------------------------------------------------------- Bluetooth Low Energy

@pytest.fixture
def radio(monkeypatch):
    devices = []
    monkeypatch.setitem(sys.modules, "bleak", F.module(devices))
    monkeypatch.setattr(ble, "LINGER", 0.05)
    return devices


def cat_device(printer, **kw):
    w = ["write-without-response"]
    return F.Device("AA:BB:CC:00:11:22", "GB03", [
        F.Service(BASE % "1800", [F.Channel(BASE % "2a00", ["read", "write"])]),
        F.Service(BASE % "ae30", [F.Channel(BASE % "ae01", w, 100), F.Channel(BASE % "ae02", ["notify"]), F.Channel(BASE % "ae03", w, 180)])],
        printer, lanes={BASE % "ae03": "data"}, **kw)


class Ear:
    """Keeps what it hears and says nothing, apart from the last question of a cat printer."""

    def __init__(self):
        self.data = b""

    def hear(self, data, lane=""):
        self.data += data
        return bytes.fromhex("5178a30101000000ff") if self.data.endswith(bytes.fromhex("5178a30001000000ff")) else b""


def test_ble_cat_printer(sample, radio, evidence):
    device = cat_device(Ear(), pause_after=12)
    radio.append(device)
    pages, job = steps(sample, make("cat"))
    ctx = Sending()
    open_transport("ble://gb03?pace=0").send(iter(job), ctx)
    page, _ = M.cat(device.printer.data, 384)
    same(page, pages[0])
    assert device.connected == 0 and ctx.sent == len(device.printer.data)
    assert {len(p) for _, p in device.pieces} <= set(range(1, 101)) and {c for c, _ in device.pieces} == {"ae01"}
    assert device.while_held == 0                         # nothing went out between "wait" and "go on"
    evidence("connection:ble", "stand-ins for the radio and for a cat printer", "the page arrived whole, and nothing was sent while the printer asked to wait", False)


def test_ble_two_channels_and_answers(sample, radio):
    device = cat_device(M.MXW01())
    radio.append(device)
    pages, job = steps(sample, make("cat", options={"dialect": "22"}))
    open_transport("ble://AA:BB:CC:00:11:22?pace=0").send(iter(job), Sending())
    same(device.printer.pages[0], pages[0])
    assert {c for c, _ in device.pieces} == {"ae01", "ae03"}
    device.printer.trouble = 1
    with pytest.raises(Unreachable, match="no paper"):
        open_transport("ble://GB03?pace=0").send(iter(job), Sending())
    assert device.connected == 0


def test_ble_niimbot(sample, radio, evidence):
    one = F.Channel("bef8d6c9-9c21-4c9e-b632-bd58c1009f9f", ["write-without-response", "notify"], 60)
    radio.append(F.Device("AA:BB:CC:00:11:33", "D110-G123", [F.Service("e7810a71-73ae-499d-8c15-faa9aef0c3f2", [one])], M.NiimbotPrinter(96)))
    p = make("niimbot", media="om_12x40-label_12x40mm", options={"model": "D110"})
    pages, job = steps(sample, p, JobOptions(copies=2), limit=2)
    open_transport("ble://D110-G123?pace=0").send(iter(job), Sending())
    printer = radio[0].printer
    assert len(printer.pages) == 2 and printer.copies == [2, 2]
    same(printer.pages[1], pages[1])
    evidence("connection:ble", "stand-ins for the radio and for a Niimbot D110", "two pages, each message sent only after the last answer", False)


def test_ble_letratag(tmp_path, radio, evidence):
    from test_new_languages import wide_label
    n = "be3dd65%d-2b3d-42f1-99c1-f0f749dd0678"
    radio.append(F.Device("58:CF:79:00:11:22", "Letratag 58CF79001122", [F.Service(n % 0, [F.Channel(n % 1, ["write"]), F.Channel(n % 2, ["notify"])])],
                          M.LetraTagPrinter()))
    _, job = steps(wide_label(tmp_path), make("letratag"), JobOptions(copies=2))
    open_transport("ble://Letratag 58CF79001122").send(iter(job), Sending())
    assert len(radio[0].printer.labels) == 2 and max(len(p) for _, p in radio[0].pieces) > 180
    evidence("connection:ble", "stand-ins for the radio and for a LetraTag 200B", "two labels arrived whole", False)


def test_ble_trouble(radio, monkeypatch):
    job = [b"\0" * 50]
    with pytest.raises(Unreachable, match="not found"):
        open_transport("ble://Nobody").send(iter(job), Sending())
    dead = cat_device(Ear())
    dead.broken = True
    radio.append(dead)
    with pytest.raises(Unreachable, match="phone app"):
        open_transport("ble://GB03").send(iter(job), Sending())
    radio[:] = [F.Device("AA:BB:CC:00:11:44", "Watch", [F.Service(BASE % "180d", [F.Channel(BASE % "2a37", ["notify"])])], Ear())]
    with pytest.raises(PrintglotError, match="does not look like a printer"):
        open_transport("ble://Watch").send(iter(job), Sending())
    # an unknown maker with one channel to write and one that answers; or one named in the address
    odd = F.Service("12345678-0000-1000-8000-00805f9b34fb", [F.Channel(BASE % "fff2", ["write-without-response"], 30), F.Channel(BASE % "fff1", ["notify"]),
                                                             F.Channel(BASE % "fff3", ["write"], 30)])
    radio[:] = [F.Device("AA:BB:CC:00:11:55", "Odd One", [odd], Ear())]
    open_transport("ble://Odd%20One").send(iter(job), Sending())
    assert radio[0].printer.data == job[0] and radio[0].pieces[0][0] == "fff2"
    radio[0].pieces.clear()
    open_transport("ble://Odd One?write=FFF3&answer=fff1").send(iter(job), Sending())
    assert [c for c, _ in radio[0].pieces] == ["fff3"]    # a channel that confirms takes the message whole
    ctx = Sending()
    ctx.cancel.set()
    with pytest.raises(Canceled):
        open_transport("ble://Odd One").send(iter(job), ctx)
    for bad in ("ble://", "ble://" + "x" * 90, "ble://P?write=zz"):
        with pytest.raises(PrintglotError):
            open_transport(bad)
    monkeypatch.setattr(ble, "available", lambda: False)
    with pytest.raises(PrintglotError, match=re.escape(sys.executable) + " -m pip install bleak"):
        open_transport("ble://Odd One").send(iter(job), Sending())
    assert ble.nearby() == []


def test_ble_scan(radio):
    """What a scan finds is named and given its language, and watches and headphones are left out."""
    from printglot.discovery import by_radio
    nii, sound = "e7810a71-73ae-499d-8c15-faa9aef0c3f2", BASE % "180d"
    radio += [cat_device(Ear())] + [F.Device("AA:BB:CC:00:11:%02d" % i, name, [F.Service(uuid, [])], Ear()) for i, (name, uuid) in enumerate([
        ("Watch", sound), ("D110-G123456", nii), ("B21_Pro-X1", nii), ("Strange", nii), ("INSTAX-12345678(IOS)", sound), ("M110", BASE % "ff00"),
        ("Printer001", BASE % "18f0"), ("MXW01", BASE % "ae30")])]
    found = {e["name"]: e for e in by_radio(0.1)}
    assert "Watch" not in found and found["GB03"]["uri"] == "ble://AA:BB:CC:00:11:22"
    assert {n: e["language"] for n, e in found.items()} == {
        "GB03": "cat", "D110-G123456": "niimbot", "B21_Pro-X1": "niimbot", "Strange": "niimbot", "INSTAX-12345678(IOS)": "instax", "M110": "phomemo",
        "Printer001": "escpos", "MXW01": "cat"}


def test_ble_printer_is_added_by_its_name(radio, tmp_path):
    from printglot.app import App
    radio.append(cat_device(M.MXW01()))
    radio[0].name = "MXW01"
    a = App(str(tmp_path), port=0, bind="127.0.0.1", announce=False)
    p = a.add("ble://AA:BB:CC:00:11:22", name="Tiny")
    assert (p.language, p.options, p.make_model) == ("cat", {"dialect": "22"}, "Cat printer MXW01")
    p = a.add("ble://AA:BB:CC:00:11:99", name="Label", model="Niimbot D110")
    assert (p.language, p.options, p.media) == ("niimbot", {"model": "D110"}, "om_12x40-label_12x40mm")


def test_steps_over_a_serial_line(sample):
    """The same conversation with a wire instead of a radio."""
    if os.name == "nt":
        pytest.skip("uses a Unix pseudo terminal")
    import pty
    import tty
    master, slave = pty.openpty()
    tty.setraw(slave)
    printer, stop = M.NiimbotPrinter(384), threading.Event()

    def device():
        while not stop.is_set():
            try:
                os.write(master, printer.hear(os.read(master, 4096)))
            except OSError:
                return
    threading.Thread(target=device, daemon=True).start()
    pages, job = steps(sample, make("niimbot", options={"model": "B1"}))
    try:
        open_transport("serial://%s?baud=115200&flow=none" % os.ttyname(slave)).send(iter(job), Sending())
    finally:
        stop.set()
        os.close(slave)
    same(printer.pages[0], pages[0])
    assert printer.log[-1] == 0xF3


# ---------------------------------------------------------------- Canon BJNP

class CanonPrinter:
    """The far end of BJNP, as cups-bjnp describes it."""
    ID = b"MFG:Canon;CMD:BJRaster3,NCCe,IVEC;MDL:MX920 series;CLS:PRINTER;DES:Canon MX920 series;"

    def __init__(self):
        self.port = 0
        while not self.port:                                 # Windows keeps some numbers for itself, not the same ones for both
            self.udp, self.tcp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket()
            self.udp.bind(("127.0.0.1", 0))
            try:
                self.tcp.bind(self.udp.getsockname())
                self.port = self.udp.getsockname()[1]
            except OSError:
                self.udp.close()
                self.tcp.close()
        self.tcp.listen(2)
        self.data, self.busy, self.closed, self.job, self.sizes, self.stop, self.short = b"", 0, 0, b"", [], False, 0
        for f in (self._udp, self._tcp):
            threading.Thread(target=f, daemon=True).start()

    def _udp(self):
        while not self.stop:
            try:
                raw, who = self.udp.recvfrom(65536)
            except OSError:
                return
            magic, kind, cmd, _, number, session, size = struct.unpack(">4sBBHHHI", raw[:16])
            assert magic == b"BJNP" and kind == 1 and size == len(raw) - 16
            body = b""
            if cmd == 0x01:
                body = bytes.fromhex("0001080006040085a1b2c3") + b"\x01" + bytes((127, 0, 0, 1))
            elif cmd == 0x10:
                self.job, session = raw[16:], 0x4D41
                body = b""
            elif cmd == 0x11:
                self.closed += 1
            elif cmd == 0x20:
                text = b"BST:00;SMD:0;BSM:0;DBS:NO;DWS:NO;DOC:NO;DSC:NO;DJS:NO;CTK:BK,000,/,C,000;CIR:BK=090,C=080;"
                body = struct.pack(">H", len(text) + 2) + text
            elif cmd == 0x30:
                body = struct.pack(">H", len(self.ID) + 2) + self.ID
            self.udp.sendto(struct.pack(">4sBBHHHI", b"BJNP", 0x81, cmd, 0, number, session, len(body)) + body, who)

    def _tcp(self):
        while not self.stop:
            try:
                s, _ = self.tcp.accept()
            except OSError:
                return
            with s, s.makefile("rb") as f:
                while True:
                    head = f.read(16)
                    if len(head) < 16:
                        break
                    _, _, cmd, _, number, session, size = struct.unpack(">4sBBHHHI", head)
                    part = f.read(size)
                    assert cmd == 0x21 and session == 0x4D41
                    take = size
                    if self.busy:                        # out of paper for a moment: it takes nothing
                        self.busy -= 1
                        take = 0
                    elif self.short and size > self.short:
                        take, self.short = self.short, 0
                    self.data += part[:take]
                    self.sizes.append(size)
                    s.sendall(struct.pack(">4sBBHHHI", b"BJNP", 0x81, cmd, 0, number, session, 4) + struct.pack(">I", take))

    def close(self):
        self.stop = True
        self.udp.close()
        self.tcp.close()


@pytest.fixture
def pixma():
    p = CanonPrinter()
    yield p
    p.close()


CANON_JOB = b"\x1b[K\x02\0\0\x1f" + os.urandom(9000) + b"\x1b[K\x02\0\0\x0f" + os.urandom(3000)


def test_bjnp(pixma, evidence):
    link = open_transport("bjnp://127.0.0.1:%d" % pixma.port)
    assert link.device_id()["MDL"] == "MX920 series"
    pixma.busy, pixma.short = 2, 1000
    ctx = Sending(job=JobOptions(title="Rechnung \u00e4", user="max"))
    link.send(iter([CANON_JOB[:5000], CANON_JOB[5000:]]), ctx)
    assert pixma.data == CANON_JOB and ctx.sent == len(CANON_JOB) and wait_for(lambda: pixma.closed == 1)
    assert "Rechnung \u00e4".encode("utf-16-be") in pixma.job and len(pixma.job) == 8 + 64 + 64 + 256
    with pytest.raises(Unreachable):
        canon.ask("127.0.0.1", canon.IDENTITY, free_port(socket.SOCK_DGRAM), tries=1, wait=0.2)
    evidence("connection:bjnp", "our stand-in for a Canon printer, which also takes a job from CUPS's own BJNP backend", "the job arrived unchanged", second_driver=True)


BACKEND = "/usr/lib/cups/backend/bjnp"


@pytest.mark.skipif(not os.access(BACKEND, os.X_OK), reason="cups-backend-bjnp is not installed")
def test_our_idea_of_a_canon_printer_suits_the_cups_backend(pixma, tmp_path):
    """The same stand-in takes a job from Ubuntu's own BJNP client, so it is not only our idea of the protocol."""
    f = tmp_path / "job"
    f.write_bytes(CANON_JOB)
    r = subprocess.run([BACKEND, "1", "max", "title", "1", "", str(f)], capture_output=True, timeout=90,
                       env={"DEVICE_URI": "bjnp://127.0.0.1:%d" % pixma.port, "PATH": "/usr/bin:/bin",
                            "PADDING": "x" * 3000})      # it reads some bytes past the end of the title
    assert r.returncode == 0, r.stderr[-500:]
    assert pixma.data == CANON_JOB and pixma.closed >= 1


# ---------------------------------------------------------------- uploads

@pytest.fixture
def ftp_server(tmp_path):
    pytest.importorskip("pyftpdlib")
    port = free_port()
    p = subprocess.Popen([sys.executable, "-m", "pyftpdlib", "-i", "127.0.0.1", "-p", str(port), "-w", "-d", str(tmp_path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0)
    yield port, tmp_path
    p.terminate()
    p.wait(10)


@pytest.mark.filterwarnings("ignore")
def test_ftp(ftp_server, evidence):
    port, folder = ftp_server
    (folder / "PORT1").mkdir()
    data = os.urandom(100_000)
    ctx = Sending(content_type="application/pdf")
    open_transport("ftp://127.0.0.1:%d/PORT1" % port).send(iter([data[:70000], data[70000:]]), ctx)
    f, = (folder / "PORT1").iterdir()
    assert f.suffix == ".pdf" and f.read_bytes() == data and ctx.sent == len(data)
    with pytest.raises(PrintglotError, match="login or folder"):
        open_transport("ftp://127.0.0.1:%d/nothere" % port).send(iter([b"x"]), Sending())
    with pytest.raises(Unreachable):
        open_transport("ftp://127.0.0.1:%d/" % free_port()).send(iter([b"x"]), Sending())
    with pytest.raises(PrintglotError):
        open_transport("ftp://127.0.0.1/../etc")
    evidence("connection:ftp", "pyftpdlib's FTP server", "the file arrived unchanged", True)


def mail_server(replies=None):
    """One SMTP conversation.  Returns (port, box) and fills box with what arrived."""
    s = socket.create_server(("127.0.0.1", 0))
    box = {"to": [], "data": b"", "said": []}
    answers = {"EHLO": b"250-box\r\n250 HELP\r\n", "MAIL": b"250 ok\r\n", "RCPT": b"250 ok\r\n", "DATA": b"354 go\r\n", "QUIT": b"221 bye\r\n"}
    answers.update(replies or {})

    def run():
        c, _ = s.accept()
        with c, c.makefile("rb") as f:
            c.sendall(b"220 box\r\n")
            for line in f:
                word = line[:4].decode().upper()
                box["said"].append(word)
                if word == "EHLO":
                    box["hello"] = line.split()[1].decode()
                if word == "RCPT":
                    box["to"].append(line.strip().decode())
                c.sendall(answers.get(word, b"250 ok\r\n"))
                if word == "DATA" and answers["DATA"].startswith(b"354"):
                    while True:
                        line = f.readline()
                        if line in (b".\r\n", b""):
                            break
                        box["data"] += line[1:] if line.startswith(b"..") else line
                    c.sendall(b"250 queued\r\n")
    threading.Thread(target=run, daemon=True).start()
    return s.getsockname()[1], box


def test_mail(tmp_path, monkeypatch, evidence):
    import email

    def slow(*name):
        raise AssertionError("asks a name server who this computer is")
    for name in ("getfqdn", "gethostbyname"):
        monkeypatch.setattr(socket, name, slow)
    port, box = mail_server()
    uri = "mail://abc123@print.example.com?server=127.0.0.1:%d&from=me@example.com"
    pdf = b"%PDF-1.4\n" + os.urandom(5000)
    open_transport(uri % port).send(iter([pdf]), Sending(job=JobOptions(title="Bill\r\nBcc: x@y.com 7.pdf"), content_type="application/pdf"))
    m = email.message_from_bytes(box["data"])
    part = [p for p in m.walk() if p.get_filename()][0]
    assert [x.lower() for x in box["to"]] == ["rcpt to:<abc123@print.example.com>"] and m["Bcc"] is None and m["From"] == "me@example.com"
    assert re.match(r"\[\d+(\.\d+){3}\]$", box["hello"])
    assert part.get_content_type() == "application/pdf" and part.get_payload(decode=True) == pdf and part.get_filename().endswith(".pdf")
    # a password never goes out in the clear
    secret = tmp_path / "auth"
    secret.write_text("username = me\npassword = hunter2\n")
    monkeypatch.setenv("PRINTGLOT_MAIL_AUTH_FILE", str(secret))
    port, box = mail_server()
    with pytest.raises(PrintglotError, match="no encryption"):
        open_transport(uri % port).send(iter([pdf]), Sending())
    assert "AUTH" not in box["said"] and not box["data"]
    for bad in ("mail://nobody", "mail://a@b.com?server=x", "mail://a@b.com?from=c@d.com", "mail://a@b.com?server=s&from=c d@e.com"):
        with pytest.raises(PrintglotError, match="looks like"):
            open_transport(bad)
    evidence("connection:mail", "a stand-in for a mail server", "the PDF arrived unchanged, and no password went out unencrypted", False)


@pytest.mark.skipif(not shutil.which("obexpushd"), reason="obexpushd is not installed")
def test_obex_push(tmp_path, evidence):
    """The receiver is obexpushd, a program that computers use to take pictures from phones."""
    listener = socket.create_server(("127.0.0.1", 0))

    def receive():
        s, _ = listener.accept()
        with s:
            subprocess.run(["obexpushd", "-S", "-n"], stdin=s.fileno(), stdout=s.fileno(), stderr=subprocess.DEVNULL, cwd=tmp_path, timeout=60)
    threading.Thread(target=receive, daemon=True).start()
    picture = b"\xff\xd8\xff" + os.urandom(60_000)
    ctx = Sending(content_type="image/jpeg")
    open_transport("obex://127.0.0.1:%d" % listener.getsockname()[1]).send(iter([picture[:100], picture[100:]]), ctx)
    assert wait_for(lambda: any(f.is_file() and f.read_bytes() == picture for f in tmp_path.iterdir())) and ctx.sent == len(picture)
    evidence("connection:obex", "obexpushd, without a radio", "the picture arrived unchanged", True)


# ---------------------------------------------------------------- the last moment

DOC = b"\xff\xd8\xff" + b"this must not get out " * 400


def taken_away(send):
    """After a crash, another process may already print the same job.  So every connection has to ask before its first byte."""
    def refuse():
        raise Canceled("Another process has this job.")
    with pytest.raises(Canceled, match="Another process"):
        send(iter([DOC[:500], DOC[500:]]), Sending(job=JobOptions(title="x"), content_type="image/jpeg", starting=refuse))


class Ledger:
    """Takes whatever comes, answers each piece the same way, and writes everything down."""

    def __init__(self, reply=b""):
        self.heard, self.gone, self.s = b"", threading.Event(), socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]

        def run():
            c, _ = self.s.accept()
            with c:
                try:
                    while True:
                        b = c.recv(65536)
                        if not b:
                            break
                        self.heard += b
                        c.sendall(reply)
                except OSError:
                    pass
            self.gone.set()
        threading.Thread(target=run, daemon=True).start()


@pytest.mark.parametrize("uri, reply", [("socket://127.0.0.1:%d", b""), ("lpd://127.0.0.1:%d/lp", b"\0"),
                                        ("obex://127.0.0.1:%d", b"\xa0\0\x07\x10\0\x20\0")])
def test_a_job_can_be_taken_away_at_the_last_moment(uri, reply):
    far = Ledger(reply)
    taken_away(open_transport(uri % far.port).send)
    assert far.gone.wait(10) and b"this must not" not in far.heard


def test_nothing_is_uploaded_when_a_job_is_taken_away(pixma, service, ftp_server, tmp_path):
    taken_away(open_transport("bjnp://127.0.0.1:%d" % pixma.port).send)
    port, box = mail_server()
    taken_away(open_transport("mail://a@example.com?server=127.0.0.1:%d&from=me@example.com" % port).send)
    ftp_port, uploads = ftp_server
    (uploads / "in").mkdir()
    taken_away(open_transport("ftp://127.0.0.1:%d/in" % ftp_port).send)
    out = tmp_path / "out"
    service.add_printer(id="files", name="Files", uri=out.as_uri() + "/", language="jpeg")
    taken_away(open_transport("ipp://127.0.0.1:%d/ipp/print/files" % service.port).send)
    taken_away(open_transport((tmp_path / "direct").as_uri() + "/").send)
    time.sleep(1)
    assert not pixma.data and "DATA" not in box["said"] and not any(f.stat().st_size for f in (uploads / "in").iterdir())
    assert not out.exists() or not os.listdir(out)
    assert os.listdir(tmp_path / "direct") == []


def test_nothing_goes_out_by_radio_or_through_another_program_when_a_job_is_taken_away(radio, tmp_path, monkeypatch):
    from printglot.transports import oldbus, system
    device = cat_device(Ear())
    radio.append(device)
    taken_away(open_transport("ble://gb03?pace=0").send)
    assert not device.pieces
    note = tmp_path / "note"
    keep = "import sys; open(sys.argv[-1], 'wb').write(sys.stdin.buffer.read())"
    taken_away(lambda chunks, ctx: oldbus._hand_over([sys.executable, "-c", keep, str(note)], chunks, ctx))
    assert not note.exists() or not note.read_bytes()
    if os.name == "nt":
        from printglot.transports import windows
        note.write_bytes(b"")
        taken_away(lambda chunks, ctx: windows.write_device(str(note), chunks, ctx))
        assert not note.read_bytes()
        return
    for program in ("lp", "smbclient"):
        (tmp_path / program).write_text("#!/bin/sh\ntouch %s.ran\ncat > %s.in\n" % (tmp_path / program, tmp_path / program))
        (tmp_path / program).chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (tmp_path, os.environ["PATH"]))
    monkeypatch.setitem(system._ENV, "PATH", os.environ["PATH"])
    taken_away(open_transport("queue://Office").send)
    assert not (tmp_path / "lp.ran").exists()
    taken_away(open_transport("smb://server/printer").send)
    assert not (tmp_path / "smbclient.in").exists() or not (tmp_path / "smbclient.in").read_bytes()


# ---------------------------------------------------------------- printers that fetch their jobs

@pytest.fixture
def service(tmp_path):
    from printglot.app import App
    from printglot.config import Printer
    a = App(str(tmp_path / "home"), port=0, bind="127.0.0.1", announce=False)
    a.start()
    a.add_printer = lambda **kw: a.store.put(Printer(**kw))
    yield a
    a.stop()


def http(app, method, path, body=None, kind=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (app.port, path), data=body, method=method, headers={"Content-Type": kind} if kind else {})
    try:
        with urllib.request.urlopen(r, timeout=10) as f:
            return f.status, f.read(), f.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), ""


def send_later(uri, chunks, ctx=None):
    result = {}

    def run():
        try:
            open_transport(uri).send(iter(chunks), ctx or Sending())
            result["ok"] = True
        except PrintglotError as e:
            result["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, result


def star_asks(app, name):
    return json.loads(http(app, "POST", "/pickup/" + name, b'{"status":"23 6 0 0 0 0 0 0 0","printerMAC":"00:11:62:00:00:01","statusCode":"200%20OK"}',
                           "application/json")[1])


def test_star_cloudprnt(service, sample, evidence):
    pages, job = steps(sample, make("png"))
    assert star_asks(service, "kitchen-7f3a") == {"jobReady": False}
    t, result = send_later("pickup://kitchen-7f3a", job)
    assert wait_for(lambda: star_asks(service, "kitchen-7f3a")["jobReady"])
    ready = star_asks(service, "kitchen-7f3a")
    assert ready["mediaTypes"] == ["image/png"]
    q = "?mac=00%3A11%3A62%3A00%3A00%3A01&type=image%2Fpng&token=" + ready["jobToken"]
    assert http(service, "GET", "/pickup/kitchen-7f3a?type=text%2Fplain")[0] == 415
    assert http(service, "GET", "/pickup/kitchen-7f3a?token=wrong")[0] == 404
    assert http(service, "GET", "/pickup/kitchen")[0] == 404
    status, data, kind = http(service, "GET", "/pickup/kitchen-7f3a" + q)
    assert status == 200 and kind == "image/png" and data == b"".join(job)
    assert star_asks(service, "kitchen-7f3a") == {"jobReady": False} and t.is_alive()        # not offered twice
    assert http(service, "DELETE", "/pickup/kitchen-7f3a?code=200%20OK&token=" + ready["jobToken"])[0] == 200
    t.join(5)
    assert result == {"ok": True}
    t, result = send_later("pickup://kitchen-7f3a", job)
    assert wait_for(lambda: star_asks(service, "kitchen-7f3a")["jobReady"])
    http(service, "GET", "/pickup/kitchen-7f3a")
    http(service, "DELETE", "/pickup/kitchen-7f3a?code=410%20Paper%20Out")
    t.join(5)
    assert isinstance(result["error"], SendFailed) and "410 Paper Out" in str(result["error"])
    evidence("connection:pickup", "a stand-in for a Star printer with CloudPRNT", "it asked, fetched the page and reported the end", False)


def epson_asks(app, name, **form):
    return http(app, "POST", "/pickup/" + name, urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded")[1]


def test_epson_server_direct_print(service, sample, evidence):
    pages, job = steps(sample, make("epos"))
    ask = dict(ConnectionType="GetRequest", ID="bar", Name="TM-m30")
    assert epson_asks(service, "bar-x", **ask) == b""
    t, result = send_later("pickup://bar-x", job)
    got = []
    assert wait_for(lambda: got.append(epson_asks(service, "bar-x", **ask)) or got[-1])
    root = ET.fromstring(got[-1])
    assert root.tag == "PrintRequestInfo" and root.find("ePOSPrint/Parameter/devid").text == "local_printer"
    token = root.find("ePOSPrint/Parameter/printjobid").text
    page = M.epos(ET.tostring(root.find("ePOSPrint/PrintData")[0]))[0]
    same(page, pages[0])
    assert epson_asks(service, "bar-x", **ask) == b"" and t.is_alive()
    said = '<PrintResponseInfo><ePOSPrint><Parameter><printjobid>%s</printjobid></Parameter><PrintResponse><response success="%s" code="%s"/>' \
           "</PrintResponse></ePOSPrint></PrintResponseInfo>"
    epson_asks(service, "bar-x", ConnectionType="SetResponse", ID="bar", ResponseFile=said % (token, "false", "EPTR_COVER_OPEN"))
    t.join(5)
    assert "EPTR_COVER_OPEN" in str(result["error"])
    evidence("connection:pickup", "a stand-in for an Epson printer with Server Direct Print", "it asked, fetched the page and reported the end", False)


def test_pickup_waits_and_gives_up(service):
    ctx = Sending()
    t, result = send_later("pickup://slow", [b"\x1b@job"], ctx)
    assert wait_for(lambda: star_asks(service, "slow").get("mediaTypes") == ["application/vnd.star.starprnt"])
    with pytest.raises(Unreachable, match="Another job"):
        open_transport("pickup://slow").send(iter([b"x"]), Sending())
    ctx.cancel.set()
    t.join(5)
    assert isinstance(result["error"], Canceled) and star_asks(service, "slow") == {"jobReady": False}
    with pytest.raises(Unreachable, match="has not asked"):
        open_transport("pickup://slow?wait=0.5").send(iter([b"x"]), Sending())
    assert http(service, "POST", "/pickup/slow", b"[1]", "application/json")[0] == 400
    for bad in ("pickup://", "pickup://a/b", "pickup://a b"):
        with pytest.raises(PrintglotError):
            open_transport(bad)


def test_a_printer_that_comes_too_late_gets_nothing():
    """The job goes back to the queue at the very moment at which the printer asks for it.  One of the two must win."""
    left = []
    job = pickup.Waiting(b"\x89PNG\r\n\x1a\n", "image/png", lambda: left.append(1))
    assert job.withdraw() and job.fetch() == b"" and not left
    job = pickup.Waiting(b"\x89PNG\r\n\x1a\n", "image/png", lambda: left.append(1))
    assert job.fetch() == job.data and not job.withdraw() and left == [1]


def test_pickup_needs_the_service(monkeypatch):
    monkeypatch.setattr(pickup, "serving", False)
    with pytest.raises(PrintglotError, match="printglot serve"):
        open_transport("pickup://x").send(iter([b"x"]), Sending())


def test_a_step_is_just_bytes_elsewhere(tmp_path):
    job = [Step(b"ask", wait=lambda said: False, timeout=99, need=True), b"more"]
    open_transport("file://%s/x.bin" % tmp_path).send(iter(job), Sending())
    assert (tmp_path / "x.bin").read_bytes() == b"askmore"
    assert np.frombuffer(job[0], np.uint8).size == 3 and re.match(b"ask", job[0]) and langs.get("cat").title and ink


# ---------------------------------------------------------------- old buses, through other programs

STAND_IN = r"""
import json, os, sys
log, keeps, refuses, says = json.loads(%r)
with open(log, "a", newline="\n", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if refuses in sys.argv[1:2]:
    os._exit(1)
if says:                                                 # it gives up at once, and does not care what else is sent
    os.write(2, says.encode())
    os._exit(2)
if keeps is None or keeps in sys.argv[1:2]:
    with open(log + ".data", "ab") as f:
        f.write(sys.stdin.buffer.read())
"""


@pytest.fixture
def program(tmp_path, monkeypatch):
    """A stand-in for a program that this computer does not have.  It writes down how it was called and what it was given."""
    log, folder = tmp_path / "calls", tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder) + os.pathsep + os.environ["PATH"])

    def make(name, keeps=None, refuses=None, says=None):
        (folder / (name + ".py")).write_text(STAND_IN % json.dumps([str(log), keeps, refuses, says]), encoding="utf-8")
        start = '"%s" "%s"' % (sys.executable, folder / (name + ".py"))
        if os.name == "nt":
            (folder / (name + ".cmd")).write_text("@%s %%*\n@exit /b %%errorlevel%%\n" % start, encoding="utf-8")
        else:
            (folder / name).write_text("#!/bin/sh\nexec %s \"$@\"\n" % start, encoding="utf-8")
            (folder / name).chmod(0o755)
        return log
    return make


def test_appletalk(sample, program, evidence):
    with pytest.raises(Unreachable, match="Netatalk"):
        open_transport("appletalk://Office").send(iter([b"x"]), Sending())
    log = program("pap")
    _, job = steps(sample, make("postscript"))
    ctx = Sending()
    open_transport("appletalk://LaserWriter II NTX:LaserWriter@Second Floor").send(iter(job), ctx)
    assert log.read_text() == "-p LaserWriter II NTX:LaserWriter@Second Floor\n"
    assert (log.parent / "calls.data").read_bytes() == b"".join(bytes(x) for x in job) and ctx.sent > 1000
    open_transport("pap://Office?eof=no").send(iter([b"y"]), Sending())
    assert log.read_text().splitlines()[1] == "-E -p Office"
    program("pap", says="Office:LaserWriter@*: No such printer")
    for job in ([b"x"], [b"x" * 1024] * 400):            # the long one meets a closed pipe
        with pytest.raises((Unreachable, SendFailed), match="No such printer"):
            open_transport("appletalk://Office").send(iter(job), Sending())
    for bad in ("appletalk://", "appletalk://-E", "appletalk://a@b@c", "appletalk://" + "x" * 33):
        with pytest.raises(PrintglotError):
            open_transport(bad)
    evidence("connection:appletalk", "a stand-in for Netatalk's pap", "the job arrived unchanged, under the right name", False)


def test_a_helper_that_gives_up_leaves_nothing_behind(monkeypatch):
    """What it no longer read stayed in the pipe, and Python complained about that some time later."""
    late = []
    monkeypatch.setattr(sys, "unraisablehook", lambda problem: late.append(problem.exc_value))

    def job():
        yield b"x" * 1024
        time.sleep(2)                                        # by then the program has ended
        yield b"x" * 1024
    with pytest.raises(PrintglotError):
        oldbus._hand_over([sys.executable, "-c", "raise SystemExit(1)"], job(), Sending())
    gc.collect()
    assert not late


def test_commodore_bus(sample, program, evidence):
    with pytest.raises(Unreachable, match="OpenCBM"):
        open_transport("cbm://4").send(iter([b"x"]), Sending())
    log = program("cbmctrl", keeps="write")
    _, job = steps(sample, make("commodore"))
    open_transport("cbm://4").send(iter(job), Sending())
    # the same five commands that OpenCBM's own manual gives for sending a file to a printer
    assert log.read_text().splitlines() == ["lock", "listen 4 0", "write", "unlisten", "unlock"]
    assert (log.parent / "calls.data").read_bytes() == b"".join(bytes(x) for x in job)
    log.unlink()
    program("cbmctrl", keeps="write", refuses="listen")
    with pytest.raises(Unreachable, match="number 5"):
        open_transport("cbm://5/7").send(iter([b"x"]), Sending())
    assert log.read_text().splitlines() == ["lock", "listen 5 7", "unlock"]
    for bad in ("cbm://8", "cbm://4/16", "cbm://printer"):
        with pytest.raises(PrintglotError):
            open_transport(bad)
    evidence("connection:cbm", "a stand-in for OpenCBM's cbmctrl", "the job arrived unchanged, between the commands its manual gives", False)
