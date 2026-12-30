"""The service as a whole: IPP, the queue, connections, other ways in, discovery and safety."""
import errno
import glob
import gzip
import http.client
import io
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import zlib

import numpy as np
import pytest

import decoders
import mode10
from printglot import cli, langs, mdns
from printglot.app import App
from printglot.config import Printer, Store
from printglot.discovery import _from_bonjour, identify, snmp
from printglot.errors import Canceled, PrintglotError, SendFailed, Unreachable
from printglot.httpd import make_server
from printglot.ipp import codec as c
from printglot.ipp.client import IppClient, capabilities
from printglot.media import lookup
from printglot.page import JobOptions
from printglot.rasterfmt import RasterFile
from printglot.render import Document, Target
from printglot.transports import Sending, open_transport

DONE, CANCELED, FAILED = 9, 7, 8


@pytest.fixture
def app(tmp_path):
    a = App(str(tmp_path / "home"), 0, announce=False).start()
    yield a
    a.stop()


def folder_printer(app, tmp_path, language, name=None, **kw):
    out = tmp_path / (name or language)
    return app.add(out.as_uri() + "/", name or language, language, **kw), str(out)


def the_file(folder):
    names = [n for n in glob.glob(folder + "/*") if not n.endswith(".part")]
    assert len(names) == 1, names
    with open(names[0], "rb") as f:
        return f.read()


def ipp(app, pid, op, *attrs, job=(), data=b"", headers=None, port=None):
    m = c.Message(op, 1, (2, 0))
    uri = "ipp://localhost/ipp/print/" + pid
    m.groups.append(c.Group(c.OPERATION, [c.charset("attributes-charset", "utf-8"),
                                          c.language("attributes-natural-language", "en"),
                                          c.uri("printer-uri", uri), c.name_("requesting-user-name", "tester"), *attrs]))
    if job:
        m.groups.append(c.Group(c.JOB, job))
    h = http.client.HTTPConnection("127.0.0.1", port or app.port, timeout=30)
    h.request("POST", "/ipp/print/" + pid, m.encode() + data, dict({"Content-Type": "application/ipp"}, **(headers or {})))
    r = h.getresponse()
    out = c.read(io.BytesIO(r.read()))
    h.close()
    return out


def web(app, method, path, body=None, headers=None, host="127.0.0.1"):
    h = http.client.HTTPConnection(host, app.port, timeout=60)
    h.request(method, path, body, headers or {})
    r = h.getresponse()
    data = r.read()
    h.close()
    return r, data


OURS = {"X-Printglot": "1"}


# ---------------------------------------------------------------- the IPP wire format

def test_ipp_messages_round_trip_and_survive_damage():
    m = c.Message(0x0002, 7, (2, 0))
    m.groups.append(c.Group(c.OPERATION, [
        c.charset("attributes-charset", "utf-8"), c.keyword("k", "a", "b"), c.integer("i", -5, 7), c.boolean("b", True),
        c.resolution("r", 600), c.rng("g", (1, 9)), c.coll("col", [c.coll("size", [c.integer("x", 21000)]),
                                                                 c.keyword("t", "auto")])]))
    raw = m.encode()
    again = c.read(io.BytesIO(raw))
    assert again.encode() == raw and again.groups[0].get("col").get("size").get("x") == 21000
    rnd = random.Random(5)
    for _ in range(3000):
        b = bytearray(raw)
        for _ in range(rnd.randint(1, 6)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        try:
            c.read(io.BytesIO(bytes(b[:rnd.randint(1, len(b))])))
        except c.IppError:
            pass


# ---------------------------------------------------------------- printing over IPP

@pytest.mark.parametrize("packing", ["none", "gzip", "deflate", "zlib-wrapped"])
def test_ipp_print_job(app, tmp_path, sample, packing):
    p, out = folder_printer(app, tmp_path, "pcl5")
    data = open(sample, "rb").read()
    raw = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = {"none": data, "gzip": gzip.compress(data), "deflate": raw.compress(data) + raw.flush(),
            "zlib-wrapped": zlib.compress(data)}[packing]
    extra = [] if packing == "none" else [c.keyword("compression", packing.split("-")[0].replace("zlib", "deflate"))]
    r = ipp(app, p.id, 2, c.mime("document-format", "application/pdf"), *extra,
            job=[c.integer("copies", 3), c.keyword("media", "iso_a4_210x297mm")], data=data)
    assert r.code == 0
    job = app.spooler.wait(app.spooler.get(r.group(c.JOB).get("job-id")), 60)
    assert job.state == DONE, job.message
    sent = the_file(out)
    assert b"\x1b&l3X" in sent and b"\x1b&l26A" in sent             # three copies on A4


def test_ipp_refuses_what_it_should(app, tmp_path, sample):
    p, out = folder_printer(app, tmp_path, "pcl5")
    pdf = open(sample, "rb").read()
    fmt = c.mime("document-format", "application/pdf")
    assert ipp(app, p.id, 2, c.mime("document-format", "application/x-unknown"), data=pdf).code == 0x040A
    assert ipp(app, p.id, 2, fmt, c.keyword("compression", "gzip"), data=pdf).code == 0x0410
    assert ipp(app, p.id, 2, fmt).code == 0x0400                      # no document
    assert ipp(app, "nobody", 0x0B).code == 0x0406
    assert ipp(app, p.id, 0x4001).code == 0x0501                      # an operation it does not have
    strict = c.boolean("ipp-attribute-fidelity", True)
    assert ipp(app, p.id, 2, fmt, strict, job=[c.integer("copies", 5000)], data=pdf).code == 0x040B
    assert not os.path.exists(out)
    assert ipp(app, p.id, 4, fmt, job=[c.integer("copies", 5000)]).code == 0x0001 and ipp(app, p.id, 0x0B).code == 0      # only told
    log = [line.split(" 200 ")[1] for line in app.lines if " 200 " in line]             # the log says what was asked for, and why not
    assert log[3:5] == ["Get-Printer-Attributes (0x0406, There is no printer at that address.)", "operation 0x4001 (0x0501, That operation is not supported.)"]
    assert log[-2:] == ["Validate-Job (0x0001, ignored: copies)", "Get-Printer-Attributes"]


def test_color_printer_does_not_default_to_gray(app, tmp_path):
    p, _ = folder_printer(app, tmp_path, "pcl3gui2")
    g = ipp(app, p.id, 0x0B).group(c.PRINTER)
    assert g.get("print-color-mode-default") == "color" and g.get("color-supported") is True


def test_receipt_is_as_long_as_its_text(app, tmp_path):
    """A computer asks for 80 x 200 mm; the roll must stop after the last line."""
    p, out = folder_printer(app, tmp_path, "escpos")
    text = b"MILK   2.10\nBREAD  3.40\nTOTAL  5.50\n"
    r = ipp(app, p.id, 2, c.mime("document-format", "text/plain"), data=text,
            job=[c.keyword("media", "custom_80x200mm_80x200mm")])
    job = app.spooler.wait(app.spooler.get(r.group(c.JOB).get("job-id")), 60)
    assert job.state == DONE, job.message
    page = np.asarray(decoders.escpos(the_file(out), 576)[0])
    assert page.any() and page.shape[0] / 203 * 25.4 < 40


# ---------------------------------------------------------------- the official conformance suites

SUITES = "/usr/share/cups/ipptool"


@pytest.mark.skipif(not shutil.which("ipptool") or not os.path.exists(SUITES + "/ipp-2.0.test"),
                    reason="needs the CUPS ipptool")
@pytest.mark.parametrize("suite", ["ipp-1.1.test", "ipp-2.0.test"])
def test_official_ipp_suite(app, tmp_path, sample, evidence, suite):
    p, _ = folder_printer(app, tmp_path, "pcl5", duplex=True)
    r = subprocess.run(["ipptool", "-tI", "-f", sample, "ipp://localhost:%d/ipp/print/%s" % (app.port, p.id),
                        os.path.join(SUITES, suite)], stdout=subprocess.PIPE, timeout=300)
    text = r.stdout.decode()
    assert text.count("[FAIL]") == 0 and text.count("[PASS]") > 20, text[-3000:]
    evidence("ipp-server", "CUPS ipptool, " + suite, "%d tests passed, 0 failed" % text.count("[PASS]"), True)


@pytest.mark.skipif("PWG_SUITE" not in os.environ, reason="set PWG_SUITE to a folder with ipp-everywhere.test and samples")
@pytest.mark.parametrize("lang", ["pcl5", "pcl3gui2"])
def test_official_everywhere_suite(app, tmp_path, sample, evidence, lang):
    p, _ = folder_printer(app, tmp_path, lang, duplex=True)
    r = subprocess.run(["ipptool", "-tI", "-f", sample, "ipp://localhost:%d/ipp/print/%s" % (app.port, p.id),
                        "ipp-everywhere.test"], cwd=os.environ["PWG_SUITE"], stdout=subprocess.PIPE, timeout=900)
    text = r.stdout.decode()
    printed = sum(1 for x in text.splitlines() if "Print " in x and "dpi" in x and "[PASS]" in x)
    assert text.count("[FAIL]") == 0 and printed >= 24, text[-3000:]
    evidence("ipp-server", "PWG IPP Everywhere suite (%s printer)" % lang,
             "0 failed; %d raster print jobs accepted and printed" % printed, True)


# ---------------------------------------------------------------- the queue

def test_two_printers_draw_at_once(app, tmp_path, sample):
    """PDFium crashes when two threads use it, which once took the whole service down."""
    jobs = []
    for lang in ("pcl5", "pcl3gui2", "zpl", "escpos"):
        p, _ = folder_printer(app, tmp_path, lang)
        jobs += [app.spooler.submit_file(p, sample, JobOptions(title="n%d" % i)) for i in range(2)]
    for j in jobs:
        assert app.spooler.wait(j, 120).state == DONE, j.message


def test_unreachable_printer_waits_and_can_be_canceled(app, sample):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = app.add("socket://127.0.0.1:%d" % port, "Off", "pcl5")
    j = app.spooler.submit_file(p, sample, JobOptions())
    end = time.time() + 30
    while j.state != 6 and time.time() < end:
        time.sleep(0.1)
    assert j.state == 6 and "Trying again" in j.message
    app.spooler.cancel(j)
    assert app.spooler.wait(j, 20).state == CANCELED


def _worker_of(parent):
    for d in glob.glob("/proc/[0-9]*"):
        try:
            stat = open(d + "/stat").read().rsplit(")", 1)[1].split()
            if int(stat[1]) == parent and "printglot.worker" in open(d + "/cmdline").read():
                return int(d[6:])
        except (OSError, IndexError, ValueError):
            pass
    return None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="looks at /proc")
def test_a_crash_spoils_one_job_only(app, tmp_path, sample):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)                                                 # accepts, then never reads
        slow = app.add("socket://127.0.0.1:%d" % s.getsockname()[1], "Slow", "postscript", options={"level": "1"})
        j = app.spooler.submit_file(slow, sample, JobOptions())
        pid, end = None, time.time() + 30
        while not (pid and j.sending.sent) and time.time() < end:
            pid = _worker_of(os.getpid()) or pid
            time.sleep(0.05)
        os.kill(pid, signal.SIGKILL)
        assert app.spooler.wait(j, 30).state == FAILED and "unexpectedly" in j.message
    p, _ = folder_printer(app, tmp_path, "pcl5")
    assert app.spooler.wait(app.spooler.submit_file(p, sample, JobOptions()), 60).state == DONE


def test_canceled_job_leaves_no_partial_file(tmp_path):
    ctx = Sending()

    def pieces():
        yield b"first"
        ctx.cancel.set()
        yield b"second"

    with pytest.raises(Canceled):
        open_transport((tmp_path / "x").as_uri() + "/").send(pieces(), ctx)
    assert os.listdir(tmp_path / "x") == []


def test_command_line_and_service_share_one_list(app, tmp_path, sample):
    home = ["--home", app.store.folder]
    job_file = app.spooler.spool_path()                              # a document waiting in the service
    assert cli.main(home + ["add", "From CLI", (tmp_path / "cli").as_uri() + "/", "-l", "escp9"]) == 0
    assert app.store.get("from-cli") is not None and os.path.exists(job_file)
    assert cli.main(home + ["print", sample, "-p", "from-cli", "--pages", "1"]) == 0
    assert os.path.exists(job_file) and os.listdir(tmp_path / "cli")
    assert cli.main(home + ["set", "from-cli", "--option", "wide=true"]) == 0
    assert app.store.get("from-cli").options == {"wide": "true"}
    assert cli.main(home + ["remove", "from-cli"]) == 0 and app.store.get("from-cli") is None


# ---------------------------------------------------------------- connections

def catch(handler):
    """A one-connection server; returns (port, box) and fills box["data"]."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    box = {}

    def run():
        k, _ = s.accept()
        with k:
            k.settimeout(10)
            box["data"] = handler(k)
        s.close()
    box["thread"] = threading.Thread(target=run, daemon=True)
    box["thread"].start()
    return s.getsockname()[1], box


def read_all(k):
    out = b""
    while True:
        b = k.recv(65536)
        if not b:
            return out
        out += b


def test_socket_connection(evidence):
    port, box = catch(read_all)
    ctx = Sending()
    open_transport("socket://127.0.0.1:%d" % port).send([b"hello ", b"printer" * 5000], ctx)
    box["thread"].join(10)
    assert box["data"] == b"hello " + b"printer" * 5000 and ctx.sent == len(box["data"])
    evidence("connection:socket", "a TCP listener", "every byte arrived in order", False)


def test_socket_that_breaks_is_not_retried():
    def drop(k):
        k.recv(10)
        k.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0\0\0\0\0")
        return b""
    port, _ = catch(drop)
    with pytest.raises(SendFailed):
        open_transport("socket://127.0.0.1:%d" % port).send((b"x" * 65536 for _ in range(2000)), Sending())


def test_lpd_both_ways(app, tmp_path, sample, evidence):
    from printglot.intake import start_lpd
    p, out = folder_printer(app, tmp_path, "pcl5")
    server = start_lpd(app, "127.0.0.1", 0)
    try:
        data = open(sample, "rb").read()
        ctx = Sending(job=JobOptions(title="Quarterly report"))
        open_transport("lpd://127.0.0.1:%d/%s" % (server.server_address[1], p.id)).send([data], ctx)
        end = time.time() + 30
        while not app.spooler.jobs(p.id) and time.time() < end:
            time.sleep(0.05)
        j = app.spooler.wait(app.spooler.jobs(p.id)[0], 60)
        assert j.state == DONE and j.options.title == "Quarterly report"
        assert the_file(out).startswith(b"\x1bE")
    finally:
        server.shutdown()
        server.server_close()
    evidence("connection:lpd", "this program's own LPD server", "job, title and document arrived", False)


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo terminal")
def test_serial_connection(evidence):
    import termios
    master, slave = os.openpty()
    box = bytearray()

    def drain():
        while True:
            try:
                b = os.read(master, 4096)
            except OSError:
                return
            if not b:
                return
            box.extend(b)
    t = threading.Thread(target=drain, daemon=True)
    t.start()
    data = bytes(range(256)) * 20
    open_transport("serial://%s?baud=9600&bits=8&parity=n" % os.ttyname(slave)).send([data], Sending())
    end = time.time() + 10
    while len(box) < len(data) and time.time() < end:
        time.sleep(0.02)
    speed = termios.tcgetattr(slave)[5]
    os.close(slave)
    os.close(master)
    assert bytes(box) == data and speed == termios.B9600               # no byte altered by the line driver
    evidence("connection:serial", "a pseudo terminal", "all 256 byte values passed unchanged at 9600 baud", False)


def test_raw_port_and_print_folder(tmp_path, sample):
    a = App(str(tmp_path / "home"), 0, announce=False)
    a.add((tmp_path / "out").as_uri() + "/", "Out", "pcl5", id="out")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    drop = tmp_path / "drop"
    a.start(raw="%d=out" % port, folder=str(drop), folder_printer="out")
    try:
        with socket.create_connection(("127.0.0.1", port)) as k:
            k.sendall(open(sample, "rb").read())
        shutil.copy(sample, drop / "report.pdf")
        end = time.time() + 60
        while time.time() < end and not (len(a.spooler.jobs()) == 2 and all(j.done for j in a.spooler.jobs())
                                         and (drop / "printed" / "report.pdf").exists()):
            time.sleep(0.1)
        assert [j.state for j in a.spooler.jobs()] == [DONE, DONE]
        assert (drop / "printed" / "report.pdf").exists() and not (drop / "report.pdf").exists()
    finally:
        a.stop()


def test_ipp_printer_behind_printglot(app, tmp_path, sample):
    """One copy prints to another copy, which plays the part of a modern printer."""
    far = App(str(tmp_path / "far"), 0, announce=False).start()
    try:
        folder_printer(far, tmp_path, "pcl3gui2", "real", duplex=True)
        near = app.add("ipp://127.0.0.1:%d/ipp/print/real" % far.port, "Near")
        assert near.language in ("urf", "pwg", "pdf") and near.duplex is True
        j = app.spooler.wait(app.spooler.submit_file(near, sample, JobOptions(sides="two-sided-long-edge")), 90)
        assert j.state == DONE, j.message
        pages = mode10.decode(the_file(str(tmp_path / "real")))
        assert len(pages) == 2
    finally:
        far.stop()


@pytest.mark.skipif(not shutil.which("ippeveprinter"), reason="needs the CUPS ippeveprinter")
@pytest.mark.parametrize("formats,language,ext", [("image/urf,image/jpeg", "urf", "urf"), ("application/pdf", "pdf", "pdf"),
                                                  ("image/pwg-raster", "pwg", "pwg"), ("image/jpeg", "jpeg", "jpg")])
def test_print_to_ippeveprinter(app, tmp_path, sample, evidence, formats, language, ext):
    """CUPS's own simulated IPP Everywhere printer receives the job."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    spool = tmp_path / "spool"
    spool.mkdir()
    env = dict(os.environ)
    if "NO_IPV6_SHIM" in env:                                       # for test machines without IPv6
        env["LD_PRELOAD"] = env["NO_IPV6_SHIM"]
    sim = subprocess.Popen(["ippeveprinter", "-k", "-2", "-d", str(spool), "-p", str(port), "-n", "localhost", "-M", "Test",
                            "-m", "Simulated", "-f", formats, "-s", "60,60", "-r", "off", "Simulated %d" % port], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.time() + 10
        p = None
        while p is None:
            try:
                p = app.add("ipp://localhost:%d/ipp/print" % port, "Sim")
            except Unreachable:
                if time.time() > end or sim.poll() is not None:
                    pytest.skip("ippeveprinter does not start here")
                time.sleep(0.2)
        assert p.language == language
        j = app.spooler.wait(app.spooler.submit_file(p, sample, JobOptions(sides="two-sided-long-edge")), 120)
        assert j.state == DONE, j.message
        got = sorted(glob.glob(str(spool / "*")))
        assert len(got) == (2 if ext == "jpg" else 1) and got[0].endswith((ext, "jpeg"))      # a JPEG is one page
        with Document(sample) as d:
            want = next(d.pages(Target(75, 75, "L", lookup("letter")), JobOptions())).image
        if ext in ("urf", "pwg"):
            f = RasterFile(got[0])
            first = next(f.pages()).image
            f.close()
        else:
            with Document(got[0]) as d:
                first = next(d.pages(Target(75, 75, "L", lookup("letter")), JobOptions())).image
        a = np.asarray(first.convert("L").resize((85, 110)), float).ravel()
        b = np.asarray(want.resize((85, 110)), float).ravel()
        assert np.corrcoef(a, b)[0, 1] > 0.97
        evidence("connection:ipp", "CUPS ippeveprinter, accepting only %s" % formats, "job accepted, page matches", True)
    finally:
        sim.terminate()
        sim.wait(10)


# ---------------------------------------------------------------- safety

def test_only_the_control_page_can_give_orders(app, tmp_path):
    p, _ = folder_printer(app, tmp_path, "pcl5")
    body = json.dumps({"name": "Hacked"})
    r, _ = web(app, "PUT", "/api/printers/" + p.id, body)               # another web page cannot add the header
    assert r.status == 403
    r, _ = web(app, "PUT", "/api/printers/" + p.id, body, dict(OURS, Host="evil.example"))      # DNS rebinding
    assert r.status == 421
    r, _ = web(app, "GET", "/api/state", headers={"Host": "evil.example"})
    assert r.status == 421
    assert app.store.get(p.id).name != "Hacked"
    r, _ = web(app, "PUT", "/api/printers/" + p.id, body, OURS)
    assert r.status == 200 and app.store.get(p.id).name == "Hacked"


def test_the_page_cannot_choose_a_driver(app, tmp_path):
    for body in ({"uri": tmp_path.as_uri() + "/", "language": "ppd", "driver": "foomatic:x"},
                 {"uri": tmp_path.as_uri() + "/", "language": "ppd", "options": {"driver": "/tmp/evil.ppd"}}):
        r, data = web(app, "POST", "/api/printers", json.dumps(body), OURS)
        assert r.status == 400 and b"command line" in data


def test_starting_never_waits_for_a_name_server(monkeypatch):
    """A Mac can take half a minute to look up its own name, and meanwhile Python lets no other lookup through."""
    def slow(*args, **more):
        raise AssertionError("asks a name server")
    for name in ("getfqdn", "gethostbyaddr", "getaddrinfo") + (() if sys.platform == "win32" else ("gethostbyname", "gethostbyname_ex")):
        monkeypatch.setattr(socket, name, slow)
    server = make_server(None, "127.0.0.1", 0)
    assert (server.server_name, server.server_port) == server.socket.getsockname()
    server.server_close()
    here = mdns.local_addresses()
    assert here == list(dict.fromkeys(here)) and not any(ip.startswith("127.") for ip in here)
    if sys.platform != "win32":
        assert (False, "127.0.0.1") in mdns._interfaces()


def test_an_address_that_phones_can_reach_comes_first(monkeypatch):
    class Route:                                                # everything leaves through a VPN
        def __init__(self, *kind):
            self.connect, self.getsockname = lambda to: None, lambda: ("10.8.0.2", 5)

        def __enter__(self):
            return self

        def __exit__(self, *error):
            pass
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "linux")
        m.setattr(mdns.socket, "socket", Route)
        m.setattr(mdns, "_interfaces", lambda: [(False, "127.0.0.1"), (True, "10.8.0.2"), (False, "192.168.1.5"), (False, "169.254.3.3"), (False, "172.17.0.1")])
        found = mdns.local_addresses()
        m.setattr(mdns, "_interfaces", lambda: [(False, "172.17.0.1"), (False, "10.8.0.2")])
        plain = mdns.local_addresses()
    assert found == ["192.168.1.5", "172.17.0.1", "10.8.0.2"] and plain == ["10.8.0.2", "172.17.0.1"]


def test_neighbors_can_print_but_not_manage(tmp_path):
    here = [a for a in mdns.local_addresses() if not a.startswith("127.")]
    if not here:
        pytest.skip("this machine has no network address")
    a = App(str(tmp_path / "home"), 0, share=True, announce=False)
    a.add((tmp_path / "out").as_uri() + "/", "Shared", "pcl5")
    a.add((tmp_path / "out2").as_uri() + "/", "Private", "pcl5", shared=False)
    a.start()
    try:
        r, data = web(a, "GET", "/api/state", host=here[0])
        assert r.status == 403
        r, data = web(a, "GET", "/", host=here[0])
        assert r.status == 200 and b"Shared" in data and b"Private" not in data and b"file://" not in data
        r, data = web(a, "GET", "/style.css", host=here[0])
        assert r.getheader("Content-Type").startswith("text/css") and b":root" in data
        assert ipp(a, "private", 0x0B).code == 0x0406
        assert ipp(a, "shared", 0x0B).code == 0
    finally:
        a.stop()


def test_control_page_can_look_up_and_add_a_model(app):
    r, data = web(app, "GET", "/api/find?name=Epson%20ET-2850", None, OURS)
    found = json.loads(data)
    assert r.status == 200 and found["languages"][0]["id"] == "escpr" and "ESC/P-R" in found["text"]
    r, data = web(app, "GET", "/api/find?name=%3Cscript%3E", None, OURS)
    assert r.status == 200 and json.loads(data)["languages"] == []
    port = "parallel://LPT1" if os.name == "nt" else "parallel:///dev/null"
    body = json.dumps({"uri": port, "name": "Old matrix", "model": "Epson LX-350"})
    r, data = web(app, "POST", "/api/printers", body, OURS)
    assert r.status in (200, 201) and app.store.get("old-matrix").language == "escp9"


def test_control_page_files_are_real(app):
    for path in ("/", "/app.js", "/style.css", "/icon-48.png", "/icon-128.png", "/icon-512.png"):
        r, data = web(app, "GET", path)
        assert r.status == 200 and len(data) > 300, path
        assert "default-src 'none'" in r.getheader("Content-Security-Policy")


def test_upload_convert_and_page_ranges(app, tmp_path, sample):
    p, out = folder_printer(app, tmp_path, "zpl")
    data = open(sample, "rb").read()
    r, got = web(app, "POST", "/api/convert/%s?name=a.pdf&pages=2" % p.id, data, OURS)
    assert r.status == 200 and got.count(b"^XA") == 1 and 'filename="a.' in r.getheader("Content-Disposition")
    r, got = web(app, "POST", "/api/print/%s?name=a.pdf&copies=2" % p.id, data, OURS)
    j = app.spooler.wait(app.spooler.get(json.loads(got)["id"]), 60)
    assert j.state == DONE and b"^PQ2" in the_file(out)
    r, got = web(app, "POST", "/api/print/%s?name=a.pdf&pages=x" % p.id, data, OURS)
    assert r.status == 400


def test_printer_supplied_text_is_harmless():
    f = mdns.Found("Evil\x1b[31m\x00 $(reboot)", "_ipp._tcp")
    f.host, f.port, f.addresses = "x.local.", 631, ["192.0.2.9"]
    f.txt = {"rp": "ipp/print\r\nX-Evil: 1 $(x)", "ty": "Printer\x07\x1b]0;x\x07", "pdl": "image/urf", "urf": "W8,RS600"}
    e = _from_bonjour(f)
    assert "\x1b" not in e["name"] + e["make_model"] and "\x00" not in e["name"]
    assert "\r" not in e["uri"] and " " not in e["uri"] and "$" not in e["uri"]


# ---------------------------------------------------------------- finding printers

# The search that Windows' own settings use.  It always takes half a minute.
SEARCH = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$Info = [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType = WindowsRuntime]
$List = [Windows.Devices.Enumeration.DeviceInformationCollection, Windows.Devices.Enumeration, ContentType = WindowsRuntime]
$Kind = [Windows.Devices.Enumeration.DeviceInformationKind, Windows.Devices.Enumeration, ContentType = WindowsRuntime]::AssociationEndpointService
$Bonjour = '{4526e8c1-8aac-4153-9b16-55e86ada0e54}'
$Search = $Info::FindAllAsync("System.Devices.AepService.ProtocolId:=`"$Bonjour`" AND System.Devices.Dnssd.Domain:=`"local`" AND System.Devices.Dnssd.ServiceName:=`"_ipp._tcp`"",
    [string[]]('System.Devices.Dnssd.PortNumber', 'System.Devices.Dnssd.TextAttributes'), $Kind)
$AsTask = [WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }
$Task = $AsTask.MakeGenericMethod($List).Invoke($null, @($Search))
[void]$Task.Wait(100000)
foreach ($Found in $Task.Result) {
    $About = @{}
    foreach ($Pair in $Found.Properties) { $About[$Pair.Key] = $Pair.Value }
    if ($Found.Name -eq $env:WANTED) { "port $($About['System.Devices.Dnssd.PortNumber'])"; $About['System.Devices.Dnssd.TextAttributes'] }
}
"""


def system_search(name):
    """(what the search for printers that came with this system is called, what it says about this one), or nothing if it has none."""
    if sys.platform == "win32":
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SEARCH], env=dict(os.environ, WANTED=name), capture_output=True, timeout=200)
        return (None if r.returncode else "Windows' own search for devices"), r.stdout.decode("utf-8", "replace")
    if not shutil.which("ippfind"):
        return None, ""
    r = subprocess.run(["ippfind", "-T", "5", "_ipp._tcp,_universal", "--exec", "echo", "port {service_port}", "rp={txt_rp}", "URF={txt_urf}", ";"],
                       capture_output=True, timeout=60)
    who = "macOS's own Bonjour, asked by CUPS's ippfind" if sys.platform == "darwin" else "Avahi, asked by CUPS's ippfind"
    return (None if r.returncode > 1 else who), r.stdout.decode("utf-8", "replace")      # 1 is "nothing found", and more that it cannot search


def test_apps_learn_what_a_printer_is_good_for(app, tmp_path):
    """An app may leave out printers that do not say "photo", so Printglot must not just say "document"."""
    for language, more, want in (("pcl3gui2", {}, ["document", "envelope", "photo"]), ("pcl3gui2", {"color": False}, ["document", "envelope"]),
                                 ("zpl", {}, ["label"]), ("escpos", {}, ["receipt"]), ("hpgl", {}, ["document", "large-format"]),
                                 ("instax", {}, ["document", "photo"])):
        p, _ = folder_printer(app, tmp_path, language, "%s %d" % (language, len(app.store.all())), **more)
        said = ipp(app, p.id, 0x0B).group(c.PRINTER)
        assert capabilities(said)["kinds"] == want and app.service.txt_record(p)["kind"] == ",".join(want), language
    p.caps = {"kinds": ["disc", 5, "label", "photo"]}               # what a printer says about itself counts more
    assert app.service.txt_record(p)["kind"] == "label,photo"


def test_an_iphone_can_choose_any_paper_that_is_loaded(app, tmp_path):
    """It offers what "media-ready" names.  The usual size comes first there, and each size has a tray of its own."""
    p, _ = folder_printer(app, tmp_path, "pcl5", media="a4")
    usual, photo, legal, large = "iso_a4_210x297mm", "na_index-4x6_4x6in", "na_legal_8.5x14in", "iso_a3_297x420mm"

    def ready():
        said = ipp(app, p.id, 0x0B).group(c.PRINTER)
        names, trays = said.all("media-ready"), said.all("media-col-ready")
        assert names[0] == said.get("media-default") and set(names) <= set(said.all("media-supported"))
        assert [t.get("media-size").get("x-dimension") for t in trays] == [lookup(n).width for n in names]
        return names, [t.get("media-source") for t in trays]
    assert ready() == ([usual], ["auto"])
    app.edit(p.id, {"media_ready": ["4x6", "a4", "legal", "a3"]})   # A3 is not offered otherwise
    assert ready() == ([usual, photo, legal, large], ["auto", "auto.2", "auto.3", "auto.4"])
    with pytest.raises(PrintglotError, match="unknown paper size"):
        app.edit(p.id, {"media_ready": ["nonsense"]})
    q = app.add("ipp://127.0.0.1:%d/ipp/print/%s" % (app.port, p.id), "Second")       # one that says itself what is loaded
    assert (q.media, q.media_ready) == (None, [usual, photo, legal, large]) and app.view(q)["media_ready"] == [photo, legal, large]
    home = ["--home", str(tmp_path / "other")]
    assert cli.main(home + ["add", "Third", (tmp_path / "third").as_uri() + "/", "-l", "pcl5", "--loaded", "legal, 4x6"]) == 0
    assert Store(home[1]).need("third").media_ready == [legal, photo]
    assert cli.main(home + ["set", "third", "--loaded", ""]) == 0 and Store(home[1]).need("third").media_ready == []


def test_bonjour_announcement(tmp_path, evidence):
    a = App(str(tmp_path / "home"), 0, share=True, bind="127.0.0.1")
    name = "Test %d" % os.getpid()
    a.add((tmp_path / "out").as_uri() + "/", name, "pcl3gui2")
    a.start()
    try:
        if not a.responder:
            pytest.skip("multicast is not available here")
        time.sleep(1.2)
        found = [f for f in mdns.browse(("_universal._sub._ipp._tcp",), 3.0) if f.instance == name]
        if not found:
            found = [f for f in mdns.browse(("_ipp._tcp",), 3.0) if f.instance == name]
        if mdns.refused and os.getuid():             # root needs nobody's permission
            assert not found and a.state()["trouble"]
            pytest.skip("macOS does not let this program use the local network")
        assert found and found[0].port == a.port and "SRGB24" in found[0].txt["urf"]
        assert found[0].txt["rp"] == "ipp/print/" + a.store.all()[0].id
        who, said = system_search(name)
        if who:
            assert "port %d" % a.port in said and "rp=" + found[0].txt["rp"] in said and "SRGB24" in said, said
    finally:
        a.stop()
    evidence("bonjour", who or "this program's own browser", "found, with the AirPrint details", bool(who))


def test_macos_keeps_a_program_off_the_network(app, monkeypatch, capsys):
    class Line:
        """A socket, and what happens to a packet."""
        def __init__(self, problem=0):
            self.problem = problem

        def setsockopt(self, *a):
            pass

        def sendto(self, packet, to):
            if self.problem:
                raise OSError(self.problem, "no")
    send = lambda *lines: mdns._send(b"", ("224.0.0.251", 5353), lines) or mdns.refused
    no_route, full = Line(errno.EHOSTUNREACH), Line(errno.ENOBUFS)
    monkeypatch.setattr(mdns, "refused", False)
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "linux")
        assert not send((no_route, "192.168.1.5"))                      # there it means what it says
        m.setattr(sys, "platform", "darwin")
        assert send((no_route, "192.168.1.5"), (no_route, "10.0.0.5"))
        assert not send((no_route, "192.168.1.5"), (Line(), "10.0.0.5"))      # one way out is enough
        assert not send((full, "192.168.1.5")) and not send((no_route, "0.0.0.0")) and not send()      # another problem, or no network at all
        assert send((Line(errno.EPERM), "192.168.1.5"))
    assert "Local Network" in app.state()["trouble"]
    monkeypatch.setattr(cli, "discover", lambda seconds: [])
    cli.main(["discover"])
    assert "Local Network" in capsys.readouterr().out
    mdns.refused = False
    assert app.state()["trouble"] == ""
    cli.main(["discover"])
    assert "Nothing found" in capsys.readouterr().out


def test_snmp_against_a_real_agent(tmp_path, evidence):
    if not shutil.which("snmpd"):
        pytest.skip("needs net-snmp's snmpd")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp_path / "snmpd.conf"
    conf.write_text("rocommunity public 127.0.0.1\nsysDescr Test Printer 9000\n")
    agent = subprocess.Popen(["snmpd", "-f", "-Lo", "-C", "-c", str(conf), "-p", str(tmp_path / "pid"),
                              "udp:127.0.0.1:%d" % port], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        got, end = {}, time.time() + 10
        while not got and time.time() < end:
            got = snmp.get("127.0.0.1", [snmp.SYS_DESCR], 1.0, port)
        assert got[snmp.SYS_DESCR] == b"Test Printer 9000"
    finally:
        agent.terminate()
        agent.wait(10)
    evidence("snmp", "net-snmp's snmpd", "answer read correctly", True)


def test_every_language_has_what_the_page_shows():
    for x in langs.everything():
        assert x.id and x.title and x.group and x.examples, x.id
        assert all(isinstance(v, str) and v for v in x.options.values())


def test_offline_printer_can_still_be_added_with_a_language(app):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    uri = "ipp://127.0.0.1:%d/ipp/print" % port
    with pytest.raises(PrintglotError):
        app.add(uri, "Off")
    assert app.add(uri, "Off", "urf").language == "urf"


def test_store_survives_damage(tmp_path):
    s = Store(str(tmp_path))
    s.put(Printer("a", "A", "file:///tmp/", "pcl5"))
    (tmp_path / "printers.json").write_text("{ half")
    assert [p.id for p in s.all()] == ["a"]                       # a running copy keeps going
    with pytest.raises(PrintglotError):
        Store(str(tmp_path))                                      # a new one explains


def test_capabilities_of_our_own_printer(app, tmp_path):
    p, _ = folder_printer(app, tmp_path, "pcl5", duplex=True)
    caps = capabilities(IppClient("ipp://127.0.0.1:%d/ipp/print/%s" % (app.port, p.id)).attributes())
    assert "image/urf" in caps["formats"] and "image/pwg-raster" in caps["formats"] and "DM1" in caps["urf"]
    assert identify("ipp://127.0.0.1:%d/ipp/print/%s" % (app.port, p.id))["duplex"] is True
