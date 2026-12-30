"""Checks that need a prepared test bench.  Each is skipped where its tools are missing.

  CUPS      a running cupsd and the right to add queues (run as root)
  Samba     SMB_PRINTER=smb://127.0.0.1/name  and  SMB_OUTPUT=file that the share's print command writes
  Windows   WINDOWS_BENCH=1 on a Windows PC where the tests may add printers (run as administrator)
  Wine      WINE_PYTHON="command that starts a Windows Python with numpy, pillow, pypdfium2 and this program"
            WINE_PREFIX=folder of the Wine installation
"""
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time

import numpy as np
import pytest
from PIL import Image

import truth
from printglot.app import App
from printglot.config import Printer
from printglot.discovery import identify
from printglot.errors import Unreachable
from printglot.intake import start_lpd, start_raw
from printglot.media import lookup
from printglot.page import JobOptions
from printglot.pipeline import print_file, translate
from printglot.render import PDF, Document, Target


def listener():
    """Collects one job from a print queue."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(2)
    box = {}

    def run():
        try:
            k, _ = s.accept()
        except OSError:
            return
        out = b""
        with k:
            k.settimeout(60)
            while True:
                b = k.recv(65536)
                if not b:
                    break
                out += b
        box["data"] = out
        s.close()
    box["thread"] = threading.Thread(target=run, daemon=True)
    box["thread"].start()
    return s.getsockname()[1], box


@pytest.fixture
def cups_queue():
    if not shutil.which("lpadmin") or b"is running" not in subprocess.run(["lpstat", "-r"], capture_output=True).stdout:
        pytest.skip("needs a running CUPS")
    made = []

    def make(model):
        port, box = listener()
        name = "pgtest%d" % port
        r = subprocess.run(["lpadmin", "-p", name, "-E", "-v", "socket://127.0.0.1:%d" % port, "-m", model],
                           capture_output=True)
        if r.returncode:
            pytest.skip("cannot add a CUPS queue here")
        made.append(name)
        return name, box
    yield make
    for n in made:
        subprocess.run(["lpadmin", "-x", n], capture_output=True)


def pcl5(sample):
    return b"".join(translate(Printer("x", "x", "file:///", "pcl5"), sample, PDF, JobOptions(title="Bench")))


def likeness(sample, pages, n=0):
    with Document(sample) as d:
        want = [p.image for p in d.pages(Target(100, 100, "L", lookup("letter")), JobOptions())][n]
    a, b = (np.asarray(im.convert("L").resize((170, 220), Image.BOX), float).ravel() for im in (pages[n], want))
    return np.corrcoef(a, b)[0, 1]


GENERIC = "drv:///sample.drv/generic.ppd"


def test_raw_through_a_system_queue(sample, evidence, cups_queue):
    name, box = cups_queue("raw")
    print_file(Printer("q", "q", "queue://" + name, "pcl5"), sample, JobOptions(title="Bench"))
    box["thread"].join(60)
    assert box["data"] == pcl5(sample)
    evidence("connection:queue", "a CUPS raw queue", "printer data arrived unchanged", True)


def test_through_an_installed_driver(sample, evidence, cups_queue):
    name, box = cups_queue(GENERIC)
    print_file(Printer("q", "q", "queue://" + name, "system"), sample, JobOptions(title="Bench"))
    box["thread"].join(60)
    pages = truth.ghost(truth.GS, box["data"], 100)
    assert len(pages) == 2 and likeness(sample, pages) > 0.98 and likeness(sample, pages, 1) > 0.9
    evidence("system", "CUPS with its generic PostScript driver", "both pages match the document", True)


@pytest.mark.skipif("SMB_PRINTER" not in os.environ, reason="set SMB_PRINTER and SMB_OUTPUT")
def test_windows_share(sample, evidence):
    out = os.environ["SMB_OUTPUT"]
    if os.path.exists(out):
        os.unlink(out)
    print_file(Printer("s", "s", os.environ["SMB_PRINTER"], "pcl5"), sample, JobOptions(title="Bench"))
    want, end = pcl5(sample), time.time() + 15
    while time.time() < end and not (os.path.exists(out) and os.path.getsize(out) == len(want)):
        time.sleep(0.1)
    with open(out, "rb") as f:
        assert f.read() == want
    evidence("connection:smb", "a Samba print share", "printer data arrived unchanged", True)


# ---------------------------------------------------------------- CUPS's own programs at the other end

BACKENDS = "/usr/lib/cups/backend"
CUPS_LPD = "/usr/lib/cups/daemon/cups-lpd"


@pytest.fixture
def app(tmp_path):
    a = App(str(tmp_path / "home"), 0, announce=False).start()
    yield a
    a.stop()


@pytest.mark.skipif(not os.access(BACKENDS + "/lpd", os.X_OK), reason="needs CUPS and root")
@pytest.mark.parametrize("way", ["lpd", "socket"])
def test_cups_sends_to_our_old_style_ports(app, tmp_path, sample, evidence, way):
    p = app.add((tmp_path / "out").as_uri() + "/", "Old", "pcl5", id="old")
    server = start_lpd(app, "127.0.0.1", 0) if way == "lpd" else start_raw(app, "127.0.0.1", 0, "old")
    try:
        uri = "%s://127.0.0.1:%d%s" % (way, server.server_address[1], "/old" if way == "lpd" else "")
        r = subprocess.run([os.path.join(BACKENDS, way), "7", "max", "Quarterly", "1", "", sample],
                           env=dict(os.environ, DEVICE_URI=uri), capture_output=True, timeout=120)
        assert r.returncode == 0, r.stderr[-800:]
        end = time.time() + 60
        while time.time() < end and not (app.spooler.jobs(p.id) and app.spooler.jobs(p.id)[0].done):
            time.sleep(0.05)
        j = app.spooler.jobs(p.id)[0]
        assert j.state == 9 and j.pages_done == 2, j.message
    finally:
        server.shutdown()
        server.server_close()
    evidence("intake:" + way, "CUPS's %s backend" % way, "document received and printed", True)


@pytest.mark.skipif(not os.path.exists(CUPS_LPD), reason="needs cups-lpd")
def test_our_lpd_against_cups(sample, evidence, cups_queue):
    name, box = cups_queue("raw")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)

    def serve():                                     # what inetd or systemd would do for cups-lpd
        k, _ = s.accept()
        with k:
            subprocess.run([CUPS_LPD], stdin=k.fileno(), stdout=k.fileno(), stderr=subprocess.DEVNULL, timeout=60)
    threading.Thread(target=serve, daemon=True).start()
    print_file(Printer("q", "q", "lpd://127.0.0.1:%d/%s" % (s.getsockname()[1], name), "pcl5"), sample, JobOptions(title="Bench"))
    box["thread"].join(60)
    s.close()
    assert box["data"] == pcl5(sample)
    evidence("connection:lpd", "CUPS's LPD server (cups-lpd)", "printer data arrived unchanged", True)


@pytest.mark.skipif(not shutil.which("ippeveprinter"), reason="needs the CUPS ippeveprinter")
def test_secure_ipp_and_a_changed_certificate(app, tmp_path, sample, evidence):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ)
    if "NO_IPV6_SHIM" in env:
        env["LD_PRELOAD"] = env["NO_IPV6_SHIM"]
    uri = "ipps://localhost:%d/ipp/print" % port

    def printer(keys):
        (tmp_path / keys).mkdir()
        return subprocess.Popen(["ippeveprinter", "-d", str(tmp_path / (keys + "-spool")), "-K", str(tmp_path / keys), "-p", str(port),
                                 "-n", "localhost", "-M", "Test", "-m", "Secure", "-f", "image/pwg-raster", "-s", "60,60",
                                 "-r", "off", "Secure %d" % port], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def ready(sim, act):
        end = time.time() + 15
        while True:
            try:
                return act()
            except Unreachable:
                if time.time() > end or sim.poll() is not None:
                    pytest.skip("ippeveprinter does not start here")
                time.sleep(0.2)
    (tmp_path / "one-spool").mkdir()
    (tmp_path / "two-spool").mkdir()
    sim = printer("one")
    try:
        p = ready(sim, lambda: app.add(uri, "Secure"))
        assert len(p.caps["certificate"]) == 64
        j = app.spooler.wait(app.spooler.submit_file(p, sample, JobOptions()), 90)
        assert j.state == 9, j.message
    finally:
        sim.terminate()
        sim.wait(10)
    sim = printer("two")                             # same address, another certificate
    try:
        ready(sim, lambda: identify(uri))
        j = app.spooler.wait(app.spooler.submit_file(p, sample, JobOptions()), 90)
        assert j.state == 8 and "different security certificate" in j.message
    finally:
        sim.terminate()
        sim.wait(10)
    evidence("connection:ipps", "CUPS ippeveprinter over TLS", "job accepted; refused after the certificate changed", True)


# ---------------------------------------------------------------- Windows itself

@pytest.fixture
def windows_queue(tmp_path):
    """Makes printers that have a driver of Windows and write what they get to a file."""
    if sys.platform != "win32" or "WINDOWS_BENCH" not in os.environ:
        pytest.skip("set WINDOWS_BENCH on a Windows PC where tests may add printers")
    made = []

    def run(script, name, driver, out):
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference = 'Stop'; " + script],
                           env=dict(os.environ, BENCH_NAME=name, BENCH_DRIVER=driver, BENCH_OUT=out), capture_output=True, timeout=300)
        assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")

    def make(driver, ending):
        out = str(tmp_path / ("out" + ending))
        made.append(("pgtest%d" % os.getpid(), driver, out))
        run("Add-PrinterDriver -Name $env:BENCH_DRIVER; Add-PrinterPort -Name $env:BENCH_OUT; "
            "Add-Printer -Name $env:BENCH_NAME -DriverName $env:BENCH_DRIVER -PortName $env:BENCH_OUT", *made[-1])
        return made[-1][0], out
    yield make
    for m in made:                                   # Remove-PrinterPort takes no name with a \ in it, so the port goes from the list
        run("Remove-Printer -Name $env:BENCH_NAME; Remove-ItemProperty -ErrorAction SilentlyContinue "
            "-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Ports' -Name $env:BENCH_OUT", *m)


def whole(path, ready):
    """The file, once Windows has finished writing it."""
    end = time.time() + 60
    while True:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:                                  # not there yet, or still being written
            data = b""
        if ready(data) or time.time() > end:
            return data
        time.sleep(0.2)


ITSELF = "Windows itself, through a printer that writes to a file"


def test_raw_through_windows(sample, evidence, windows_queue):
    name, out = windows_queue("Generic / Text Only", ".prn")
    print_file(Printer("q", "q", "queue://" + name, "pcl5"), sample, JobOptions(title="Bench"))
    want = pcl5(sample)
    assert whole(out, lambda data: len(data) >= len(want)) == want
    evidence("windows:raw-queue", ITSELF, "printer data arrived unchanged through winspool", True)


def test_through_a_windows_driver(sample, evidence, windows_queue):
    name, out = windows_queue("Microsoft Print To PDF", ".pdf")
    print_file(Printer("q", "q", "queue://" + name, "system"), sample, JobOptions(title="Bench"))
    assert whole(out, lambda data: data.rstrip().endswith(b"%%EOF"))
    with Document(out) as d:
        pages = [p.image for p in d.pages(Target(100, 100, "L", lookup("letter")), JobOptions())]
    assert len(pages) == 2 and likeness(sample, pages) > 0.98 and likeness(sample, pages, 1) > 0.9
    evidence("windows:driver", ITSELF, "both pages drawn through GDI match the document", True)


# ---------------------------------------------------------------- the Windows code, on a Windows Python under Wine

wine = pytest.mark.skipif("WINE_PYTHON" not in os.environ, reason="set WINE_PYTHON and WINE_PREFIX")
HOW = "Windows Python under Wine, not Windows itself"


def windows(code, timeout=200):
    r = subprocess.run(shlex.split(os.environ["WINE_PYTHON"]) + ["-c", code], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    text = r.stdout.decode("utf-8", "replace")
    assert "FINISHED" in text, text[-2000:]
    return text


def far(path):
    return "Z:" + os.path.abspath(path).replace("/", "\\")


PRINT = """
from printglot.config import Printer
from printglot.page import JobOptions
from printglot.pipeline import print_file
print_file(Printer('q', 'q', 'queue://%s', '%s'), r'%s', JobOptions(title='Bench', sides='%s'))
print('FINISHED')
"""


@wine
def test_windows_raw_queue(sample, evidence, cups_queue):
    name, box = cups_queue("raw")
    windows(PRINT % (name, "pcl5", far(sample), "one-sided"))
    box["thread"].join(60)
    assert box["data"] == pcl5(sample)
    evidence("windows:raw-queue", HOW, "printer data arrived unchanged through winspool", True)


@wine
def test_windows_driver(sample, evidence, cups_queue):
    name, box = cups_queue(GENERIC)
    windows(PRINT % (name, "system", far(sample), "one-sided"))
    box["thread"].join(60)
    pages = truth.ghost(truth.GS, box["data"], 100)
    assert len(pages) == 2 and likeness(sample, pages) > 0.98 and likeness(sample, pages, 1) > 0.9
    evidence("windows:driver", HOW, "both pages drawn through GDI match the document", True)


@wine
def test_windows_com_and_lpt(tmp_path, evidence):
    ports = os.path.join(os.environ["WINE_PREFIX"], "dosdevices")
    master, slave = os.openpty()
    box = bytearray()

    def drain():
        while True:
            try:
                box.extend(os.read(master, 4096))
            except OSError:
                return
    threading.Thread(target=drain, daemon=True).start()
    lpt = tmp_path / "lpt"
    lpt.write_bytes(b"")
    links = {"com9": os.ttyname(slave), "lpt9": str(lpt)}
    try:
        for k, v in links.items():
            if os.path.lexists(os.path.join(ports, k)):
                os.unlink(os.path.join(ports, k))
            os.symlink(v, os.path.join(ports, k))
        windows("from printglot.transports import open_transport, Sending\nd = bytes(range(256)) * 40\n"
                "open_transport('serial://COM9?baud=9600&bits=8&parity=n&stop=1&flow=none').send([d], Sending())\n"
                "open_transport('parallel://LPT9').send([d], Sending())\nprint('FINISHED')")
        end = time.time() + 10
        while len(box) < 10240 and time.time() < end:
            time.sleep(0.05)
        assert bytes(box) == lpt.read_bytes() == bytes(range(256)) * 40
    finally:
        for k in links:
            os.unlink(os.path.join(ports, k))
        os.close(slave)
        os.close(master)
    evidence("windows:com-lpt", HOW, "all 256 byte values passed unchanged through COM and LPT", True)


@wine
def test_windows_com_listens(evidence):
    """A label maker on a USB cable is a COM port, and it takes the next message only after it has answered the last."""
    ports = os.path.join(os.environ["WINE_PREFIX"], "dosdevices")
    master, slave = os.openpty()
    heard = []

    def label_maker():
        while True:
            try:
                got = os.read(master, 4096)
            except OSError:
                return
            heard.append(got)
            time.sleep(0.2)
            os.write(master, b"answer %d;" % len(heard))
    threading.Thread(target=label_maker, daemon=True).start()
    link = os.path.join(ports, "com8")
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(os.ttyname(slave), link)
    try:
        windows("from printglot.transports import open_transport, Sending\nfrom printglot.talk import Step\nfrom printglot.errors import PrintglotError\n"
                "com = open_transport('serial://COM8?baud=115200&flow=none')\n"
                "com.send([Step(b'message %d' % n, wait=lambda said, n=n: b'answer %d;' % n in said, timeout=20, need=True) for n in (1, 2, 3)], Sending())\n"
                "try:\n    com.send([Step(b'more', wait=lambda said: b'never' in said, timeout=1, need=True)], Sending())\n"
                "except PrintglotError as e:\n    print('FINISHED')")
    finally:
        os.unlink(link)
        os.close(slave)
        os.close(master)
    assert heard == [b"message 1", b"message 2", b"message 3", b"more"]
    evidence("windows:com-lpt", HOW, "a conversation over a COM port, one message for each answer", True)


QUIET = """
import os, socket, subprocess, sys, time
from printglot.config import Printer
from printglot.page import JobOptions
from printglot.pipeline import print_file
folder, port = r'%s', %d
env = dict(os.environ, PRINTGLOT_HOME=folder)
subprocess.run([sys.executable, '-m', 'printglot', 'add', 'Quiet', 'file:///' + folder.replace(os.sep, '/') + '/out.pcl',
                '--language', 'pcl5'], env=env, check=True)
service = subprocess.Popen([os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'), '-m', 'printglot', 'serve',
                            '--port', str(port)], env=env, creationflags=8, close_fds=True)    # 8: without a console
try:
    end = time.time() + 60
    while time.time() < end:
        try:
            socket.create_connection(('127.0.0.1', port), 2).close()
            break
        except OSError:
            time.sleep(0.2)
    print_file(Printer('v', 'v', 'ipp://localhost:%%d/ipp/print/quiet' %% port, 'pdf'), r'%s', JobOptions(title='Bench'))
finally:
    service.kill()
    service.wait(20)
print('FINISHED')
"""


@wine
def test_windows_service_without_a_console(sample, tmp_path, evidence):
    """The way it runs after installation: from a shortcut, with nowhere to print messages."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    windows(QUIET % (far(tmp_path), port, far(sample)))
    pages = truth.ghost(truth.GPCL, (tmp_path / "out.pcl").read_bytes(), 100)
    assert len(pages) == 2 and likeness(sample, pages) > 0.98 and likeness(sample, pages, 1) > 0.9
    evidence("windows:no-console", HOW, "started like the installed shortcut, and both pages of a job match", True)


@wine
def test_service_suite_on_windows_python(evidence):
    here = os.path.dirname(os.path.abspath(__file__))
    base = os.path.join(os.environ["WINE_PREFIX"], "drive_c", "pgtests")
    shutil.rmtree(base, ignore_errors=True)
    r = subprocess.run(shlex.split(os.environ["WINE_PYTHON"]) + ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp",
                                                               "C:\\pgtests", far(os.path.join(here, "test_service.py"))],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
    last = r.stdout.decode("utf-8", "replace").strip().splitlines()[-1]
    assert " passed" in last and "failed" not in last and "error" not in last, r.stdout.decode("utf-8", "replace")[-3000:]
    evidence("windows:service", HOW, last.split(" in ")[0], True)
