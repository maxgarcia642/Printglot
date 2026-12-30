"""What the review of version 0.3.0 found.  Each test here fails on that version.

The service sits on a network with other people's devices, runs for weeks, and shares one
settings file with the command line.  These tests are about what goes wrong then: two
requests at once, senders that are careless or hostile, printers that answer nonsense,
disks that fill up, and files that other programs hold on to.
"""
import http.client
import io
import json
import os
import socket
import struct
import threading
import time
import zipfile

import pytest

from printglot import intake
from printglot.app import App
from printglot.config import Printer, Store
from printglot.errors import DocumentError, LanguageError, PrintglotError
from printglot.httpd import Server
from printglot.ipp import codec as c
from printglot.ipp.client import capabilities, choose_language
from printglot.media import lookup
from printglot.page import JobOptions
from printglot.pipeline import print_file
from printglot.render import OCTET, sniff
from printglot.transports import open_transport, pickup

OURS = {"X-Printglot": "1"}
OK, BAD_REQUEST, NOT_FOUND, BAD_FORMAT, INTERNAL, TEMPORARY = 0, 0x0400, 0x0406, 0x040A, 0x0500, 0x0505
PRINT_JOB, CREATE_JOB, SEND_DOCUMENT, GET_JOB, GET_JOBS, GET_PRINTER = 0x02, 0x05, 0x06, 0x09, 0x0A, 0x0B


@pytest.fixture
def app(tmp_path):
    a = App(str(tmp_path / "home"), 0, announce=False).start()
    yield a
    a.stop()


def folder_printer(app, tmp_path, language="pcl5", name=None, **kw):
    out = tmp_path / (name or language)
    return app.add(out.as_uri() + "/", name or language, language, **kw), str(out)


def message(op, pid, *attrs, job=(), uri=None):
    m = c.Message(op, 1, (2, 0))
    m.groups.append(c.Group(c.OPERATION, [c.charset("attributes-charset", "utf-8"), c.language("attributes-natural-language", "en"),
                                          c.uri("printer-uri", uri or "ipp://localhost/ipp/print/" + pid), *attrs]))
    if job:
        m.groups.append(c.Group(c.JOB, job))
    return m


def post(app, pid, body, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    h.request("POST", "/ipp/print/" + pid, body, dict({"Content-Type": "application/ipp"}, **(headers or {})))
    r = h.getresponse()
    data = r.read()
    h.close()
    return r, data


def ipp(app, pid, op, *attrs, job=(), data=b"", uri=None):
    r, out = post(app, pid, message(op, pid, *attrs, job=job, uri=uri).encode() + data)
    assert r.status == 200, (r.status, out[:200])
    return c.read(io.BytesIO(out))


def web(app, method, path, body=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    h.request(method, path, body, headers or {})
    r = h.getresponse()
    data = r.read()
    h.close()
    return r, data


def raw_attr(tag, name, value):
    return struct.pack(">BH", tag, len(name)) + name + struct.pack(">H", len(value)) + value


# ---------------------------------------------------------------- two requests at once

def test_every_request_keeps_the_name_it_came_in_on(app, tmp_path, sample):
    """A phone that reached us as 192.168.1.5 must not be sent to "localhost" because the
    control page asked something at the same moment."""
    p, _ = folder_printer(app, tmp_path)
    svc = app.service
    held, release = threading.Event(), threading.Event()

    class Slow(io.BytesIO):
        def read(self, n=-1):
            if self.tell() >= len(head):           # the document: stop here until the other request is through
                held.set()
                assert release.wait(20)
            return super().read(n)

    head = message(PRINT_JOB, p.id, c.mime("document-format", "application/pdf")).encode()
    answers = {}
    t = threading.Thread(target=lambda: answers.update(a=svc.handle("/ipp/print/" + p.id, Slow(head + open(sample, "rb").read()),
                                                                 "192.168.1.5:8631")))
    t.start()
    assert held.wait(20)
    other = c.read(io.BytesIO(svc.handle("/ipp/print/" + p.id, io.BytesIO(message(GET_PRINTER, p.id).encode()), "localhost:8631")))
    app.state()                                    # the control page looks too
    release.set()
    t.join(30)
    first = c.read(io.BytesIO(answers["a"]))
    assert other.group(c.PRINTER).get("printer-uri-supported") == "ipp://localhost:8631/ipp/print/" + p.id
    assert first.group(c.JOB).get("job-uri").startswith("ipp://192.168.1.5:8631/ipp/print/"), first.group(c.JOB).get("job-uri")
    app.spooler.cancel(app.spooler.get(first.group(c.JOB).get("job-id")))


# ---------------------------------------------------------------- careless and hostile senders

def test_a_fault_of_our_own_costs_one_answer_not_the_connection(app, tmp_path, monkeypatch):
    p, _ = folder_printer(app, tmp_path)
    monkeypatch.setattr(app.service, "printer_attributes", lambda printer: 1 / 0)
    r = ipp(app, p.id, GET_PRINTER)
    assert r.code == INTERNAL and r.request_id == 1
    assert any("could not be handled" in line and "ZeroDivisionError" in line for line in app.lines)


def test_a_job_number_that_is_not_a_number_gets_an_answer(app, tmp_path):
    p, _ = folder_printer(app, tmp_path)
    assert ipp(app, p.id, GET_JOB, c.keyword("job-id", "application/pdf")).code == BAD_REQUEST
    assert ipp(app, p.id, GET_JOB, uri="ipp://localhost/ipp/print/%s/%s" % (p.id, "9" * 5000)).code in (BAD_REQUEST, NOT_FOUND)
    assert ipp(app, p.id, GET_JOBS, c.keyword("limit", "many"), c.keyword("which-jobs", "all")).code == OK


def test_a_broken_setting_does_not_spoil_the_job_list_for_everyone(app, tmp_path):
    """One job whose settings cannot be written back used to make every later Get-Jobs fail."""
    p, _ = folder_printer(app, tmp_path)
    head = message(CREATE_JOB, p.id).encode()[:-1]
    mixed = (bytes((c.JOB,)) + raw_attr(c.INTEGER, b"copies", struct.pack(">i", 2)) + raw_attr(c.KEYWORD, b"", b"two")
             + raw_attr(c.BEGIN, b"media-col", b"") + raw_attr(c.MEMBER, b"", b"media-type") + raw_attr(c.KEYWORD, b"", b"stationery")
             + raw_attr(c.END_COLL, b"", b"") + raw_attr(c.INTEGER, b"", struct.pack(">i", 9))
             + raw_attr(c.NAME, b"job-sheets", b"x" * 3000) + raw_attr(c.KEYWORD, b"what-is-this", b"y"))
    r, out = post(app, p.id, head + mixed + bytes((c.END,)))
    made = c.read(io.BytesIO(out))
    assert r.status == 200 and made.code in (0, 1) and made.group(c.JOB).get("job-id")
    assert {a.name for a in made.group(c.UNSUPPORTED)} >= {"copies", "what-is-this"}
    listed = ipp(app, p.id, GET_JOBS, c.keyword("which-jobs", "all"), c.keyword("requested-attributes", "all"))
    assert listed.code == OK and len(listed.many(c.JOB)) == 1
    kept = {a.name for a in listed.many(c.JOB)[0]}
    assert "what-is-this" not in kept and "job-sheets" not in kept          # unknown, and too long to keep repeating


def test_web_pages_cannot_print(app, tmp_path, sample):
    """A browser says where a posted request comes from; printing programs never do."""
    p, _ = folder_printer(app, tmp_path)
    body = message(PRINT_JOB, p.id, c.mime("document-format", "application/pdf")).encode() + open(sample, "rb").read()
    for origin in ("http://evil.example", "null", "http://localhost:%d" % app.port):
        r, out = post(app, p.id, body, {"Origin": origin})
        assert r.status == 403 and b"Web pages" in out
    assert not app.spooler.jobs()
    r, _ = post(app, p.id, body, {"Host": "evil.example:8631"})          # reached under a name of the page's choosing
    assert r.status == 421 and not app.spooler.jobs()
    r, _ = post(app, p.id, message(GET_PRINTER, p.id).encode(), {"Host": "localhost:%d" % app.port})
    assert r.status == 200


def test_reading_needs_the_control_page_too(app):
    """Another web page could make the service search the network or try addresses for it."""
    for path in ("/api/state", "/api/log", "/api/probe?host=192.0.2.1", "/api/discover"):
        r, out = web(app, "GET", path)
        assert r.status == 403, path
    r, out = web(app, "GET", "/api/state", headers=OURS)
    assert r.status == 200 and json.loads(out)["product"] == "Printglot"


def test_office_documents_from_the_network_are_not_opened(app, tmp_path, monkeypatch):
    """Opening one starts LibreOffice on this computer, and any device on the network can send a job."""
    p, _ = folder_printer(app, tmp_path)
    doc = io.BytesIO()
    with zipfile.ZipFile(doc, "w") as z:
        z.writestr("word/document.xml", "<w:document/>")
    for data in (doc.getvalue(), b"<!DOCTYPE html><html><img src='http://192.0.2.1/x'></html>", b"{\\rtf1 hello}"):
        r = ipp(app, p.id, PRINT_JOB, data=data)
        assert r.code == BAD_FORMAT and "over the network" in r.groups[0].get("status-message")
    assert not app.spooler.jobs() and not os.listdir(app.spooler.folder)
    app.settings["office_from_network"] = True                           # the owner may decide otherwise
    monkeypatch.setattr(app.spooler, "_ensure_worker", lambda pid: None)
    assert ipp(app, p.id, PRINT_JOB, data=doc.getvalue()).code == OK


def test_a_full_queue_or_disk_leaves_nothing_behind(app, tmp_path, sample, monkeypatch):
    p, _ = folder_printer(app, tmp_path)
    pdf = open(sample, "rb").read()
    monkeypatch.setattr(app.spooler, "_ensure_worker", lambda pid: None)
    for _ in range(500):
        app.spooler.create(p, JobOptions())
    r = ipp(app, p.id, PRINT_JOB, c.mime("document-format", "application/pdf"), data=pdf)
    assert r.code == INTERNAL and "too many jobs" in r.groups[0].get("status-message")
    assert not os.listdir(app.spooler.folder)
    with app.spooler._lock:
        app.spooler._jobs.clear()
    import shutil
    monkeypatch.setattr("printglot.spool.shutil.disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 10**12 - 10**6, 10**6))
    r = ipp(app, p.id, PRINT_JOB, c.mime("document-format", "application/pdf"), data=pdf)
    assert r.code == TEMPORARY and "disk" in r.groups[0].get("status-message")
    r, out = web(app, "POST", "/api/print/%s?name=a.pdf" % p.id, pdf, OURS)
    assert r.status == 400 and b"disk" in out
    assert not os.listdir(app.spooler.folder) and not app.spooler.jobs()


def test_a_job_whose_document_never_comes_is_ended(app, tmp_path, sample, monkeypatch):
    """The service promises this to clients (multiple-operation-time-out).  500 such jobs used to block the queue."""
    p, out = folder_printer(app, tmp_path)
    monkeypatch.setattr(app.spooler, "FORGOTTEN", 0.3)
    one = ipp(app, p.id, CREATE_JOB).group(c.JOB).get("job-id")
    two = ipp(app, p.id, CREATE_JOB).group(c.JOB).get("job-id")
    job = app.spooler.get(two)
    with app.spooler.arriving(job):                  # a long upload is not a forgotten job
        time.sleep(0.6)
        states = {j.id: j.state for j in app.spooler.jobs()}
        assert states[one] == 8 and states[two] == 4
        assert "never arrived" in app.spooler.get(one).message
    r = ipp(app, p.id, SEND_DOCUMENT, c.integer("job-id", two), c.boolean("last-document", True),
            c.mime("document-format", "application/pdf"), data=open(sample, "rb").read())
    assert r.code == OK
    assert app.spooler.wait(job, 60).state == 9, job.message
    assert ipp(app, p.id, SEND_DOCUMENT, c.integer("job-id", one), c.boolean("last-document", True),
               c.mime("document-format", "application/pdf"), data=b"%PDF-1.4").code != OK


def test_one_device_cannot_take_every_connection():
    class Quiet(Server):
        def __init__(self):                          # no socket: only the counting is tried
            self.slots, self._held, self._count = threading.BoundedSemaphore(100), {}, threading.Lock()
            self.taken, self.turned_away = [], []

        def shutdown_request(self, request):
            self.turned_away.append(request)

    import socketserver
    s = Quiet()
    real = socketserver.ThreadingMixIn.process_request
    socketserver.ThreadingMixIn.process_request = lambda self, request, addr: self.taken.append(addr[0])
    try:
        for n in range(40):
            s.process_request(n, ("192.168.1.66", 5000 + n))
        assert len(s.taken) == Server.EACH and len(s.turned_away) == 40 - Server.EACH
        s.process_request("other", ("192.168.1.67", 1))
        s.process_request("mapped", ("::ffff:192.168.1.66", 1))
        assert s.taken.count("192.168.1.67") == 1 and len(s.turned_away) == 41 - Server.EACH
        for n in range(60):
            s.process_request(n, ("127.0.0.1", 6000 + n))           # this computer itself is not rationed
        assert s.taken.count("127.0.0.1") == 60
    finally:
        socketserver.ThreadingMixIn.process_request = real


# ---------------------------------------------------------------- LPD and the print folder

class _Wire:
    """One LPD conversation without a network."""

    def __init__(self, app, data: bytes):
        self.h = intake.LPD.__new__(intake.LPD)
        self.h.app, self.h.rfile, self.h.wfile = app, io.BufferedReader(io.BytesIO(data)), io.BytesIO()
        self.h.client_address = ("192.168.1.9", 1023)
        self.h.handle()
        self.said = self.h.wfile.getvalue()


def test_lpd_takes_no_orders_it_should_not(app, tmp_path, monkeypatch):
    p, _ = folder_printer(app, tmp_path, name="office")
    hidden, _ = folder_printer(app, tmp_path, name="private", shared=False)
    monkeypatch.setattr(app.spooler, "_ensure_worker", lambda pid: None)
    control = b"Hhost\nPann\nJReport\nldfA001\n"
    files = b"\x036 dfA001host\nhello\n\0" + b"\x038 dfB001host\nsecond!\n\0"
    job = b"\x02office\n" + b"\x02%d cfA001host\n" % len(control) + control + b"\0" + files
    assert _Wire(app, job).said == b"\0" * 7                             # the queue, the control file twice, each document twice
    titles = sorted(j.options.title for j in app.spooler.jobs())
    assert titles == ["Report (1 of 2)", "Report (2 of 2)"]             # it used to print the last and lose the first
    assert sorted(open(j.path, "rb").read() for j in app.spooler.jobs()) == [b"hello\n", b"second!\n"]
    with app.spooler._lock:
        for j in list(app.spooler._jobs.values()):
            app.spooler._clear(j.path)
        app.spooler._jobs.clear()

    # a length below zero meant "read until the sender hangs up", into memory
    endless = b"\x02office\n\x02-1 cfA001host\n" + b"x" * 300000
    assert _Wire(app, endless).said == b"\0\1"
    assert _Wire(app, b"\x02office\n\x03-5 dfA001host\n" + b"x" * 300000).said == b"\0\1"
    # a sender that gives up, or is cut off, prints nothing and leaves nothing
    _Wire(app, b"\x02office\n" + b"\x036 dfA001host\nhello\n\0" + b"\x01\n")
    _Wire(app, b"\x02office\n" + b"\x0399 dfA001host\nhello")
    # printers that are not shared do not exist for the network
    assert _Wire(app, b"\x02private\n").said == b"\1" and b"no such printer" in _Wire(app, b"\x03private\n").said
    assert not app.spooler.jobs() and not os.listdir(app.spooler.folder)


def test_lpd_and_raw_ports_refuse_office_documents(app, tmp_path, monkeypatch):
    p, _ = folder_printer(app, tmp_path, name="office")
    monkeypatch.setattr(app.spooler, "_ensure_worker", lambda pid: None)
    page = b"<html><body>hello</body></html>"
    _Wire(app, b"\x02office\n" + b"\x03%d dfA001host\n" % len(page) + page + b"\0")
    assert not app.spooler.jobs() and any("not accepted over the network" in line for line in app.lines)
    path = app.spooler.spool_path()
    with open(path, "wb") as f:
        f.write(b"plain text is fine\n")
    intake._submit(app, p.id, path, JobOptions())
    assert len(app.spooler.jobs()) == 1


def test_the_print_folder_keeps_watching_and_prints_once(tmp_path, monkeypatch):
    watched = tmp_path / "drop"
    a = App(str(tmp_path / "home"), 0, announce=False)
    out = tmp_path / "out"
    a.add(out.as_uri() + "/", "office", "text")
    a.start(folder=str(watched), folder_printer="office")
    try:
        watcher = next(e for e in a.extra if isinstance(e, intake.Folder))
        watcher.every = 0.05
        taken = []
        real_take = intake.Folder._take

        def counting(self, path, name):
            taken.append(name)
            return real_take(self, path, name)
        monkeypatch.setattr(intake.Folder, "_take", counting)
        # the file cannot be moved away afterwards, as when another program still has it open
        real_move = intake.shutil.move
        monkeypatch.setattr(intake.shutil, "move", lambda a_, b_: (_ for _ in ()).throw(PermissionError("in use")))
        (watched / "held.txt").write_text("one page\n")
        deadline = time.time() + 30
        while not any("could not be moved" in line for line in a.lines) and time.time() < deadline:
            time.sleep(0.1)
        assert any("could not be moved" in line for line in a.lines)
        time.sleep(1.5)                              # thirty more looks at the folder
        assert taken == ["held.txt"], taken          # it used to print again every two seconds, for ever
        assert len(list(out.glob("*"))) == 1
        # a file that vanishes while it is being looked at used to end the watch for good
        monkeypatch.setattr(intake.shutil, "move", real_move)

        class Gone:
            name, path = "gone.txt", str(watched / "gone.txt")

            def is_file(self, follow_symlinks=True):
                return True

            def stat(self):
                raise FileNotFoundError(self.path)
        real_scan = os.scandir
        monkeypatch.setattr(intake.os, "scandir", lambda path: [Gone()] + list(real_scan(path)))
        time.sleep(0.3)
        assert watcher.is_alive()
        monkeypatch.setattr(intake.os, "scandir", real_scan)
        (watched / "next.txt").write_text("another page\n")
        deadline = time.time() + 30
        while not (watched / "printed" / "next.txt").exists() and time.time() < deadline:
            time.sleep(0.1)
        assert (watched / "printed" / "next.txt").exists() and watcher.is_alive()
    finally:
        a.stop()


# ---------------------------------------------------------------- documents and paper

def test_zip_containers_are_looked_into_with_care(tmp_path):
    def kind(data):
        p = tmp_path / "doc"
        p.write_bytes(data)
        return sniff(str(p))

    good = io.BytesIO()
    with zipfile.ZipFile(good, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", "<x/>")
    assert kind(good.getvalue()) == "application/vnd.oasis.opendocument.text"

    bomb = io.BytesIO()                               # a "mimetype" that unpacks to 300 MB
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", b"\0" * 300_000_000)
    assert len(bomb.getvalue()) < 400_000
    read = []
    real = zipfile.ZipFile.read
    zipfile.ZipFile.read = lambda self, *a, **k: read.append(a) or real(self, *a, **k)
    try:
        assert kind(bomb.getvalue()) == OCTET and not read
    finally:
        zipfile.ZipFile.read = real

    many = io.BytesIO()                               # a list of contents far larger than any document has
    with zipfile.ZipFile(many, "w") as z:
        for n in range(60000):
            z.writestr("word/%040d" % n, b"")
    opened = []
    real_init = zipfile.ZipFile.__init__
    zipfile.ZipFile.__init__ = lambda self, *a, **k: opened.append(a) or real_init(self, *a, **k)
    try:
        assert kind(many.getvalue()) == OCTET and not opened
    finally:
        zipfile.ZipFile.__init__ = real_init

    data = good.getvalue()
    for cut in (len(data) - 30, len(data) - 5, 60, 30):
        for damaged in (data[:cut], data[:cut] + b"\xff" * 40, data[:40] + b"\0" * 20 + data[60:]):
            try:
                assert isinstance(kind(damaged), str)
            except DocumentError:
                pass                                 # the one proper way to say no


@pytest.mark.parametrize("answer,name", [
    (b'@PJL INFO ID\r\n"HP LaserJet 4"\r\n\x0c', ("HP", "HP LaserJet 4")), (b'@PJL INFO ID\r\n"LASERJET 4L"\r\n\x0c', ("HP", "LASERJET 4L")),
    (b"@PJL INFO ID\r\nKyocera FS-1020D\r\n\x0c", ("Kyocera", "Kyocera FS-1020D")), (b'INFO ID \n\n"MFG:Xerox;MDL:Phaser 3250;"\n\x0c', ("Xerox", "Phaser 3250")),
    (b"@PJL INFO ID\r\n\r\n\x0c", None), (b'@PJL INFO ID\r\n"', None), (b"INFO ID" + b"\r\n" * 2500, None), (b"", None)])
def test_what_a_printer_says_its_name_is(answer, name):
    with socket.create_server(("127.0.0.1", 0)) as s:
        def printer():
            line = s.accept()[0]
            with line:
                line.recv(1024)
                line.sendall(answer)
        threading.Thread(target=printer, daemon=True).start()
        did = open_transport("socket://127.0.0.1:%d" % s.getsockname()[1]).device_id()
    assert (did and (did["MFG"], did["MDL"])) == name


def test_paper_sizes_that_are_no_sizes(tmp_path):
    for name in ("9" * 400 + "x1mm", "1x" + "9" * 400 + "in", "roll_" + "9" * 400 + "mm", "x" * 5000, ["a4"], 5, True):
        with pytest.raises(ValueError):
            lookup(name)
    assert lookup("a4").name == "iso_a4_210x297mm" and lookup("100x150mm").width == 10000
    for name, width in (("  100  x 150\tmm ", 10000), ("4 X 6 in", 10160), ('4*6"', 10160), ("10x15cm", 10000), ("Roll 80 mm", 8000), ("roll_80mm", 8000),
                        ("roll80mm", 8000), ("roll_receipt_58mm", 5800), ("roll - 2 in", 5080)):
        assert lookup(name).width == width, name
    for bad in (dict(dpi=3.5), dict(dpi="300"), dict(dpi=True), dict(dpi=[300, "x"]), dict(media=["a4"]), dict(options=[1]),
                dict(options={"a": float("nan")}), dict(id=5), dict(language=None), dict(uri=["socket://x"])):
        d = dict(id="one", name="One", uri="socket://192.0.2.1", language="pcl5")
        d.update(bad)
        with pytest.raises(PrintglotError):
            Printer(**d).check()


def test_settings_that_do_not_fit_get_a_plain_answer(tmp_path, sample):
    """Tape as wide as a sheet, or a head set to a word: say what to check, not which line of code tripped."""
    for language, loaded, asked in (("ptouch", "roll_300mm", None), ("brother_ql", None, "300x3000mm"), ("escpr", None, "3x3mm")):
        p = Printer("x", "Labels", (tmp_path / language).as_uri() + "/", language, media=loaded).check()
        with pytest.raises(LanguageError) as e:
            print_file(p, sample, JobOptions(media=asked and lookup(asked).name))
        assert "paper size" in str(e.value) and "Labels" in str(e.value)
    p = Printer("r", "Receipts", (tmp_path / "r").as_uri() + "/", "escpos", options={"head_dots": "wide", "darkness": "1e999"}).check()
    print_file(p, sample, JobOptions())              # a setting that is no number counts as not set
    text = Printer("t", "Text", (tmp_path / "t").as_uri() + "/", "text").check()
    with pytest.raises(DocumentError):               # it used to "print" nothing and report success
        print_file(text, sample, JobOptions(page_ranges=[(7, 9)]))
    title = Printer("c", "Files", (tmp_path / "c").as_uri() + "/", "pdf").check()
    print_file(title, sample, JobOptions(title="CON"))
    assert os.listdir(str(tmp_path / "c")) == ["print CON.pdf"]          # Windows keeps CON, NUL, COM1... for its devices


# ---------------------------------------------------------------- settings

def test_settings_hold_the_kinds_of_values_the_program_counts_on(app, tmp_path):
    p, _ = folder_printer(app, tmp_path, name="office")
    for change in ({"location": 5}, {"location": ["a", "b"]}, {"make_model": {"x": 1}}, {"media_ready": 7}, {"media_ready": [1, "iso_a4_210x297mm"]},
                   {"shared": "no"}, {"color": "yes"}, {"duplex": 0}, {"name": "A\x00B\nC"}):
        r, out = web(app, "PUT", "/api/printers/office", json.dumps(change).encode(), OURS)
        assert r.status == 200, (change, out)
        r, out = web(app, "GET", "/api/state", headers=OURS)       # the page still loads, whatever was sent
        assert r.status == 200, (change, out)
    now = app.store.get("office")
    assert (now.location, now.make_model, now.media_ready, now.shared, now.color, now.duplex, now.name) == \
        ("", "", ["iso_a4_210x297mm"], False, True, False, "A B C")
    assert ipp_direct(app, "office", GET_PRINTER).code == NOT_FOUND     # no longer shared
    app.edit("office", {"shared": True})
    assert ipp_direct(app, "office", GET_PRINTER).code == OK
    for change in ({"dpi": "fine"}, {"options": "x"}, {"media": 12}, {"uri": 7}, {"language": ["pcl5"]}):
        r, out = web(app, "PUT", "/api/printers/office", json.dumps(change).encode(), OURS)
        assert r.status == 400 and b"error" in out, (change, out)
    r, out = web(app, "POST", "/api/printers", json.dumps({"uri": "socket://192.0.2.1", "name": ["x"], "language": "pcl5"}).encode(), OURS)
    assert r.status == 400


def ipp_direct(app, pid, op):
    return c.read(io.BytesIO(app.service.handle("/ipp/print/" + pid, io.BytesIO(message(op, pid).encode()), "localhost")))


def test_a_settings_file_edited_by_hand(tmp_path):
    folder = tmp_path / "home"
    s = Store(str(folder))
    s.put(Printer("one", "One", "socket://192.0.2.1", "pcl5"))
    path = folder / "printers.json"
    data = json.loads(path.read_text())
    data["printers"][0].update(location=None, shared="false", color="on", media_ready="a4", caps=[], uuid=9, make_model=3)
    path.write_text(json.dumps(data))
    p = Store(str(folder)).get("one")
    assert (p.location, p.shared, p.color, p.media_ready, p.caps, p.make_model) == ("", False, True, [], {}, "")
    assert p.uuid == Store(str(folder)).get("one").uuid and len(p.uuid) == 36      # the same one every time it is read
    for broken in ("[]", '{"printers": {}}', '{"printers": [5]}', '{"printers": [{"id": 5, "name": "x", "uri": "socket://h", "language": "pcl5"}]}',
                   '{"printers": [], "settings": []}', "[" * 100000, "{",
                   json.dumps({"printers": [data["printers"][0], data["printers"][0]]})):
        path.write_text(broken)
        with pytest.raises(PrintglotError) as e:
            Store(str(folder))
        assert "damaged" in str(e.value)


def test_two_copies_of_the_program_share_the_settings_file(tmp_path, monkeypatch):
    folder = str(tmp_path / "home")
    service, command = Store(folder), Store(folder)
    service.put(Printer("one", "One", "socket://192.0.2.1", "pcl5"))
    assert command.get("one")
    # On Windows the file cannot be replaced while the other copy is reading it.  That passes in a moment.
    real, tries = os.replace, []

    def busy(a, b):
        tries.append(a)
        if len(tries) < 4:
            raise PermissionError(13, "in use")
        return real(a, b)
    monkeypatch.setattr("printglot.config.os.replace", busy)
    command.put(Printer("two", "Two", "socket://192.0.2.2", "pcl5"))
    assert len(tries) == 4
    monkeypatch.setattr("printglot.config.os.replace", real)
    # ...and for that moment it cannot be read either.  The change must not be missed for good.
    import builtins
    real_open, failed = builtins.open, []

    def locked(file, *a, **k):
        if str(file).endswith("printers.json") and not failed:
            failed.append(file)
            raise PermissionError(13, "in use")
        return real_open(file, *a, **k)
    monkeypatch.setattr(builtins, "open", locked)
    assert service.get("two") is None and failed                     # the first look fails...
    assert service.get("two") is not None                            # ...and the next one sees it
    monkeypatch.setattr(builtins, "open", real_open)
    monkeypatch.setattr("printglot.config.os.replace", lambda a, b: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    with pytest.raises(PrintglotError) as e:
        command.put(Printer("three", "Three", "socket://192.0.2.3", "pcl5"))
    assert "could not be saved" in str(e.value)
    assert [n for n in os.listdir(folder) if n.startswith(".printers-")] == []     # no half-written file left


def test_another_computer_may_not_reach_into_this_one(app, tmp_path):
    """With remote management switched on, addresses that write files or open ports stay for this computer only."""
    body = lambda uri: io.BytesIO(json.dumps({"uri": uri, "name": "x", "language": "text"}).encode())
    for uri in ((tmp_path / "x").as_uri() + "/", "serial:///dev/ttyS0", "parallel:///dev/lp0", "FILE:///etc/cron.d/x", "com://COM1", "lpt://LPT1"):
        with pytest.raises(PrintglotError) as e:
            app.api("POST", ["printers"], {}, body(uri), local=False)
        assert "only be set on the computer" in str(e.value)
    made = app.api("POST", ["printers"], {}, body("socket://192.0.2.1"), local=False)
    with pytest.raises(PrintglotError):
        app.api("PUT", ["printers", made["id"]], {}, io.BytesIO(json.dumps({"uri": (tmp_path / "y").as_uri()}).encode()), local=False)
    assert app.api("POST", ["printers"], {}, body((tmp_path / "z").as_uri() + "/"))["id"]       # on this computer it is the owner's choice
    app.settings["remote_admin"] = "yes"             # only a plain true switches it on
    h = type("H", (), {"app": app, "_local": lambda self: False})()
    from printglot.httpd import Handler
    assert Handler._may_manage(h) is False


# ---------------------------------------------------------------- printers that answer nonsense

def test_a_printer_may_answer_anything_about_itself():
    odd = [c.Attr("x", c.INTEGER, [7]), c.Attr("x", c.KEYWORD, ["RSx-y", "W8", 5]), c.Attr("x", c.RESOLUTION, [(300, 300, 3), (1, 2), 9]),
           c.Attr("x", c.BEGIN, [c.Group(c.BEGIN, [c.integer("a", 1)])]), c.Attr("x", c.OCTETS, [b"\xff\x00"]), c.Attr("x", c.NO_VALUE, []),
           c.Attr("x", c.RANGE, [(1, 2, 3)]), c.Attr("x", c.TEXT, ["t" * 5000]), c.Attr("x", c.BOOLEAN, [True])]
    names = ["urf-supported", "media-supported", "copies-supported", "printer-device-id", "printer-make-and-model", "document-format-supported",
             "pwg-raster-document-resolution-supported", "printer-resolution-supported", "color-supported", "print-quality-supported",
             "sides-supported", "media-default", "media-ready", "pclm-strip-height-preferred", "printer-location", "printer-uuid"]
    for value in odd:
        g = c.Group(c.PRINTER)
        for n in names:
            g.append(c.Attr(n, value.tag, list(value.values)))
        caps = capabilities(g)
        json.dumps(caps)                             # it is saved with the printer
        choose_language(caps)
        assert isinstance(caps["copies"], int) and isinstance(caps["color"], bool) and caps["pclm_strip"] in (None, 7)
    real = c.Group(c.PRINTER, [c.keyword("urf-supported", "W8", "RS300-600", "DM3"), c.rng("copies-supported", (1, 99)),
                               c.resolution("printer-resolution-supported", 300, 600), c.boolean("color-supported", True),
                               c.mime("document-format-supported", "image/urf", "application/pdf"), c.integer("pclm-strip-height-preferred", 16)])
    caps = capabilities(real)
    assert (caps["urf_res"], caps["urf_back"], caps["copies"], caps["resolutions"], caps["color"], caps["pclm_strip"]) == \
        ([300, 600], "rotated", 99, [300, 600], True, 16)
    assert choose_language(caps)[0] == "urf"


def test_a_printer_that_fetches_its_jobs_may_say_anything():
    for body in (b"[" * 50000, b"\xff\xfe", b"{" * 20000 + b"}" * 20000, b"[1]"):
        assert pickup.answer("POST", "nobody", {}, "application/json", body)[0] == 400


def test_a_short_apple_raster_file(tmp_path):
    from printglot.rasterfmt import RasterFile
    p = tmp_path / "r.urf"
    for data in (b"UNIRAST\0", b"UNIRAST\0\0\0", b"RaS2"):
        p.write_bytes(data)
        try:
            f = RasterFile(str(p))
            assert list(f.pages()) == []
            f.close()
        except DocumentError:
            pass


# ---------------------------------------------------------------- real IPP printers of every age

class _IppPrinter:
    """A stand-in for a network printer: it speaks the IPP versions it is told to, and counts copies or not."""

    def __init__(self, speaks=((2, 0), (1, 1)), copies=1):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from printglot.httpd import _Body
        me = self
        self.speaks, self.copies, self.jobs, self.turned_away = speaks, copies, [], []

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = _Body(self)
                req = c.read(body)
                doc = b""
                while not body.done:
                    doc += body.read(65536)
                out = c.Message(0, req.request_id, req.version if req.version in me.speaks else me.speaks[0])
                out.groups.append(c.Group(c.OPERATION, [c.charset("attributes-charset", "utf-8"),
                                                        c.language("attributes-natural-language", "en")]))
                if req.version not in me.speaks:
                    out.code = 0x0503
                    me.turned_away.append(req.version)
                elif req.code == GET_PRINTER:
                    out.groups.append(c.Group(c.PRINTER, [
                        c.keyword("ipp-versions-supported", *["%d.%d" % v for v in me.speaks]), c.rng("copies-supported", (1, me.copies)),
                        c.mime("document-format-supported", "application/pdf", "application/octet-stream"),
                        c.text("printer-make-and-model", "Old Laser 4"), c.keyword("sides-supported", "one-sided")]))
                elif req.code == PRINT_JOB:
                    me.jobs.append((req.version, req.group(c.JOB).get("copies"), len(doc)))
                    out.groups.append(c.Group(c.JOB, [c.integer("job-id", len(me.jobs)), c.enum("job-state", 9)]))
                else:
                    out.groups.append(c.Group(c.JOB, [c.integer("job-id", 1), c.enum("job-state", 9)]))
                data = out.encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/ipp")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.uri = "ipp://127.0.0.1:%d/ipp/print" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_printers_that_only_speak_an_old_ipp(app, sample):
    """Network printers from before about 2010 turn away a request marked IPP 2.0.  They used to get no other."""
    size = os.path.getsize(sample)
    old = _IppPrinter(speaks=((1, 1),))
    try:
        by_hand = Printer("a", "A", old.uri, "pdf").check()          # added by hand: nothing is known about it
        print_file(by_hand, sample, JobOptions())
        assert old.jobs == [((1, 1), None, size)] and old.turned_away == [(2, 0)]
        del old.jobs[:], old.turned_away[:]
        asked = app.add(old.uri, "old")                              # asked first: it said which versions it speaks
        assert asked.caps["ipp_versions"] == ["1.1"] and asked.language == "pdf"
        del old.turned_away[:]
        print_file(asked, sample, JobOptions())
        assert old.jobs == [((1, 1), None, size)] and not old.turned_away
    finally:
        old.close()
    oldest = _IppPrinter(speaks=((1, 0),))
    try:
        print_file(Printer("b", "B", oldest.uri, "pdf").check(), sample, JobOptions())
        assert oldest.jobs == [((1, 0), None, size)] and oldest.turned_away == [(2, 0), (1, 1)]
    finally:
        oldest.close()


def test_copies_on_a_printer_that_cannot_count(app, sample):
    """Three copies were asked for and one came out, without a word."""
    size = os.path.getsize(sample)
    plain = _IppPrinter(copies=1)
    counting = _IppPrinter(copies=99)
    try:
        print_file(app.add(plain.uri, "plain"), sample, JobOptions(copies=3))
        assert plain.jobs == [((2, 0), None, size)] * 3
        print_file(app.add(counting.uri, "counting"), sample, JobOptions(copies=3))
        assert counting.jobs == [((2, 0), 3, size)]
        del plain.jobs[:]
        print_file(Printer("c", "C", plain.uri, "pdf").check(), sample, JobOptions(copies=2))      # nothing known: send it twice
        assert len(plain.jobs) == 2
    finally:
        plain.close()
        counting.close()


# ---------------------------------------------------------------- the command line

def test_the_service_settings_have_a_command(tmp_path, capsys):
    """These settings existed, but only for those who found them in the code and edited the file by hand."""
    from printglot import cli
    home = str(tmp_path / "home")
    run = lambda *words: cli.main(["--home", home, *words])
    assert run("add", "Office", "socket://192.0.2.9", "--language", "pcl5") == 0
    assert run("setting", "default", "office") == 0 and run("setting", "office_from_network", "yes") == 0
    assert run("setting", "allowed_hosts", "Print.Example.lan, pc7") == 0
    assert Store(home).settings == {"default": "office", "office_from_network": True, "allowed_hosts": ["print.example.lan", "pc7"]}
    capsys.readouterr()
    assert run("setting") == 0
    shown = capsys.readouterr().out
    assert "office_from_network  yes" in shown and "print.example.lan, pc7" in shown and "remote_admin" in shown
    for wrong in (("setting", "strict_users", "maybe"), ("setting", "nonsense", "yes"), ("setting", "default", "nobody"),
                  ("setting", "allowed_hosts", "a b"), ("setting", "default"), ("serve", "--port", "99999"),
                  ("serve", "--port", "0", "--raw", "99999=office")):
        assert run(*wrong) == 1, wrong
        assert capsys.readouterr().err.startswith("printglot: "), wrong           # a sentence, not a traceback
    assert run("setting", "office_from_network", "no") == 0 and run("setting", "allowed_hosts", "none") == 0
    assert Store(home).settings == {"default": "office"}


def test_a_running_service_takes_a_changed_setting_at_once(app, tmp_path):
    """The printing side kept a list of settings of its own when it started with none, and never saw a change."""
    from printglot import cli
    p, _ = folder_printer(app, tmp_path)
    page = b"<html><body>hello</body></html>"
    assert ipp(app, p.id, PRINT_JOB, data=page).code == BAD_FORMAT
    assert cli.main(["--home", app.store.folder, "setting", "office_from_network", "yes"]) == 0
    app.spooler._ensure_worker = lambda pid: None
    assert ipp(app, p.id, PRINT_JOB, data=page).code == OK
    assert app.service.settings is app.store.settings
