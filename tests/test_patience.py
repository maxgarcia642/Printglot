"""Printers that stop in the middle of a job, say no before they have all of it, or take their time to answer.

Nobody stands beside a network printer.  So on every connection the job has to say that the printer has stopped, take
that back when it goes on, lose nothing meanwhile, and end soon after it has been canceled.
"""
import http.client
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import types

import pytest

from printglot import worker
from printglot.app import App
from printglot.config import Printer
from printglot.discovery import identify
from printglot.errors import Canceled, PrintglotError, SendFailed, Unreachable
from printglot.httpd import _Body
from printglot.ipp import codec as c
from printglot.ipp.client import IppClient
from printglot.page import JobOptions
from printglot.transports import Sending, base, open_transport, ports
from printglot.transports.base import STOPPED
from test_service import catch

PRINT_JOB, CANCEL_JOB, GET_PRINTER, BUSY = 0x02, 0x08, 0x0B, 0x0507
NO_PAPER, DOOR = "The printer is out of paper.", "A door on the printer is open."
JOB = [i.to_bytes(4, "big") * 16384 for i in range(400)]          # more than two computers put aside for one connection
WHOLE = b"".join(JOB)
SMALL = WHOLE[:200_000]


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    monkeypatch.setattr(base, "PATIENCE", 0.5)


class User:
    """Reads what the program says about a job.  The kind that gives up cancels it as soon as there is trouble."""

    def __init__(self, gives_up=False):
        self.said, self.gives_up = [], gives_up
        self.ctx = Sending(report=self.read)

    def read(self, message):
        self.said.append(message)
        if message and self.gives_up:
            self.ctx.cancel.set()

    def has_read(self, message, seconds=30):
        """For the printer, which goes on when someone has come to help."""
        end = time.monotonic() + seconds
        while message not in self.said and time.monotonic() < end:
            time.sleep(0.01)
        return message in self.said

    def saw(self, *messages):
        """These came first.  A slow computer may have made the printer look stuck once more after that."""
        assert self.said[:len(messages)] == list(messages) and set(self.said) == set(messages) and not self.said[-1], self.said


# ---------------------------------------------------------------- IPP

class IppPrinter:
    """An IPP printer on a bare socket, so that it can answer too early, late, or in the way of twenty years ago.

    `act` prints.  It gets this printer, the connection, and the header and the body of the request.
    """

    def __init__(self, act, reasons=("media-empty-error",), version="1.1", tls=None, alone=False):
        self.act, self.reasons, self.version, self.tls, self.alone = act, list(reasons), version, tls, alone
        self.asked, self.jobs, self.working, self.over = [], [], False, threading.Event()
        self.s = socket.create_server(("127.0.0.1", 0))
        self.uri = "%s://127.0.0.1:%d/ipp/print" % ("ipps" if tls else "ipp", self.s.getsockname()[1])
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                k, _ = self.s.accept()
            except OSError:
                return
            threading.Thread(target=self._meet, args=(k,), daemon=True).start()

    def _meet(self, k):
        try:
            k.settimeout(60)
            if self.tls:
                k = self.tls.wrap_socket(k, server_side=True)
            with k, k.makefile("rb") as f:
                if self.alone and self.working or not f.readline():
                    return
                headers = http.client.parse_headers(f)
                body = _Body(types.SimpleNamespace(rfile=f, headers=headers))
                if not body.chunked and body.left < 5000:
                    return self._reply(k, c.read(body).code)
                self.working = True
                self.act(self, k, headers, body)
                self.working = False
        except OSError:
            pass                                             # the other side has hung up

    def _reply(self, k, op):
        self.asked.append(op)
        if op != GET_PRINTER:
            return self.answer(k, 0, state=9)
        reason = self.reasons.pop(0) if len(self.reasons) > 1 else self.reasons[0]
        self.say(k, 0, c.Group(c.PRINTER, [
            c.keyword("printer-state-reasons", reason), c.keyword("ipp-versions-supported", "1.1", "2.0"), c.rng("copies-supported", (1, 99)),
            c.mime("document-format-supported", "application/pdf"), c.text("printer-make-and-model", "Slow Laser 4")]))

    def answer(self, k, code=0, state=5):
        self.say(k, code, c.Group(c.JOB, [c.integer("job-id", 7), c.enum("job-state", state)]))

    def say(self, k, code, *groups):
        m = c.Message(code, 1, (2, 0))
        m.groups += [c.Group(c.OPERATION, [c.charset("attributes-charset", "utf-8"), c.language("attributes-natural-language", "en")]), *groups]
        data = m.encode()
        k.sendall(b"HTTP/%b 200 OK\r\nContent-Type: application/ipp\r\nContent-Length: %d\r\n\r\n" % (self.version.encode(), len(data)) + data)

    def close(self):
        self.over.set()
        self.s.close()


@pytest.fixture
def ipp_printer():
    made = []

    def make(*a, kind=IppPrinter, **kw):
        made.append(kind(*a, **kw))
        return made[-1]
    yield make
    for p in made:
        p.close()


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    key, cert = str(d / "key.pem"), str(d / "cert.pem")
    exe = shutil.which("openssl")
    if not exe or subprocess.run([exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2",
                                  "-subj", "/CN=localhost"], capture_output=True).returncode:
        pytest.skip("needs openssl, to make a certificate")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


def takes(p, k, headers, body, stop=lambda: None, last_stop=lambda: None):
    """A good printer: it says "go on", and reads everything, unless it has to stop."""
    if headers.get("Expect"):
        k.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
    assert c.read(body).code == PRINT_JOB
    doc = bytearray()
    while not body.done:
        doc += body.read(65536)
        if len(doc) >= 100_000 and stop:
            stop()
            stop = None
    last_stop()
    p.jobs.append((bytes(doc), headers))
    p.answer(k)


def rest(body):
    doc = bytearray()
    while not body.done:
        doc += body.read(65536)
    return bytes(doc)


def busy(p, k, headers, body):
    """It says so as soon as it knows what is wanted, and reads no further."""
    k.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
    c.read(body)
    p.answer(k, BUSY)
    p.over.wait(30)


def send(printer, user, caps={}):
    open_transport(printer.uri).print_again(lambda: iter(JOB), user.ctx, caps)


@pytest.mark.parametrize("secure", [False, True])
def test_an_ipp_printer_out_of_paper(ipp_printer, request, evidence, secure):
    """It is asked what keeps it, on a second connection.  After ten minutes the job used to be given up."""
    user = User()
    p = ipp_printer(lambda *a: takes(*a, stop=lambda: user.has_read(DOOR)), ["none", "media-empty-error", "door-open-report"],
                    tls=request.getfixturevalue("tls") if secure else None)
    send(p, user)
    user.saw(NO_PAPER, DOOR, "")                             # first it was only slow, and that is nobody's business
    assert p.jobs[0][0] == WHOLE and user.ctx.sent == len(WHOLE) and p.asked.count(GET_PRINTER) >= 3
    evidence("connection:ipps" if secure else "connection:ipp", "a stand-in for a printer that runs out of paper in the middle of a job",
             "the user was told why, and the job arrived whole", False)


def test_an_ipp_printer_that_talks_to_one_computer_at_a_time(ipp_printer):
    user = User()
    p = ipp_printer(lambda *a: takes(*a, stop=lambda: user.has_read(STOPPED)), alone=True)
    send(p, user)
    user.saw(STOPPED, "")
    assert p.jobs[0][0] == WHOLE


def test_an_ipp_printer_that_answers_after_the_last_page(ipp_printer):
    """The rest of a job lies in its memory when the paper runs out.  Two minutes later that used to be a broken connection."""
    user = User()
    p = ipp_printer(lambda *a: takes(*a, last_stop=lambda: user.has_read(NO_PAPER)))
    send(p, user)
    user.saw(NO_PAPER, "")
    assert p.jobs[0][0] == WHOLE


def test_a_job_on_a_stopped_ipp_printer_can_be_canceled(ipp_printer):
    user = User(gives_up=True)
    p = ipp_printer(lambda *a: takes(*a, stop=lambda: p.over.wait(30)))
    start = time.monotonic()
    with pytest.raises(Canceled):
        send(p, user)
    assert time.monotonic() - start < 10 and not p.jobs and CANCEL_JOB not in p.asked
    # When the printer has everything, only the number in its answer can still stop it.
    user = User(gives_up=True)
    q = ipp_printer(lambda *a: takes(*a, last_stop=lambda: user.has_read(NO_PAPER) and time.sleep(1)))
    with pytest.raises(Canceled):
        send(q, user)
    assert len(q.jobs) == 1 and CANCEL_JOB in q.asked


@pytest.mark.parametrize("secure", [False, True])
@pytest.mark.parametrize("status", ["411 Length Required", "417 Expectation Failed", "501 Not Implemented"])
def test_an_ipp_printer_that_cannot_take_a_job_of_unknown_length(ipp_printer, request, status, secure):
    """It says so before it has any of the job.  That answer used to be lost, and the job with it."""
    def old(p, k, headers, body):
        if not body.chunked:
            return takes(p, k, headers, body)
        p.asked.append(status)
        k.sendall(b"HTTP/1.1 %b\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % status.encode())
    p, user = ipp_printer(old, tls=request.getfixturevalue("tls") if secure else None), User()
    send(p, user)
    doc, headers = p.jobs[0]
    assert doc == WHOLE and int(headers["Content-Length"]) > len(doc) and not headers.get("Expect") and p.asked[0] == status
    assert user.ctx.sent == len(WHOLE) and not user.said


def test_an_old_ipp_printer_is_asked_only_once_for_several_copies(ipp_printer):
    """It turns down a job of unknown length, and then IPP 2.0.  What it cannot do is remembered until the last copy is out."""
    versions = []

    def old(p, k, headers, body):
        if body.chunked:
            p.asked.append("411")
            return k.sendall(b"HTTP/1.1 411 Length Required\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        versions.append(c.read(body).version)
        doc = rest(body)
        if versions[-1] == (2, 0):
            return p.answer(k, 0x0503)
        p.jobs.append(doc)
        p.answer(k)
    p, user = ipp_printer(old), User()
    user.ctx.job.copies = 3
    send(p, user)
    assert p.asked.count("411") == 1 and versions == [(2, 0), (1, 1), (1, 1), (1, 1)]
    assert p.jobs == [WHOLE] * 3 and user.ctx.sent == 3 * len(WHOLE)


def test_a_printer_with_an_old_http_gets_no_job_of_unknown_length(ipp_printer):
    """There is no "chunked" in HTTP/1.0.  CUPS sends such a printer a length too."""
    p = ipp_printer(takes, version="1.0")
    caps = identify(p.uri)["caps"]
    assert caps["http"] == "1.0"
    send(p, User(), caps)
    doc, headers = p.jobs[0]
    assert doc == WHOLE and headers["Content-Length"] and not headers.get("Transfer-Encoding") and len(p.jobs) == 1
    assert "http" not in identify(ipp_printer(takes).uri)["caps"]


def test_a_busy_ipp_printer(ipp_printer):
    """The job may wait and try again only when the printer has said that it is busy, so that must not get lost."""
    def later(p, k, headers, body):                          # something came between in the middle of the job
        c.read(body)
        body.read(50_000)
        p.answer(k, BUSY)
        p.over.wait(30)

    def curt(p, k, headers, body):                           # and it hangs up at once
        c.read(body)
        p.answer(k, BUSY)

    def in_http(p, k, headers, body):
        k.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    for act in (busy, later, curt, in_http):
        user = User()
        with pytest.raises(Unreachable, match="busy"):
            send(ipp_printer(act), user)
        assert user.ctx.sent < len(WHOLE)


def test_an_ipp_printer_that_says_yes_first_and_reads_later(ipp_printer):
    def eager(p, k, headers, body):
        c.read(body)
        p.answer(k)
        time.sleep(1)
        p.jobs.append(rest(body))
    p = ipp_printer(eager)
    send(p, User())
    end = time.monotonic() + 10
    while not p.jobs and time.monotonic() < end:
        time.sleep(0.02)
    assert p.jobs == [WHOLE]


def test_an_ipp_printer_that_hangs_up(ipp_printer):
    def rude(p, k, headers, body):
        c.read(body)
        body.read(100_000)
    with pytest.raises(SendFailed, match="lost in the middle"):
        send(ipp_printer(rude), User())


def test_an_ipp_printer_that_never_stops_talking(ipp_printer):
    """The job goes out all the same, and no more than a few megabytes of what it says are kept."""
    def chatty(p, k, headers, body):
        def talk():
            try:
                k.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                while not p.over.is_set():
                    k.sendall(bytes(65536))
            except OSError:
                pass
        threading.Thread(target=talk, daemon=True).start()
        c.read(body)
        rest(body)
    user, start = User(), time.monotonic()
    with pytest.raises(PrintglotError, match="not like a printer"):
        send(ipp_printer(chatty), user)
    assert time.monotonic() - start < 30 and user.ctx.sent == len(WHOLE)


def test_an_ipp_printer_that_will_not_say_what_is_wrong(ipp_printer):
    """An answer without a reason is not the same as "nothing is wrong"."""
    user = User()

    class Secretive(IppPrinter):
        def _reply(self, k, op):
            self.asked.append(op)
            self.say(k, BUSY if op == GET_PRINTER else 0, c.Group(c.JOB, [c.enum("job-state", 9)]))
    p = ipp_printer(lambda *a: takes(*a, stop=lambda: user.has_read(STOPPED)), kind=Secretive)
    send(p, user)
    user.saw(STOPPED, "")
    assert p.jobs[0][0] == WHOLE


def test_a_job_waits_for_a_busy_ipp_printer(ipp_printer, tmp_path, sample, monkeypatch):
    """The same with the whole program: the job used to be reported as broken off, and was never printed."""
    monkeypatch.setattr("printglot.spool.Spooler.WAITS", (0.2,))
    turns = iter([busy, busy, takes])
    p = ipp_printer(lambda *a: next(turns)(*a))
    app = App(str(tmp_path / "home"), 0, announce=False).start()
    try:
        j = app.spooler.wait(app.spooler.submit_file(app.add(p.uri, "Busy"), sample, JobOptions()), 60)
        with open(sample, "rb") as f:
            assert j.state == 9 and [doc for doc, _ in p.jobs] == [f.read()], j.message
    finally:
        app.stop()


QUICK = """
from printglot import worker
from printglot.transports import base
base.PATIENCE = 0.5
worker.main()
"""


def test_a_phone_is_told_what_is_wrong_with_the_printer(ipp_printer, tmp_path, sample, monkeypatch):
    """A phone sees Printglot, and not the printer behind it.  So Printglot has to say why nothing comes out, in the words of IPP."""
    paper, real = threading.Event(), subprocess.Popen
    monkeypatch.setattr(worker.subprocess, "Popen", lambda cmd, *a, **kw: real([cmd[0], "-c", QUICK], *a, **kw))
    p = ipp_printer(lambda *a: takes(*a, last_stop=lambda: paper.wait(60)))
    app = App(str(tmp_path / "home"), 0, announce=False).start()
    try:
        behind = app.add(p.uri, "Slow")
        phone = IppClient("ipp://127.0.0.1:%d/ipp/print/%s" % (app.port, behind.id))

        def state():
            g = phone.attributes()
            return g.get("printer-state"), g.get("printer-state-reasons"), g.get("printer-state-message")
        assert state() == (3, "none", "Ready.")
        job = app.spooler.submit_file(behind, sample, JobOptions())
        end = time.monotonic() + 30
        while phone.trouble() != NO_PAPER and time.monotonic() < end:
            time.sleep(0.1)
        assert state() == (5, "media-empty-error", NO_PAPER)
        p.reasons = ["none"]
        paper.set()
        assert app.spooler.wait(job, 30).state == 9 and state() == (3, "none", "Ready.")
        # and when the printer cannot be asked
        monkeypatch.setattr(app.spooler, "busy", lambda printer_id: types.SimpleNamespace(state=5, message=STOPPED))
        assert state() == (5, "other-error", STOPPED)
    finally:
        paper.set()
        app.stop()


# ---------------------------------------------------------------- every other connection

def read_on(k, box):
    while True:
        b = k.recv(65536)
        if not b:
            return bytes(box)
        box += b


@pytest.mark.parametrize("scheme", ["socket", "lpd"])
def test_a_network_printer_that_stops_and_goes_on(scheme):
    user = User()

    def printer(k):
        box = bytearray()
        for _ in range(4 if scheme == "lpd" else 0):         # the queue, a file, that file, and another one
            box = bytearray(k.recv(1000))
            k.sendall(b"\0")
        box = bytearray(k.recv(1000))
        assert user.has_read(STOPPED)
        if scheme == "socket":
            return read_on(k, box)
        while len(box) < len(WHOLE) + 1:
            box += k.recv(65536)
        k.sendall(b"\0")
        return bytes(box[:-1])
    port, box = catch(printer)
    open_transport("%s://127.0.0.1:%d" % (scheme, port)).send(iter(JOB), user.ctx)
    box["thread"].join(20)
    assert box["data"] == WHOLE and user.ctx.sent == len(WHOLE)
    user.saw(STOPPED, "")


def test_a_job_on_a_stopped_network_printer_can_be_canceled():
    user, over = User(gives_up=True), threading.Event()
    port, _ = catch(lambda k: over.wait(30))
    start = time.monotonic()
    with pytest.raises(Canceled):
        open_transport("socket://127.0.0.1:%d" % port).send(iter(JOB), user.ctx)
    over.set()
    assert time.monotonic() - start < 10 and user.said == [STOPPED]


@pytest.fixture
def wire(monkeypatch):
    """A serial line, and what has come out of it at the far end, where a printer reads."""
    if not hasattr(os, "openpty"):
        pytest.skip("needs a pseudo terminal")
    import fcntl
    import termios
    master, slave = os.openpty()
    line = types.SimpleNamespace(box=bytearray(), user=None, uri="serial://%s?baud=115200&flow=none" % os.ttyname(slave))
    real = fcntl.ioctl

    def ioctl(fd, request, *a):
        """How many bytes still wait in the line.  A Mac counts them; Linux says 0 for a line that is only pretended."""
        if request == termios.TIOCOUTQ and sys.platform.startswith("linux"):
            return (line.user.ctx.sent - len(line.box)).to_bytes(4, sys.byteorder)
        return real(fd, request, *a)
    monkeypatch.setattr(fcntl, "ioctl", ioctl)

    def printer(size, stop_at, message):
        while len(line.box) < size:
            if len(line.box) >= stop_at:
                stop_at = size
                line.user.has_read(message)
                if line.user.gives_up:
                    return
            try:
                line.box += os.read(master, min(1000, max(1, stop_at - len(line.box))))
            except OSError:
                return

    def begin(user, size, stop_at, message=STOPPED):
        line.user = user
        line.thread = threading.Thread(target=printer, args=(size, stop_at, message), daemon=True)
        line.thread.start()
    line.begin = begin
    yield line
    os.close(slave)
    os.close(master)


@pytest.mark.parametrize("stop_at", [1000, len(SMALL) - 300])
def test_a_serial_printer_that_stops_and_goes_on(wire, stop_at):
    """In the middle, or with the last bytes still on their way, which only the port itself knows about."""
    user = User()
    wire.begin(user, len(SMALL), stop_at)
    open_transport(wire.uri).send(iter([SMALL]), user.ctx)
    wire.thread.join(20)
    assert bytes(wire.box) == SMALL
    user.saw(STOPPED, "")


@pytest.mark.parametrize("stop_at", [1000, len(SMALL) - 300])
def test_a_job_on_a_stopped_serial_printer_can_be_canceled(wire, stop_at):
    user = User(gives_up=True)
    wire.begin(user, len(SMALL), stop_at)
    start = time.monotonic()
    with pytest.raises(Canceled):
        open_transport(wire.uri).send(iter([SMALL]), user.ctx)
    assert time.monotonic() - start < 15 and user.said == [STOPPED]


def test_a_usb_printer_that_stops_and_goes_on(monkeypatch):
    """Where the system has no printer port for USB, pyusb writes, and says after some seconds that nothing was taken."""
    user, box = User(), bytearray()
    usb, core, util = (types.ModuleType(n) for n in ("usb", "usb.core", "usb.util"))
    core.USBError = type("USBError", (OSError,), {})
    core.USBTimeoutError = type("USBTimeoutError", (core.USBError,), {})

    class Out:
        bEndpointAddress = 0x01

        def write(self, data, timeout):
            if len(box) > 20_000 and STOPPED not in user.said:
                time.sleep(0.05)
                raise core.USBTimeoutError("nothing was taken")
            box.extend(data[:5000])
            return min(5000, len(data))
    util.endpoint_direction, util.ENDPOINT_OUT = lambda a: a & 0x80, 0
    util.claim_interface = util.release_interface = lambda dev, n: None
    util.find_descriptor = lambda intf, custom_match: next(e for e in intf.ends if custom_match(e))
    usb.core, usb.util = core, util
    for m in (usb, core, util):
        monkeypatch.setitem(sys.modules, m.__name__, m)
    dev = types.SimpleNamespace(is_kernel_driver_active=lambda n: False)
    ports.USB._send_pyusb((dev, None, types.SimpleNamespace(bInterfaceNumber=0, ends=[Out()])), iter([SMALL]), user.ctx)
    assert bytes(box) == SMALL
    user.saw(STOPPED, "")


# ---------------------------------------------------------------- the ports of Windows

PLAY = """
from printglot import worker
from printglot.transports import base, ports, windows
base.PATIENCE = 0.5
ports.Parallel.send = lambda self, chunks, ctx: windows.write_device(r"%s", chunks, ctx)
worker.main()
"""


@pytest.mark.skipif(os.name != "nt", reason="is about the ports of Windows")
@pytest.mark.parametrize("gives_up", [False, True])
def test_a_printer_on_a_windows_port_that_stops(tmp_path, monkeypatch, gives_up):
    """USB, LPT and COM.  Windows comes back from a write when the printer has taken it, so another thread has to speak up.

    A named pipe plays the port.  All of it runs in a process of its own, as every job does.
    """
    import _winapi
    name = r"\\.\pipe\printglot-%d-%d" % (os.getpid(), gives_up)
    pipe = _winapi.CreateNamedPipe(name, _winapi.PIPE_ACCESS_DUPLEX, _winapi.PIPE_WAIT, 1, 4096, 4096, 0, _winapi.NULL)
    real, user, box, over = subprocess.Popen, User(gives_up), bytearray(), threading.Event()

    def printer():
        _winapi.ConnectNamedPipe(pipe, False)
        box.extend(_winapi.ReadFile(pipe, 1000)[0])
        user.has_read(STOPPED)
        if gives_up:
            over.wait(30)
        try:
            while True:
                box.extend(_winapi.ReadFile(pipe, 4096)[0])
        except OSError:
            pass
    thread = threading.Thread(target=printer, daemon=True)
    thread.start()
    monkeypatch.setattr(worker, "GRACE", 1.0)
    monkeypatch.setattr(worker.subprocess, "Popen", lambda cmd, *a, **kw: real([cmd[0], "-c", PLAY % name], *a, **kw))
    job = tmp_path / "job.pcl"
    job.write_bytes(SMALL)

    def run():
        worker.run_job(Printer("p", "P", "parallel://LPT1", "pcl5").check(), str(job), JobOptions(), "application/vnd.hp-PCL", user.ctx,
                       lambda n, total: None)
    try:
        if gives_up:
            with pytest.raises(Canceled):
                run()
            assert user.said == [STOPPED]
        else:
            run()
            thread.join(20)
            assert bytes(box) == SMALL
            user.saw(STOPPED, "")
    finally:
        over.set()
        thread.join(20)
        _winapi.CloseHandle(pipe)
