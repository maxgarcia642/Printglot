"""HP lasers that forget their firmware: the file, its envelope, and when it is sent."""
import gzip
import json
import os
import shutil
import struct
import subprocess

import numpy as np
import pytest

from printglot import cli, doctor, firmware, pipeline
from printglot.config import Printer
from printglot.errors import Canceled, PrintglotError, SendFailed, Unreachable
from printglot.page import JobOptions
from printglot.transports import Sending

PROGRAM = b"\x7fELF" + bytes(range(256)) * 40
ASLEEP = {"MFG": "Hewlett-Packard", "MDL": "HP LaserJet 1020", "CMD": "ACL"}
AWAKE = dict(ASLEEP, FWVER="20050309")


@pytest.fixture
def hp_file(tmp_path):
    path = tmp_path / "sihp1020.img"
    path.write_bytes(PROGRAM)
    return str(path)


def test_the_envelope_holds_the_program_and_adds_up(hp_file):
    data = firmware.read(hp_file)
    assert data[:2] == b"\xbe\xef" and struct.unpack(">I", data[10:14])[0] == len(PROGRAM) + 16
    assert data[17:19] == b"\xc0\xde" and data[29:-4] == PROGRAM and data[-4:-2] == b"\xff\xff"
    total = int(np.frombuffer(data[17:-4] + data[-2:], "<u2").sum(dtype=np.uint64))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    assert total == 0xFFFF                               # what a checksum of this kind comes to


@pytest.mark.skipif(not shutil.which("arm2hpdl"), reason="foo2zjs is not installed")
def test_the_same_envelope_as_foo2zjs(tmp_path):
    for data in (PROGRAM, b"\x7fELF" + b"\xff" * 300000, b"20" + PROGRAM):
        path = tmp_path / "x.img"
        path.write_bytes(data)
        assert firmware.read(str(path)) == subprocess.run(["arm2hpdl", str(path)], stdout=subprocess.PIPE, check=True).stdout


def test_files_that_are_ready_are_left_alone(tmp_path):
    for data in (b"\xbe\xefABCDEFGH" + bytes(50), b"\x1b%-12345X@PJL ENTER LANGUAGE=ACL\r\n" + bytes(50)):
        (tmp_path / "a.dl").write_bytes(data)
        (tmp_path / "a.fw.gz").write_bytes(gzip.compress(data))          # as HPLIP keeps them
        assert firmware.read(str(tmp_path / "a.dl")) == firmware.read(str(tmp_path / "a.fw.gz")) == data


def test_other_files_are_refused(tmp_path):
    for data in (b"", b"%PDF-1.4", b"\x1f\x8b broken", gzip.compress(b"root:x:0:0")):
        (tmp_path / "x").write_bytes(data)
        with pytest.raises(PrintglotError):
            firmware.read(str(tmp_path / "x"))
    with pytest.raises(PrintglotError, match="cannot be read"):
        firmware.read(str(tmp_path / "missing.dl"))


class Cable:
    """A LaserJet 1020 on USB.  It needs its firmware, then a moment, and then it prints."""
    takes_ticket = False

    def __init__(self, awake=False, moment=2, takes=True):
        self.awake, self.moment, self.takes, self.got = awake, moment, takes, []

    def device_id(self):
        if self.awake or not self.got or not self.takes:
            return AWAKE if self.awake else ASLEEP
        self.moment -= 1
        self.awake = self.moment <= 0
        return AWAKE if self.awake else None             # gone from the bus while it starts

    def send(self, chunks, ctx):
        self.got.append(b"".join(chunks))


@pytest.fixture
def quick(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(firmware.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(firmware.time, "monotonic", lambda: now[0])
    return now


def laserjet(path):
    return Printer(id="hp", name="Old HP", uri="usb://HP/1020", language="zjs", options={"model": "1020", "firmware": path} if path else {})


def test_it_is_sent_once_and_only_when_missing(hp_file, quick, monkeypatch, sample):
    link = Cable()
    monkeypatch.setattr(pipeline, "open_transport", lambda uri: link)
    said = []
    ctx = Sending(report=said.append)
    one = JobOptions(page_ranges=[(1, 1)])
    pipeline.print_file(laserjet(hp_file), sample, one, "application/pdf", ctx)
    assert link.got[0] == firmware.read(hp_file) and b"JZJZ" in link.got[1] and len(link.got) == 2
    assert "firmware" in said[0] and said[-1] == ""
    pipeline.print_file(laserjet(hp_file), sample, one, "application/pdf", Sending())
    assert len(link.got) == 3 and b"JZJZ" in link.got[2]


def test_when_there_is_nothing_to_do(hp_file, quick):
    for link, path in ((Cable(), None), (Cable(awake=True), hp_file)):
        firmware.wake(laserjet(path), link, Sending())
        assert link.got == []
    silent = Cable()
    silent.device_id = lambda: None                      # a connection that cannot be asked
    firmware.wake(laserjet(hp_file), silent, Sending())
    assert silent.got == []


def test_trouble_with_it_can_be_tried_again(hp_file, quick):
    with pytest.raises(Unreachable, match="exactly this model"):
        firmware.wake(laserjet(hp_file), Cable(takes=False), Sending())
    assert 40 < quick[0] < 60

    def broken(chunks, ctx):
        raise SendFailed("The printer was disconnected.")
    link = Cable()
    link.send = broken
    with pytest.raises(Unreachable, match="did not take its firmware"):
        firmware.wake(laserjet(hp_file), link, Sending())
    ctx = Sending()
    ctx.cancel.set()
    with pytest.raises(Canceled):
        firmware.wake(laserjet(hp_file), Cable(), ctx)


def test_the_command_line_keeps_the_whole_path(tmp_path, hp_file, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    out = (tmp_path / "out").as_uri() + "/"
    home = ["--home", str(tmp_path / "home")]
    assert cli.main(home + ["add", "HP", out, "--language", "zjs", "--option", "model=1020", "--option", "firmware=sihp1020.img"]) == 0
    assert cli.main(home + ["list", "--json"]) == 0
    said = capsys.readouterr().out
    assert json.loads(said[said.index("["):])[0]["options"] == {"model": "1020", "firmware": hp_file}
    (tmp_path / "notes.txt").write_text("hello")
    assert cli.main(home + ["set", "hp", "--option", "firmware=notes.txt"]) == 1
    assert "not a firmware file" in capsys.readouterr().err


def test_the_page_may_keep_it_but_not_choose_it(tmp_path, hp_file):
    from io import BytesIO

    from printglot.app import App
    a = App(str(tmp_path / "home"), 0, announce=False)
    out = (tmp_path / "out").as_uri() + "/"
    a.add(out, "HP", "zjs", options={"model": "1020", "firmware": hp_file})
    a.add(out, "Borrowed", "pcl5", options={"driver": "drv:///x.ppd"})

    def put(pid, options):
        return a.api("PUT", ["printers", pid], {}, BytesIO(json.dumps({"options": options}).encode()))
    assert put("hp", {"model": "1020", "firmware": hp_file, "density": "4"})["options"]["density"] == "4"
    assert put("borrowed", {"driver": "drv:///x.ppd", "econo": "1"})["options"]["driver"] == "drv:///x.ppd"      # was refused before 0.5
    for pid, options in (("hp", {"firmware": "/etc/passwd"}), ("borrowed", {"driver": "/tmp/evil.ppd"}), ("borrowed", {"firmware": hp_file})):
        with pytest.raises(PrintglotError, match="command line"):
            put(pid, options)
    with pytest.raises(PrintglotError, match="command line"):
        a.api("POST", ["printers"], {}, BytesIO(json.dumps({"uri": out, "language": "zjs", "options": {"firmware": hp_file}}).encode()))


@pytest.mark.parametrize("did,path,level,words", [
    (ASLEEP, "", "problem", "--option firmware=FILE"), (ASLEEP, "x.dl", "note", "with the next job"), (AWAKE, "", None, ""),
    (dict(ASLEEP, MDL="HP LaserJet 1022"), "", None, "")])
def test_doctor_knows(monkeypatch, did, path, level, words):
    class Link:
        scheme = "usb"

        def device_id(self):
            return did
    monkeypatch.setattr(doctor, "open_transport", lambda uri: Link())
    said = [(kind, text) for kind, text in doctor.printer(laserjet(path)) if "firmware" in text]
    assert (said and said[0][0]) == (level or []) and words in "".join(t for _, t in said)


def test_paths_in_the_docs_are_the_ones_that_work():
    """docs/printers.md names HP's files, and the message for a wrong file names them too."""
    with open(os.path.join(os.path.dirname(__file__), "..", "docs", "printers.md"), encoding="utf-8") as f:
        text = f.read()
    assert "--option firmware=" in text and "sihp1020.dl" in text and ".fw.gz" in text
