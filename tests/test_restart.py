"""What happens to waiting jobs when the service stops: when asked to, by a crash, or with the whole computer.

Two promises are tested here.  A job that has not left yet prints after the restart.  A job that
may have reached the printer is reported, and never sent a second time by itself.
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict

import pytest

from printglot import pipeline, worker
from printglot.app import App
from printglot.config import Printer
from printglot.errors import SendFailed, Unreachable
from printglot.page import JobOptions
from printglot.spool import MARK, RECORD
from printglot.transports import Sending

WAITS, PRINTS, STOPPED, CANCELED, FAILED, DONE = 3, 5, 6, 7, 8, 9
OURS = {"X-Printglot": "1"}
ENV = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
RAW = b"\x1bE" + b"\x1b*b0W" * 4_000_000 + b"\x1bE"             # PCL that goes to a PCL printer as it is, and takes a while


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Paper:
    """A printer on the network.  It notes every job, and stops reading after `enough` bytes."""

    def __init__(self, port=0, enough=None):
        self.heard, self.enough, self.release = [], enough, threading.Event()
        self.s = socket.socket()
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.s.bind(("127.0.0.1", port))
        self.s.listen(8)
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def jobs(self):
        """All it was sent, but not the question which model it is."""
        return [d for d in self.heard if d and not d.startswith(b"\x1b%-12345X@PJL INFO ID")]

    def _run(self):
        while True:
            try:
                k, _ = self.s.accept()
            except OSError:
                return
            data = bytearray()
            self.heard.append(data)
            with k:
                try:
                    while self.enough is None or len(data) < self.enough:
                        b = k.recv(65536)
                        if not b:
                            break
                        data += b
                    else:
                        self.release.wait(60)
                except OSError:
                    pass

    def close(self):
        self.release.set()
        self.s.close()


@pytest.fixture
def paper():
    made = []

    def make(*a, **kw):
        made.append(Paper(*a, **kw))
        return made[-1]
    yield make
    for p in made:
        p.close()


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Start the service on one and the same home, as often as needed."""
    monkeypatch.setattr("printglot.spool.Spooler.WAITS", (0.3,))
    running = []

    def begin(**kw):
        running.append(App(str(tmp_path / "home"), 0, announce=False).start(**kw))
        return running[-1]
    yield begin
    for a in running:
        a.stop()


def until(what, seconds=40.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.05)
    return False


def put(tmp_path, name, body):
    (tmp_path / name).write_bytes(body)
    return str(tmp_path / name)


def lying(app_or_home):
    home = app_or_home if isinstance(app_or_home, str) else app_or_home.store.folder
    return sorted(os.listdir(os.path.join(home, "spool", "waiting")))


def answered(app, job):
    return until(lambda: job.state == STOPPED and "Trying again" in job.message)


# ---------------------------------------------------------------- stopping when asked to

def test_waiting_jobs_print_after_a_restart(start, paper, tmp_path):
    port, a = free_port(), start()
    p = a.add("socket://127.0.0.1:%d" % port, "Office", "text")
    jobs = [a.spooler.submit_file(p, put(tmp_path, n + ".txt", b"this is the %s job\n" % n.encode()), o) for n, o in (
        ("first", JobOptions(title="B\u00fccher", user="ann")),
        ("second", JobOptions(title="two", copies=2, media="iso_a4_210x297mm", page_ranges=[(1, 1), (3, 9)])),
        ("third", JobOptions(title="three")))]
    jobs[2].key = "not-yet-written"
    assert answered(a, jobs[0])
    a.stop()
    assert [n.endswith(RECORD) for n in lying(a)] == [False, True] * 3                  # three documents, three records, no marks
    office = paper(port)
    b = start()
    again = [b.spooler.get(j.id) for j in jobs]
    assert [j.options for j in again] == [j.options for j in jobs] and [j.created for j in again] == [j.created for j in jobs]
    for j in again:
        assert b.spooler.wait(j, 60).state == DONE, j.message
    assert until(lambda: len(office.jobs) == 3)
    assert [w in bytes(d) for w, d in zip((b"first", b"second", b"third"), office.jobs)] == [True] * 3
    new = b.spooler.submit_file(p, put(tmp_path, "x.txt", b"a new one\n"), JobOptions())
    assert new.id == jobs[-1].id + 1                                                    # numbers go on: other computers know jobs by them
    assert b.spooler.wait(new, 60).state == DONE and lying(b) == []
    b.stop()
    c = start()
    assert c.spooler.jobs() == [] and lying(c) == [] and len(office.jobs) == 4          # what is done stays done


def test_what_is_canceled_or_done_does_not_come_back(start, paper, tmp_path):
    a = start()
    off = a.add("socket://127.0.0.1:%d" % free_port(), "Off", "text")
    on = a.add("socket://127.0.0.1:%d" % paper().port, "On", "text")
    doc = put(tmp_path, "x.txt", b"hello\n")
    trying, waiting, fine = (a.spooler.submit_file(p, doc, JobOptions()) for p in (off, off, on))
    assert answered(a, trying) and a.spooler.wait(fine, 60).state == DONE
    for j in (waiting, trying):
        a.spooler.cancel(j)
        assert a.spooler.wait(j, 20).state == CANCELED
    assert lying(a) == []
    a.stop()
    assert start().spooler.jobs() == []


def test_stopping_in_the_middle_of_a_job(start, paper, tmp_path):
    a, slow = start(), paper(enough=100000)
    p = a.add("socket://127.0.0.1:%d" % slow.port, "Slow", "pcl5")
    cut = a.spooler.submit_file(p, put(tmp_path, "big.pcl", RAW), JobOptions(title="big"))
    behind = a.spooler.submit_file(p, put(tmp_path, "small.txt", b"hello\n"), JobOptions(title="small"))
    assert until(lambda: cut.sending.sent > 0)
    begin = time.monotonic()
    a.stop()
    assert time.monotonic() - begin < 9
    assert sum(n.endswith(MARK) for n in lying(a)) == 1
    slow.enough = None
    slow.release.set()
    b = start()
    cut, behind = b.spooler.get(cut.id), b.spooler.get(behind.id)
    assert cut.state == FAILED and "It was not sent again" in cut.message
    assert b.spooler.wait(behind, 60).state == DONE
    assert until(lambda: len(slow.jobs) == 2) and len(slow.jobs[1]) < 100000 and lying(b) == []


# ---------------------------------------------------------------- crashes

class Service:
    """The service in a process of its own, so that it can be killed."""

    def __init__(self, home):
        self.port = free_port()
        self.p = subprocess.Popen([sys.executable, "-m", "printglot", "--home", home, "serve", "--port", str(self.port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=ENV)
        assert until(lambda: self.ask("GET", "/api/state") is not None)

    def ask(self, method, path, body=None):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            h.request(method, path, body, OURS)
            return json.loads(h.getresponse().read())
        except OSError:
            return None
        finally:
            h.close()

    def job(self, number):
        return next(j for j in self.ask("GET", "/api/state")["jobs"] if j["id"] == number)

    def crash(self):
        self.p.kill()
        self.p.wait()


@pytest.fixture
def service(tmp_path):
    made = []

    def make():
        made.append(Service(str(tmp_path / "home")))
        return made[-1]
    yield make
    for s in made:
        s.crash()


def test_a_crash_while_the_printer_is_off(service, start, paper, tmp_path):
    port, s = free_port(), service()
    s.ask("POST", "/api/printers", json.dumps({"uri": "socket://127.0.0.1:%d" % port, "name": "Office", "language": "text"}))
    sent = s.ask("POST", "/api/print/office?name=letter.txt&copies=1", b"dear reader\n")
    assert until(lambda: "Trying again" in s.job(sent["id"])["message"])
    s.crash()
    office = paper(port)
    a = start()
    j = a.spooler.get(sent["id"])
    assert a.spooler.wait(j, 60).state == DONE and j.options.title == sent["title"]
    assert a.spooler.submit_file(a.store.need("office"), put(tmp_path, "y.txt", b"y\n"), JobOptions()).id > j.id
    assert until(lambda: len(office.jobs) == 2) and b"dear reader" in bytes(office.jobs[0]) and b"dear" not in bytes(office.jobs[1])


def test_a_crash_in_the_middle_of_a_job(service, start, paper):
    slow, s = paper(enough=100000), service()
    s.ask("POST", "/api/printers", json.dumps({"uri": "socket://127.0.0.1:%d" % slow.port, "name": "Slow", "language": "pcl5"}))
    sent = s.ask("POST", "/api/print/slow?name=big.pcl", RAW)
    assert until(lambda: s.job(sent["id"])["sent"] > 0)
    s.crash()
    a = start()
    j = a.spooler.get(sent["id"])
    assert j.state == FAILED and "It was not sent again" in j.message
    assert until(lambda: lying(a) == [])                                                # Windows waits for the old process to let go
    slow.enough = None
    slow.release.set()
    time.sleep(2)
    assert len(slow.jobs) == 1                                                          # and the process left over from before has ended


def order(tmp_path, uri, **more):
    doc = put(tmp_path, "job", b"hello\n")
    return dict({"printer": asdict(Printer("p", "P", uri, "text")), "options": asdict(JobOptions()), "path": doc, "format": None,
                 "stop": doc + ".stop", "parent": os.getpid(), "mark": doc + MARK}, **more)


def draw(what):
    out = subprocess.run([sys.executable, "-m", "printglot.worker"], input=json.dumps(what).encode(), stdout=subprocess.PIPE,
                         timeout=60, env=ENV)
    said = [json.loads(line) for line in out.stdout.splitlines()]
    return next(x for x in said if "result" in x)


def test_only_one_process_can_send_a_job(paper, tmp_path):
    """After a crash an old drawing process can still be at work while the new service already prints the same job."""
    office = paper()
    uri = "socket://127.0.0.1:%d" % office.port
    first = draw(order(tmp_path, uri))
    assert first["result"] == "ok" and os.path.exists(tmp_path / ("job" + MARK))
    second = draw(order(tmp_path, uri))
    assert second["result"] == "SendFailed" and not second["sent"]
    os.unlink(tmp_path / ("job" + MARK))
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    orphan = draw(order(tmp_path, uri, parent=ended.pid))
    assert orphan["result"] == "Canceled" and not os.path.exists(tmp_path / ("job" + MARK))
    assert until(lambda: office.jobs) and len(office.jobs) == 1


def test_a_job_the_system_ended_before_it_left_is_tried_again(start, tmp_path, monkeypatch):
    """While a computer shuts down, it ends the drawing process first and the service a moment later."""
    real, children = subprocess.Popen, []
    dies = "import os; os._exit(0x40010004)" if os.name == "nt" else "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"

    def popen(cmd, *a, **kw):
        children.append(cmd)
        return real([sys.executable, "-c", dies] if len(children) == 1 else cmd, *a, **kw)
    a = start()
    p = a.add((tmp_path / "out").as_uri() + "/", "Out", "text")
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    j = a.spooler.submit_file(p, put(tmp_path, "x.txt", b"hello\n"), JobOptions(title="x"))
    assert a.spooler.wait(j, 60).state == DONE and len(children) == 2 and os.listdir(tmp_path / "out") == ["x.prn"]


# ---------------------------------------------------------------- what a restart finds

def test_jobs_that_cannot_go_on_are_reported_or_cleared_away(start, paper, tmp_path):
    a = start()
    p = a.add("socket://127.0.0.1:%d" % free_port(), "Off", "text")
    names = ("good", "sent", "lost", "short", "old", "damaged", "nonsense")
    jobs = {n: a.spooler.submit_file(p, put(tmp_path, n, n.encode() + b"\n"), JobOptions(title=n)) for n in names}
    where = {n: jobs[n].path for n in names}
    assert answered(a, jobs["good"])
    a.stop()
    open(where["sent"] + MARK, "w").close()
    os.unlink(where["lost"])
    with open(where["short"], "wb") as f:
        f.write(b"s")
    with open(where["old"] + RECORD, encoding="utf-8") as f:
        record = json.load(f)
    record["created"] -= 4 * 24 * 3600
    for name, text in (("old", json.dumps(record)), ("damaged", '{"id": 5, "pri'), ("nonsense", '{"id": 5, "options": []}')):
        with open(where[name] + RECORD, "w", encoding="utf-8") as f:
            f.write(text)
    folder = os.path.dirname(where["good"])
    for name in ("job-orphan", "job-orphan.sent", "job-half.json.new"):
        put(tmp_path / "home" / "spool" / "waiting", name, b"left over")
    open(where["good"] + ".stop", "w").close()                                          # a cancel order for a process that is gone
    os.makedirs(os.path.join(folder, "drawn-x"))
    b = start()
    found = {j.options.title: j for j in b.spooler.jobs()}
    assert set(found) == {"good", "sent", "lost", "short", "old"}
    assert "not sent again" in found["sent"].message and "lost" in found["lost"].message and "lost" in found["short"].message
    assert "more than 3 days" in found["old"].message
    assert all(found[n].state == FAILED for n in ("sent", "lost", "short", "old")) and not found["good"].done
    assert [n for n in lying(b) if not n.startswith(os.path.basename(where["good"]))] == []
    assert answered(b, found["good"])                                                   # not canceled by the old order


def test_a_second_service_keeps_its_jobs_to_itself(start, tmp_path):
    a = start()
    p = a.add("socket://127.0.0.1:%d" % free_port(), "Off", "text")
    doc = put(tmp_path, "x.txt", b"hello\n")
    mine = a.spooler.submit_file(p, doc, JobOptions(title="mine"))
    b = start()
    assert b.spooler.jobs() == [] and b.spooler.folder != a.spooler.folder
    theirs = b.spooler.submit_file(p, doc, JobOptions(title="theirs"))
    assert answered(b, theirs)
    b.stop()
    assert not os.path.exists(b.spooler.folder) and os.path.exists(mine.path)
    a.stop()
    assert [j.options.title for j in start().spooler.jobs()] == ["mine"]


def test_a_watched_folder_after_a_restart(start, paper, tmp_path):
    port, drop, a = free_port(), tmp_path / "drop", start()
    a.add("socket://127.0.0.1:%d" % port, "Office", "text")
    a.stop()
    a = start(folder=str(drop))
    put(drop, "letter.txt", b"dear reader\n")
    assert until(lambda: any(answered(a, j) for j in a.spooler.jobs()))
    a.stop()
    assert (drop / "letter.txt").exists()
    office = paper(port)
    b = start(folder=str(drop))
    assert until(lambda: (drop / "printed" / "letter.txt").exists())
    put(drop, "letter.txt", b"another one with the same name\n")
    assert until(lambda: len(os.listdir(drop / "printed")) == 2)
    assert len(office.jobs) == 2 and len(b.spooler.jobs()) == 2                         # each was printed once


# ---------------------------------------------------------------- printers that fetch their jobs

def fetch(app, method, path, body=None, kind="application/json"):
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    h.request(method, "/pickup/" + path, body, {"Content-Type": kind})
    data = h.getresponse().read()
    h.close()
    return data


def star(app, method="POST", more=""):
    data = fetch(app, method, "kitchen-7f3a" + more, b'{"statusCode":"200%20OK"}' if method == "POST" else None)
    return json.loads(data) if method == "POST" else data


def test_a_printer_that_fetches_its_jobs_gets_them_from_the_service(start, tmp_path):
    a = start()
    p = a.add("pickup://kitchen-7f3a", "Kitchen", "png")
    doc = put(tmp_path, "order.txt", b"one soup\n")
    first = a.spooler.submit_file(p, doc, JobOptions(title="soup"))
    assert until(lambda: star(a)["jobReady"])
    a.stop()                                                                            # it was drawn, but nobody has come for it
    b = start()
    first = b.spooler.get(first.id)
    assert until(lambda: star(b)["jobReady"])
    token = star(b)["jobToken"]
    picture = star(b, "GET", "?token=" + token)
    assert picture.startswith(b"\x89PNG") and until(lambda: first.sending.sent == len(picture))
    assert sum(n.endswith(MARK) for n in lying(b)) == 1 and not star(b)["jobReady"]
    star(b, "DELETE", "?code=200%20OK&token=" + token)
    assert b.spooler.wait(first, 20).state == DONE and lying(b) == []
    second = b.spooler.submit_file(p, doc, JobOptions(title="again"))
    assert until(lambda: star(b)["jobReady"]) and star(b, "GET")
    b.stop()                                                                            # this one is with the printer
    c = start()
    assert c.spooler.get(second.id).state == FAILED and not star(c)["jobReady"]


def test_an_epson_printer_fetches_every_copy(start, tmp_path):
    a = start()
    p = a.add("pickup://bar-x", "Bar", "epos")
    j = a.spooler.submit_file(p, put(tmp_path, "order.txt", b"two beers\n"), JobOptions(title="beer", copies=2))
    form, got = "application/x-www-form-urlencoded", []

    def ask():
        page = fetch(a, "POST", "bar-x", b"ConnectionType=GetRequest&ID=bar", form)
        if page:
            got.append(page)
            token = page.split(b"<printjobid>")[1].split(b"<")[0]
            fetch(a, "POST", "bar-x", b"ConnectionType=SetResponse&ResponseFile=%3Cprintjobid%3E" + token
                  + b"%3C%2Fprintjobid%3E%3Cresponse%20success%3D%22true%22%2F%3E", form)
        return j.done
    assert until(ask, 60) and j.state == DONE, j.message
    copies = sum(page.count(b"<cut") for page in got)
    assert got and all(b"<epos-print" in page for page in got) and copies in (0, 2), copies


# ---------------------------------------------------------------- several copies

def test_a_printer_that_goes_off_between_copies_does_not_get_them_all_again():
    class Link:
        sent = 0

        def send(self, chunks, ctx):
            if self.sent == 2:
                raise Unreachable("It is off.")
            ctx.begin()
            ctx.sent += len(b"".join(chunks))
            self.sent += 1
    link = Link()
    with pytest.raises(SendFailed, match="after copy 2 of 5"):
        pipeline._copy_by_copy(link, lambda: [b"page"], Sending(), 5)
    assert link.sent == 2
    with pytest.raises(Unreachable):                                                    # nothing has printed yet, so it may try again
        pipeline._copy_by_copy(link, lambda: [b"page"], Sending(), 5)