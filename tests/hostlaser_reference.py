"""What foo2zjs's programs write for a few small pages, kept as checksums.

foo2zjs is GPL software and not part of Printglot.  With its programs at hand,

    python tests/hostlaser_reference.py DIR          DIR holds foo2zjs, foo2hp, foo2xqx and so on

prints the pages below with them and writes tests/fixtures/foo2zjs.json.  The tests then
check on any computer that Printglot's own encoders write the same bytes.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "fixtures", "foo2zjs.json")
CUT = (96, 100, 96, 100)                                # unprinted dots at every edge, the same for both sides here
ONE, LONG, SHORT = "one-sided", "two-sided-long-edge", "two-sided-short-edge"

# Name: Printglot's language, its options, color, their program, its switches, "turned" when the sheet goes in sideways.
CASES = {
    "zjs 1000": ("zjs", {"model": "1000"}, False, "foo2zjs", "-z0 -p1 -m1 -s7"),
    "zjs 2300": ("zjs", {"model": "2300"}, True, "foo2zjs", "-z0 -p1 -m1 -s7 -c"),
    "zjs 1020": ("zjs", {"model": "1020"}, False, "foo2zjs", "-z1 -P -L0 -p1 -m1 -s7"),
    "zjs p1102": ("zjs", {"model": "p1102"}, False, "foo2zjs", "-z2 -P -L0 -p1 -m1 -s7"),
    "zjs cp1025": ("zjs", {"model": "cp1025"}, True, "foo2zjs", "-z3 -P -L0 -p1 -m1 -s7 -c"),
    "zjs 2600": ("zjs", {"model": "2600"}, True, "foo2hp", "-b1 -p1 -m1 -s7 -c"),
    "zjs 2600 black": ("zjs", {"model": "2600"}, False, "foo2hp", "-b1 -p1 -m1 -s7"),
    "xqx": ("xqx", {}, False, "foo2xqx", "-p1 -m1 -s7"),
    "qpdl 300": ("qpdl", {"model": "300"}, True, "foo2qpdl", "-z0 -p0 -m0 -s1 -c"),
    "qpdl 300 black": ("qpdl", {"model": "300"}, False, "foo2qpdl", "-z0 -p0 -m0 -s1"),
    "qpdl 600": ("qpdl", {"model": "600"}, True, "foo2qpdl", "-z1 -p0 -m0 -s1 -c"),
    "qpdl 310": ("qpdl", {"model": "310"}, True, "foo2qpdl", "-z2 -p0 -m0 -s1 -c"),
    "qpdl 310 black": ("qpdl", {"model": "310"}, False, "foo2qpdl", "-z2 -p0 -m0 -s1"),
    "qpdl 620": ("qpdl", {"model": "620"}, True, "foo2qpdl", "-z3 -p0 -m0 -s1 -c"),
    "hbpl": ("hbpl", {}, True, "foo2hbpl2", "-p4 -m1 -s1 -c"),
    "hbpl black": ("hbpl", {}, False, "foo2hbpl2", "-p4 -m1 -s1"),
    "lavaflow 2530": ("lavaflow", {}, True, "foo2lava", "-z0 -p2 -m0 -s255 -c"),
    "lavaflow 1600": ("lavaflow", {}, True, "foo2lava", "-z2 -p2 -m0 -s255 -c"),
    "lavaflow black": ("lavaflow", {}, False, "foo2lava", "-z0 -p2 -m0 -s255"),
    "lavaflow 2480": ("lavaflow", {"model": "2480"}, True, "foo2lava", "-z1 -pna_letter_8.5x11in -mplain -s255 -c"),
    "hiperc": ("hiperc", {}, True, "foo2hiperc", "-p2 -m0 -s0 -c"),
    "hiperc black": ("hiperc", {}, False, "foo2hiperc", "-p2 -m0 -s0"),
    "hiperc c810": ("hiperc", {"model": "c810"}, True, "foo2hiperc", "-p2 -m0 -s0 -c", "turned"),
    "oakt 1500": ("oakt", {}, True, "foo2oak", "-z0 -b1 -p1 -m1 -s7 -M1 -c"),
    "oakt 1500 black": ("oakt", {}, False, "foo2oak", "-z0 -b1 -p1 -m1 -s7 -M1"),
    "slx": ("slx", {}, True, "foo2slx", "-p6 -m0 -s0 -c"),
    "slx black": ("slx", {}, False, "foo2slx", "-p6 -m0 -s0"),
}
# These have no two-sided unit.  Their programs can still be asked, but Printglot never does.
ONE_SIDED_ONLY = ("zjs 1000", "zjs 1020", "zjs cp1025", "zjs 2600", "zjs 2600 black", "xqx", "hbpl", "hbpl black", "slx", "slx black", "hiperc c810")
MIRRORED = ("oakt 1500", "oakt 1500 black")             # their program mirrors whole bytes, which shifts a page of such a width
ODD = 908, 709                                          # a width that leaves part of a byte, whichever way the page is turned
NAMED = ("foo2qpdl", "foo2hbpl2", "foo2lava", "foo2oak", "foo2hiperc")      # these write the job's and the user's name


def jobs():
    """(case, sides, copies, width, height, pages) of everything that is compared.

    Their programs copy whole bytes, so a printable width that is no multiple of 8 keeps a few
    dots of the unprinted edge.  The last job of each kind has such a width, and white edges.
    """
    for name in CASES:
        # XQX and the 2480 have no copy counter: their programs print one copy whatever they are asked.
        yield name, ONE, 1 if name in ("xqx", "lavaflow 2480") else 2, 904, 704, 2
        if name not in ONE_SIDED_ONLY:
            yield name, LONG, 1, 832, 661, 3
            yield name, SHORT, 1, 832, 661, 3
        if name not in MIRRORED:
            yield name, ONE, 1, *ODD, 1


def picture(width, height, n, color):
    """A small page in pure colors, so that no screening is involved."""
    y, x = np.mgrid[0:height, 0:width]
    a = np.full((height, width, 3), 255, np.uint8)
    a[(x // 3 + y + 40 * n) % 97 < 9] = 0
    paints = ((255, 0, 0), (0, 0, 255), (0, 255, 0), (0, 255, 255), (255, 0, 255), (255, 255, 0)) if color else ((0, 0, 0),) * 6
    for i, paint in enumerate(paints):
        a[(x - 150 - 110 * i) ** 2 + (y - 180 - 50 * ((i + n) % 5)) ** 2 < 45 ** 2] = paint
    size = 60 * 300
    noise = np.frombuffer(hashlib.shake_128(b"page %d" % n).digest(size), np.uint8).reshape(60, 300)
    a[height - 200:height - 140, 200:500] = np.where(noise < 100, 0, 255)[:, :, None]
    if (width, height) == ODD:
        a[:104] = a[-104:] = a[:, :104] = a[:, -104:] = 255
    return a


def inks(a):
    """C, M, Y, K of a page in pure colors: black is black toner, everything else is the other three."""
    dark = a < 128
    black = dark.all(axis=2)
    return [dark[:, :, i] & ~black for i in range(3)] + [black]


def feed(program, a, color, turned):
    """One page the way foo2zjs's programs want it."""
    planes = [np.rot90(p, -1) if turned else p for p in inks(a)]
    high, wide = planes[0].shape
    if program == "foo2oak" and color:
        packed = sum(p.astype(np.uint8) << s for p, s in zip(planes, (3, 2, 1, 0)))
        return (packed[:, ::2] << 4 | packed[:, 1::2]).tobytes(), wide, high
    head = b"P4\n%d %d\n" % (wide, high)
    planes = [np.pad(p, ((0, 0), (0, -wide % 8))) for p in (planes if color else planes[3:])]
    return b"".join(head + np.packbits(p, axis=1).tobytes() for p in planes), wide, high


def reference(folder, name, sides, copies, width, height, count):
    """What their program writes for this job."""
    _, _, color, program, switches, *turned = CASES[name]
    pages = [feed(program, picture(width, height, n, color), color, turned) for n in range(count)]
    _, wide, high = pages[0]
    program_path = shutil.which(program, path=folder) if folder else shutil.which(program)
    command = [program_path, "-r600x600", "-g%dx%d" % (wide, high), "-n%d" % copies, "-d%d" % (1 + (ONE, LONG, SHORT).index(sides)),
               "-u%dx%d" % CUT[:2], "-l%dx%d" % CUT[2:]] + switches.split()
    if program in NAMED:
        command += ["-J", "a job", "-U", "someone"]
    return subprocess.run(command, input=b"".join(p[0] for p in pages), stdout=subprocess.PIPE, check=True, timeout=120).stdout


def clean(data):
    """Without the date and the name of the computer."""
    for pattern, instead in ((rb"JobAttr4=\d+", b"JobAttr4="), (rb"SERVICEDATE=\d+", b"SERVICEDATE="),
                             (rb"(TIMESTAMP=|ReceptionTime=00:00:00 )\"?[\d/]+", rb"\1"), (rb"@PJL JOB OSINFO=\"[^\"]*\"", b"@PJL JOB OSINFO"),
                             # Built for Windows, their programs leave these two lines out, and so does Printglot.
                             (rb"@PJL JOBATTR=\"HOST:[^\"]*\"\r\n|@PJL SET OKIAUXJOBINFO DATA=\"ComputerName=[^\"]*\"\r\n", b""),
                             (rb"(OAKT\x40\0\0\0\x0c\0\0\0).{52}", rb"\1")):
        data = re.sub(pattern, instead, data, flags=re.S)
    return data


def checksum(data):
    return hashlib.sha256(clean(data)).hexdigest()


def key(name, sides, copies, width, *_):
    return "%s, %s, %d, %d dots wide" % (name, sides, copies, width)


if __name__ == "__main__":
    folder = sys.argv[1]
    found = {key(*job): checksum(reference(folder, *job)) for job in jobs()}
    with open(STORE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(found, f, indent=1, sort_keys=True)
        f.write("\n")
    print("%d jobs written to %s" % (len(found), STORE))
