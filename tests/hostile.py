"""Hostile input for every place where Printglot reads bytes it did not write.

Each target below sends damaged, random or ill-typed input to one reader and says which errors
are that reader's proper answer.  Anything else is recorded in `found`.  The tests run every
target briefly (test_hostile_input.py); for a long run:

    python3 tests/hostile.py [target ...] [--n 3000] [--seed 1]
"""
import collections
import io
import os
import random
import shutil
import struct
import sys
import tempfile
import threading
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "src"), HERE]

from printglot import mdns                                   # noqa: E402
from printglot.errors import DocumentError, PrintglotError   # noqa: E402
from printglot.ipp import codec as c                         # noqa: E402

N = 3000                                     # how much of everything; the tests set it lower
found = collections.OrderedDict()


def note(target, exc, data):
    tb = traceback.extract_tb(exc.__traceback__)
    where = next((f for f in reversed(tb) if "/printglot/src/" in f.filename), tb[-1] if tb else None)
    key = (target, type(exc).__name__, os.path.basename(where.filename) if where else "-", where.lineno if where else 0)
    if key not in found:
        found[key] = (str(exc)[:120], data if isinstance(data, (bytes, bytearray)) else repr(data).encode())
        keep = os.environ.get("HOSTILE_CASES")           # a folder to save the offending input in
        if keep:
            os.makedirs(keep, exist_ok=True)
            with open(os.path.join(keep, "%s-%s-%s-%d.bin" % key), "wb") as f:
                f.write(found[key][1][:200000])


def mutate(rnd, data: bytes) -> bytes:
    b = bytearray(data)
    for _ in range(rnd.choice((1, 1, 1, 2, 3, 6))):
        how = rnd.randrange(7)
        if not b:
            b += bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 20)))
            continue
        i = rnd.randrange(len(b))
        if how == 0:
            b[i] = rnd.randrange(256)
        elif how == 1:
            b[i] ^= 1 << rnd.randrange(8)
        elif how == 2:
            del b[i:i + rnd.randrange(1, 9)]
        elif how == 3:
            b[i:i] = bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 9)))
        elif how == 4:
            b[i:i + 1] = rnd.choice((b"\x00", b"\xff", b"\x7f", b"\x80", b"\xff\xff", b"\x00\x00\x00\x00", b"\xff\xff\xff\xff"))
        elif how == 5:
            j = rnd.randrange(len(b))
            b[i:i] = b[j:j + rnd.randrange(1, 40)]
        else:
            del b[i:]
    return bytes(b)


# ---------------------------------------------------------------- IPP messages

def sample_requests():
    from printglot.ipp import server as s
    out = []
    for op in (s.PRINT_JOB, s.VALIDATE_JOB, s.CREATE_JOB, s.SEND_DOCUMENT, s.CANCEL_JOB, s.GET_JOB, s.GET_JOBS, s.GET_PRINTER,
               s.CANCEL_MY_JOBS, s.CLOSE_JOB, s.IDENTIFY):
        m = c.Message(op, 7, (2, 0))
        m.groups.append(c.Group(c.OPERATION, [
            c.charset("attributes-charset", "utf-8"), c.language("attributes-natural-language", "en"),
            c.uri("printer-uri", "ipp://localhost/ipp/print/one"), c.name_("requesting-user-name", "fuzz"),
            c.integer("job-id", 1), c.name_("job-name", "A job"), c.mime("document-format", "application/pdf"),
            c.boolean("last-document", True), c.keyword("requested-attributes", "all", "media-col-database"),
            c.keyword("which-jobs", "all"), c.integer("limit", 10), c.boolean("my-jobs", False),
            c.keyword("compression", "none"), c.boolean("ipp-attribute-fidelity", False), c.integer("job-ids", 1, 2)]))
        m.groups.append(c.Group(c.JOB, [
            c.integer("copies", 2), c.keyword("sides", "one-sided"), c.keyword("media", "iso_a4_210x297mm"),
            c.keyword("print-color-mode", "color"), c.enum("print-quality", 4), c.keyword("print-scaling", "fit"),
            c.enum("orientation-requested", 3), c.rng("page-ranges", (1, 2), (4, 5)),
            c.coll("media-col", [c.coll("media-size", [c.integer("x-dimension", 21000), c.integer("y-dimension", 29700)]),
                                 c.keyword("media-type", "stationery")]),
            c.keyword("job-sheets", "none"), c.name_("mystery", "x")]))
        out.append(m.encode())
    return out


def t_codec(rnd):
    base = sample_requests()
    for i in range(N * 4):
        data = mutate(rnd, rnd.choice(base)) if i % 5 else bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 200)))
        try:
            c.read(io.BytesIO(data))
        except c.IppError:
            pass
        except Exception as e:
            note("codec", e, data)


def _service(tmp):
    from printglot.config import Printer, Store
    from printglot.ipp.server import IppService
    from printglot.spool import Spooler
    store = Store(tmp)
    out = os.path.join(tmp, "out")
    os.makedirs(out, exist_ok=True)
    store.put(Printer("one", "One", "file://" + out + "/", "pcl5"))
    store.put(Printer("two", "Two", "file://" + out + "/", "zpl", shared=False))
    sp = Spooler(store)
    sp._ensure_worker = lambda pid: None                     # jobs wait for ever: nothing is drawn or sent
    return store, sp, IppService(store, sp, store.settings)


_VALUES = [lambda r: c.Attr("x", c.INTEGER, [r.choice((0, 1, -1, 2**31 - 1, -2**31, 500, 4))]),
           lambda r: c.Attr("x", c.BOOLEAN, [r.random() < .5]),
           lambda r: c.Attr("x", c.ENUM, [r.randrange(0, 12)]),
           lambda r: c.Attr("x", c.KEYWORD, [r.choice(("all", "none", "", "one-sided", "a" * 300, "iso_a4_210x297mm", "\x00", "ünï"))]),
           lambda r: c.Attr("x", c.NAME, [r.choice(("x", "", "1", "-1", "9" * 5000))]),
           lambda r: c.Attr("x", c.TEXT, ["t" * r.choice((0, 1, 1023, 5000))]),
           lambda r: c.Attr("x", c.URI, [r.choice(("ipp://h/ipp/print/one", "ipp://h/ipp/print/one/1", "ipp://h/ipp/print/one/" + "9" * 5000,
                                                   "", "x", "ipp://h/ipp/print/two", "ipp://h/ipp/print/", "ipp://h/"))]),
           lambda r: c.Attr("x", c.RANGE, [(r.randrange(-5, 9), r.randrange(-5, 9)) for _ in range(r.randrange(1, 4))]),
           lambda r: c.Attr("x", c.RESOLUTION, [(r.randrange(0, 700), r.randrange(0, 700), r.randrange(0, 6))]),
           lambda r: c.Attr("x", c.OCTETS, [bytes(r.randrange(256) for _ in range(r.randrange(0, 9)))]),
           lambda r: c.Attr("x", c.NO_VALUE, []),
           lambda r: c.Attr("x", c.MIME, [r.choice(("application/pdf", "application/octet-stream", "image/urf", "text/plain", "x/y", ""))]),
           lambda r: c.coll("x", [c.coll("media-size", [c.integer("x-dimension", r.choice((0, -1, 21000, 2**31 - 1))),
                                                       c.integer("y-dimension", r.choice((0, 29700, -5)))])]),
           lambda r: c.coll("x", [c.keyword("media-size", "a4"), c.integer("media-type", 3), c.integer("media-size-name", 3)]),
           lambda r: c.Attr("x", c.INTEGER, [1, "two", (1, 2)]),          # mixed kinds in one attribute
           lambda r: c.Attr("x", c.KEYWORD, ["a", 5]),
           lambda r: c.Attr("x", c.RANGE, [(1, 2), 7]),
           lambda r: c.Attr("x", c.BEGIN, [c.Group(c.BEGIN, [c.integer("a", 1)]), 9])]
_NAMES = ["attributes-charset", "attributes-natural-language", "printer-uri", "job-uri", "job-id", "requesting-user-name", "job-name",
          "document-name", "document-format", "compression", "last-document", "requested-attributes", "which-jobs", "limit", "my-jobs",
          "ipp-attribute-fidelity", "job-ids", "message", "copies", "sides", "media", "media-col", "print-color-mode", "print-quality",
          "print-scaling", "orientation-requested", "page-ranges", "printer-resolution", "finishings", "job-sheets", "odd-one"]


def _typed(rnd, op):
    """A well-formed message whose attributes have the wrong kinds of values."""
    def attrs(names, n):
        out = []
        for name in names:
            if rnd.random() < n:
                a = rnd.choice(_VALUES)(rnd)
                a.name = name
                out.append(a)
        return out
    m = c.Message(op, rnd.choice((1, 1, 1, 0, 2**32 - 1)), rnd.choice(((2, 0), (1, 1), (2, 0), (3, 0), (0, 0))))
    head = [c.charset("attributes-charset", rnd.choice(("utf-8", "utf-8", "utf-8", "latin-1"))),
            c.language("attributes-natural-language", "en"),
            c.uri("printer-uri", rnd.choice(("ipp://h/ipp/print/one", "ipp://h/ipp/print/one", "ipp://h/ipp/print", "ipp://h/ipp/print/one/1")))]
    if rnd.random() < .5:
        head.append(c.integer("job-id", rnd.choice((1, 1, 2, 99, 0, -1))))
    body = attrs(_NAMES[3:19], .25)
    rnd.shuffle(body)
    m.groups.append(c.Group(c.OPERATION, head + body if rnd.random() < .9 else body + head))
    if rnd.random() < .8:
        m.groups.append(c.Group(c.JOB, attrs(_NAMES[18:], .35)))
    if rnd.random() < .1:
        m.groups.append(c.Group(rnd.choice((c.OPERATION, c.PRINTER, 6, 9)), attrs(_NAMES, .1)))
    return m


def _encode_any(m):
    """Like Message.encode, but lets values of the wrong kind through, as a hostile sender would."""
    out = [struct.pack(">BBHI", m.version[0], m.version[1], m.code, m.request_id & 0xFFFFFFFF)]

    def val(v):
        if isinstance(v, bool):
            return c.BOOLEAN, b"\1" if v else b"\0"
        if isinstance(v, int):
            return c.INTEGER, struct.pack(">i", max(-2**31, min(2**31 - 1, v)))
        if isinstance(v, tuple) and len(v) == 2:
            return c.RANGE, struct.pack(">ii", *v)
        if isinstance(v, tuple):
            return c.RESOLUTION, struct.pack(">iib", *v)
        if isinstance(v, bytes):
            return c.OCTETS, v
        return None, str(v).encode()

    def put(a, member=False):
        name = a.name.encode()
        if member:
            out.append(c._raw(c.MEMBER, b"", name))
            name = b""
        if not a.values:
            out.append(c._raw(a.tag, name, b""))
        for i, v in enumerate(a.values):
            n = name if i == 0 else b""
            if isinstance(v, c.Group):
                out.append(c._raw(c.BEGIN, n, b""))
                for x in v:
                    put(x, True)
                out.append(c._raw(c.END_COLL, b"", b""))
            else:
                tag, raw = val(v)
                same = {c.INTEGER: (c.INTEGER, c.ENUM), c.BOOLEAN: (c.BOOLEAN,), c.RANGE: (c.RANGE,), c.RESOLUTION: (c.RESOLUTION,),
                        c.OCTETS: (c.OCTETS,)}.get(tag)
                use = a.tag if (same and a.tag in same) or (tag is None and a.tag in c._STRINGS) else (tag or c.KEYWORD)
                out.append(c._raw(use, n, raw))
    for g in m.groups:
        out.append(bytes((g.tag,)))
        for a in g:
            put(a)
    out.append(bytes((c.END,)))
    return b"".join(out)


def t_service(rnd):
    from printglot.ipp import server as s
    tmp = tempfile.mkdtemp(prefix="fuzz-")
    try:
        store, sp, svc = _service(tmp)
        faults = []
        svc.trouble = faults.append                         # the service answers its own faults politely; here they count
        base = sample_requests()
        with open(os.path.join(HERE, "fixtures", "sample.pdf"), "rb") as f:
            pdf = f.read()
        docs = [pdf, b"", b"hello\n", b"\x00\x01\x02garbage", b"PK\x03\x04" + b"\0" * 40, b"RaS2" + b"\0" * 100, pdf[:200]]
        ops = [s.PRINT_JOB, s.VALIDATE_JOB, s.CREATE_JOB, s.SEND_DOCUMENT, s.CANCEL_JOB, s.GET_JOB, s.GET_JOBS, s.GET_PRINTER,
               s.CANCEL_MY_JOBS, s.CLOSE_JOB, s.IDENTIFY, 0x99]
        for i in range(N * 3):
            if i % 3 == 0:
                data = mutate(rnd, rnd.choice(base))
            else:
                data = _encode_any(_typed(rnd, rnd.choice(ops)))
            data += rnd.choice(docs)
            path = rnd.choice(("/ipp/print/one", "/ipp/print/one", "/ipp/print", "/ipp/print/two", "/"))
            try:
                out = svc.handle(path, io.BytesIO(data), "localhost:8631")
                c.read(io.BytesIO(out))
                if faults:
                    raise RuntimeError("a fault inside the service: " + faults.pop())
            except Exception as e:
                del faults[:]
                note("service", e, data)
            if i % 50 == 0:                                   # look at what is there, as a client and the control page would
                for op in (s.GET_JOBS, s.GET_PRINTER):
                    try:
                        m = c.Message(op, 3, (2, 0), [c.Group(c.OPERATION, [
                            c.charset("attributes-charset", "utf-8"), c.language("attributes-natural-language", "en"),
                            c.uri("printer-uri", "ipp://localhost/ipp/print/one"), c.keyword("which-jobs", "all"),
                            c.keyword("requested-attributes", "all")])])
                        out = svc.handle("/ipp/print/one", io.BytesIO(m.encode()), "localhost:8631")
                        r = c.read(io.BytesIO(out))
                        if r.code not in (0, 1):
                            raise RuntimeError("status 0x%04x after earlier requests" % r.code)
                    except Exception as e:
                        note("service-after", e, data)
            if i % 200 == 0:
                with sp._lock:
                    for j in list(sp._jobs.values()):
                        sp._unlink(j.path)
                    sp._jobs.clear()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- Bonjour

def t_mdns(rnd):
    class Sock:
        def sendto(self, *a):
            pass

    r = mdns.Responder("printglot-test", addresses=lambda: ["192.168.1.5"])
    r._sock = Sock()
    r._multicast = lambda packet: None
    r.services = [mdns.Service("Office", 8631, {"rp": "ipp/print/one"}, "_ipp._tcp", ("_universal", "_print"))]
    q = lambda name, t=mdns.PTR, c_=1: mdns.pack_name(mdns.split(name)) + struct.pack(">HH", t, c_)
    base = [struct.pack(">6H", 0, 0, 1, 0, 0, 0) + q("_ipp._tcp.local"),
            struct.pack(">6H", 0, 0, 2, 0, 0, 0) + q("_universal._sub._ipp._tcp.local") + q("printglot-test.local", mdns.A),
            struct.pack(">6H", 5, 0, 1, 1, 0, 0) + q("_ipp._tcp.local") + mdns._record(
                mdns.split("_ipp._tcp.local"), mdns.PTR, 1, 4000, mdns.pack_name((b"Office",) + mdns.split("_ipp._tcp.local"))),
            struct.pack(">6H", 0, 0x8400, 0, 3, 0, 0) + mdns._record(mdns.split("x._ipp._tcp.local"), mdns.TXT, 1, 10, mdns.pack_txt(
                {"ty": "A", "pdl": "application/pdf", "rp": "ipp/print"})) + mdns._record(
                mdns.split("x._ipp._tcp.local"), mdns.SRV, 1, 10, struct.pack(">HHH", 0, 0, 631) + mdns.pack_name(mdns.split("h.local")))
            + mdns._record(mdns.split("h.local"), mdns.A, 1, 10, bytes((10, 0, 0, 9)))]
    for i in range(N * 6):
        data = mutate(rnd, rnd.choice(base)) if i % 6 else bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 80)))
        try:
            mdns.parse_packet(data)
        except (ValueError, struct.error, IndexError):
            pass
        except Exception as e:
            note("mdns-parse", e, data)
        try:
            r._handle(data, ("192.168.1.9", rnd.choice((5353, 40000))))
        except (OSError, ValueError, struct.error, IndexError):
            pass
        except Exception as e:
            note("mdns-handle", e, data)


def t_bonjour_found(rnd):
    from printglot.discovery import _from_bonjour
    junk = ["", "x", "application/pdf,image/urf", "W8,SRGB24,RS300-600", "none", "(HP LaserJet)", "\x00\x01", "a" * 5000, "ipp/print", "/../..",
            "MFG:HP;MDL:x;", "é" * 30, ",,,", "RS", "RSx-y", "image/urf"]
    keys = ["ty", "product", "usb_mfg", "usb_mdl", "usb_cmd", "rp", "pdl", "urf", "uuid", "note", "adminurl", "color", "duplex"]
    for _ in range(N * 3):
        f = mdns.Found(rnd.choice(junk), rnd.choice(mdns.PRINTER_TYPES + ("_x._tcp",)), rnd.choice(("h.local.", "", "10.0.0.1", "bad host", junk[9])),
                       rnd.choice((0, 631, 9100, 70000, -1)), rnd.choice(([], ["10.0.0.2"], ["::1"], ["x y"])),
                       {k: rnd.choice(junk) for k in keys if rnd.random() < .5})
        try:
            _from_bonjour(f)
        except Exception as e:
            note("bonjour-found", e, repr(f))


# ---------------------------------------------------------------- documents

def _raster_samples(tmp):
    from PIL import Image
    from printglot.media import lookup
    from printglot.page import JobOptions, Page
    from printglot.rasterfmt import write_pwg, write_urf
    out = []
    m = lookup("iso_a6_105x148mm")
    for mode in ("1", "L", "RGB"):
        img = Image.new(mode, (124, 60), 255 if mode != "RGB" else (255, 255, 255))
        for x in range(0, 124, 7):
            img.putpixel((x, x % 60), 0 if mode != "RGB" else (200, 10, 10))
        pages = [Page(img, 30, 30, m, 1, 2), Page(img, 30, 30, m, 2, 2)]
        out.append(b"".join(write_pwg(pages, JobOptions())))
        out.append(b"".join(write_urf(pages, JobOptions())))
    return out


def t_raster(rnd):
    from printglot.rasterfmt import RasterFile
    tmp = tempfile.mkdtemp(prefix="fuzz-")
    try:
        base = _raster_samples(tmp)
        p = os.path.join(tmp, "r")
        for i in range(N * 2):
            data = mutate(rnd, rnd.choice(base))
            with open(p, "wb") as f:
                f.write(data)
            rf = None
            try:
                rf = RasterFile(p)
                for k, _ in enumerate(rf.pages()):
                    if k > 5:
                        break
            except DocumentError:
                pass
            except MemoryError:
                pass
            except Exception as e:
                note("raster", e, data)
            finally:
                if rf is not None:
                    try:
                        rf.close()
                    except Exception:
                        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t_sniff(rnd):
    import zipfile
    from printglot.render import sniff
    tmp = tempfile.mkdtemp(prefix="fuzz-")
    try:
        z = os.path.join(tmp, "z.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
            f.writestr("mimetype", "application/vnd.oasis.opendocument.text")
            f.writestr("content.xml", "<x/>" * 50)
        z2 = os.path.join(tmp, "z2.zip")
        with zipfile.ZipFile(z2, "w") as f:
            f.writestr("word/document.xml", "<x/>")
        with open(z, "rb") as f1, open(z2, "rb") as f2:
            zips = [f1.read(), f2.read()]
        heads = zips + [b"%PDF-1.4\n", b"RaS2", b"UNIRAST\0", b"\xff\xd8\xff", b"\x1b%-12345X@PJL ENTER LANGUAGE=PCLXL\n",
                 b"@PJL ENTER LANGUAGE = \n", b"PK\x03\x04", b"BM" + b"\0" * 30, b"RIFF1234WEBP", b"<html>", b"{\\rtf1", b"%!PS-Adobe", b"plain text\n",
                 b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"^XA^XZ", b"\x1b@", b""]
        p = os.path.join(tmp, "f")
        for i in range(N * 3):
            data = mutate(rnd, rnd.choice(heads))
            with open(p, "wb") as f:
                f.write(data)
            try:
                sniff(p)
            except DocumentError:
                pass
            except Exception as e:
                note("sniff", e, data)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def t_text(rnd):
    from printglot import textpdf
    from printglot.app import page_ranges
    from printglot.media import from_size, lookup
    alphabet = "ab \t\n\r\f\x00\x1b()\\<>é€𝄞\u202e\ufeff" + "x" * 5
    for _ in range(N):
        text = "".join(rnd.choice(alphabet) for _ in range(rnd.randrange(0, 400))) * rnd.choice((1, 1, 30))
        try:
            m = lookup(rnd.choice(("letter", "a4", "iso_a6_105x148mm", "na_index-4x6_4x6in")))
            if textpdf.build(text, m)[:5] != b"%PDF-":
                raise ValueError("this is not a PDF")
        except Exception as e:
            note("textpdf", e, text.encode("utf-8", "replace"))
        name = "".join(rnd.choice("abcxm0123456789_-.,x ") for _ in range(rnd.randrange(0, 40)))
        for cand in (name, "custom_%sx%smm" % (rnd.randrange(-5, 99999), rnd.randrange(-5, 99999)), "roll_x_%dx0mm" % rnd.randrange(0, 500),
                     "oe_x_%sx%sin" % (rnd.random() * 100, rnd.random() * 1e9), "na_letter_8.5x11in", "9" * 400 + "x1mm", "custom_1e309x5mm",
                     "custom_nanxnanmm", "custom_infx5in"):
            try:
                lookup(cand)
            except ValueError:
                pass
            except Exception as e:
                note("media-lookup", e, cand)
        try:
            from_size(rnd.choice((0, -1, 1, 21000, 2**31, 1e12, float("nan"), float("inf"))), rnd.choice((0, -1, 29700, 2**40, float("nan"))))
        except ValueError:
            pass
        except Exception as e:
            note("media-size", e, "from_size")
        try:
            page_ranges(name)
        except PrintglotError:
            pass
        except Exception as e:
            note("page-ranges", e, name)


# ---------------------------------------------------------------- addresses and settings

def t_address(rnd):
    from printglot.config import Printer
    from printglot.transports import _ALIAS, open_transport, transports
    schemes = list(transports()) + list(_ALIAS) + ["", "x", "FILE", "ipp+usb"]
    bits = ["192.168.1.20", "host", ":9100", ":0", ":99999", ":-1", ":abc", "/", "//", "/ipp/print", "?", "?a=b", "?wait=x", "?wait=1e999", "&", "%00", "%2e%2e/",
            "..", "\\", "C:\\x", "/dev/usb/lp0", "/dev/ttyS0", "COM3", "LPT1:", "00:11:22:33:44:55", "/3", "user:pw@", "@", "[::1]", "[", "]", "#", " ",
            "HP/LaserJet?serial=1", "Office Printer:LaserWriter@*", "4", "4/15", "4/99", "me@example.com", "?baud=x", "?baud=9600&bits=7", "?eof=no",
            "é", "a" * 300, "-x", "--", "$", ";", "|", "`", "'", '"', "\t", "/tmp/out/", "/tmp/out.prn", "name", "9100", "?to=a@b.c&from=x", "?smtp=h:x"]
    for _ in range(N * 6):
        uri = rnd.choice(schemes) + rnd.choice(("://", "://", "://", ":", ":/", "")) + "".join(rnd.choice(bits) for _ in range(rnd.randrange(0, 5)))
        try:
            open_transport(uri)
        except PrintglotError:
            pass
        except Exception as e:
            note("address", e, uri)
    kinds = [None, True, False, 0, 1, -1, 300, 3.5, "", "x", "300", [], [300], [300, 300], [300, "x"], [1, 2, 3], {}, {"a": 1}, "a" * 30000, ["a"], [[1]], float("nan")]
    fields = ["id", "name", "uri", "language", "make_model", "location", "dpi", "color", "duplex", "media", "media_ready", "options", "caps", "uuid",
              "shared", "accepting"]
    for _ in range(N * 3):
        d = dict(id="one", name="One", uri="socket://10.0.0.1", language="pcl5")
        for f in fields:
            if rnd.random() < .2:
                d[f] = rnd.choice(kinds)
        try:
            p = Printer(**d).check()
        except PrintglotError:
            continue
        except Exception as e:
            note("printer-check", e, repr(d))
            continue
        # whatever check() lets through must be usable everywhere
        try:
            from printglot.ipp.server import IppService, Offer
            import json
            json.dumps(p.__dict__)
            svc = IppService.__new__(IppService)
            svc.settings, svc.base, svc.started, svc.changed = {}, ("http", "localhost", 8631), 0, {}
            svc._here = threading.local()

            class Sp:
                def busy(self, pid):
                    return None

                def jobs(self, pid=None):
                    return []
            svc.spooler = Sp()
            Offer(p)
            c.Message(0, 1, (2, 0), [c.Group(c.PRINTER, svc.printer_attributes(p))]).encode()
            mdns.pack_txt(svc.txt_record(p))
        except Exception as e:
            note("printer-use", e, repr(d))


def t_deviceid(rnd):
    from printglot.deviceid import best_language, commands, make_and_model, parse
    from printglot.discovery import recognize
    from printglot.guide import find
    words = ["MFG", "MDL", "CMD", "CLS", "DES", "SN", "manufacturer", "model", "command set", ":", ";", ",", " ", "HP", "EPSON", "Zebra", "PCL", "PCL3GUI", "ESCPL2",
             "ZPL", "PJL", "POSTSCRIPT", "\x00", "\xff", "é", "LaserJet", "ET-2850 Series", "ZTC ZD420-203dpi ZPL", "x" * 300, "PRINTER", "D4", "BDC", "1284.4",
             "MLC", "URF", "PWGRaster", "(", ")", "*", "+", "?", "[", "\\", "^", "$", "|", "{"]
    for _ in range(N * 4):
        s = "".join(rnd.choice(words) for _ in range(rnd.randrange(0, 14)))
        raw = rnd.choice((s, s.encode("latin-1", "replace"), struct.pack(">H", len(s) + 2) + s.encode("latin-1", "replace"), b"\x00" + s.encode("latin-1", "replace")))
        try:
            d = parse(raw)
            commands(d), make_and_model(d), best_language(d), recognize(d)
            find(s)
        except Exception as e:
            note("deviceid", e, raw if isinstance(raw, bytes) else raw.encode("utf-8", "replace"))


def t_snmp(rnd):
    from printglot.discovery import snmp
    tl = snmp._tlv
    ok = tl(0x30, tl(2, b"\1") + tl(4, b"public") + tl(0xA2, tl(2, b"\0\0\0\7") + tl(2, b"\0") + tl(2, b"\0") + tl(0x30, tl(0x30, tl(
        6, snmp._oid(snmp.SYS_DESCR)) + tl(4, b"HP LaserJet")))))
    for i in range(N * 6):
        data = mutate(rnd, ok) if i % 4 else bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 60)))
        try:
            snmp.reply(data)
        except (ValueError, IndexError):
            pass
        except Exception as e:
            note("snmp", e, data)


def t_capabilities(rnd):
    from printglot.ipp.client import capabilities, choose_language, pick_resolution, ticket_sides_ok
    names = ["urf-supported", "media-supported", "copies-supported", "printer-device-id", "printer-make-and-model", "printer-info",
             "document-format-supported", "pwg-raster-document-type-supported", "pwg-raster-document-resolution-supported",
             "pwg-raster-document-sheet-back", "printer-resolution-supported", "color-supported", "print-color-mode-supported",
             "print-quality-supported", "sides-supported", "media-default", "media-ready", "pclm-strip-height-preferred", "ipp-versions-supported",
             "ipp-features-supported", "printer-kind", "printer-location", "printer-uuid"]
    for _ in range(N * 3):
        g = c.Group(c.PRINTER)
        for n in names:
            if rnd.random() < .6:
                a = rnd.choice(_VALUES)(rnd)
                a.name = n
                g.append(a)
        try:
            caps = capabilities(g)
            choose_language(caps)
            for lang in ("urf", "pwg", "pcl5"):
                pick_resolution(caps, lang, rnd.choice((3, 4, 5)))
            ticket_sides_ok(caps, "two-sided-long-edge")
            import json
            json.dumps(caps)
        except Exception as e:
            note("capabilities", e, repr(list(g)))


# ---------------------------------------------------------------- other ways in

def t_pickup(rnd):
    from printglot.transports import pickup
    job = pickup.Waiting(b"\x1b@hello", "application/vnd.star.starprnt")
    xml = pickup.Waiting(b"<epos-print/>", "text/xml")
    bodies = [b"", b"{}", b"[]", b"{\"status\":\"x\"}", b"[" * 5000, b"\xff\xfe", b"ConnectionType=GetRequest", b"ConnectionType=SetResponse&ResponseFile=%3Cx+success%3D%22false%22+code%3D%22EPTR_COVER_OPEN%22%2F%3E",
              b"ConnectionType=SetResponse", b"a=1&a=2&%zz", b"1" * 100000, b"{\"a\":" * 3000 + b"1" + b"}" * 3000]
    for _ in range(N * 2):
        pickup._jobs.clear()
        pickup._jobs["star"] = job
        pickup._jobs["epson"] = xml
        job.fetched.clear(), job.over.clear(), xml.fetched.clear(), xml.over.clear()
        q = {}
        if rnd.random() < .5:
            q["token"] = rnd.choice((job.token, xml.token, "", "x"))
        if rnd.random() < .3:
            q["type"] = rnd.choice(("application/vnd.star.starprnt", "image/png", ""))
        if rnd.random() < .3:
            q["code"] = rnd.choice(("200 OK", "520", "", "é" * 90))
        try:
            st, out, kind = pickup.answer(rnd.choice(("GET", "POST", "DELETE", "PUT")), rnd.choice(("star", "epson", "nobody", "", "../x")), q,
                                          rnd.choice(("application/json", "application/x-www-form-urlencoded", "", "text/xml; json")), rnd.choice(bodies))
            if (type(st), type(out), type(kind)) != (int, bytes, str):
                raise ValueError("this is not an answer")
        except Exception as e:
            note("pickup", e, repr(q))
    pickup._jobs.clear()


def t_lpd(rnd):
    from printglot.intake import LPD
    tmp = tempfile.mkdtemp(prefix="fuzz-")
    try:
        store, sp, svc = _service(tmp)

        class FakeApp:
            pass
        app = FakeApp()
        app.store, app.spooler, app.service = store, sp, svc
        app.log = lambda line: None
        app.settings = {}
        good = b"\x02one\n" + b"\x0220 cfA001h\n" + b"Hh\nPme\nJtitle\nldfA001h\n" + b"\0" + b"\x036 dfA001h\n" + b"hello\n" + b"\0"
        lines = [b"\x02one\n", b"\x02two\n", b"\x02lp\n", b"\x02nobody\n", b"\x03one\n", b"\x04one x\n", b"\x01one\n", b"\x05one\n", b"\x02\n", b"\n",
                 b"\x02-5 cfA\n", b"\x03-5 dfA\n", b"\x030 dfA\n", b"\x039999999999999 dfA\n", b"\x02x cfA\n", b"\x0299999 cfA\n", b"\x035 dfA\n", b"\x035 dfB\n",
                 b"hello", b"\0", b"\x01\n", b"\x03\n", b"\x02 \n", b"Jtitle\nPuser\n", b"\x026 cfA\nJabc\n\0", b"\x033 dfA\nabc\0"]
        for i in range(N * 2):
            if i % 3 == 0:
                data = mutate(rnd, good)
            else:
                data = b"".join(rnd.choice(lines) for _ in range(rnd.randrange(1, 7)))
            h = LPD.__new__(LPD)
            h.app, h.rfile, h.wfile = app, io.BufferedReader(io.BytesIO(data)), io.BytesIO()
            h.client_address = ("10.0.0.9", 1023)
            before = set(os.listdir(sp.folder))
            try:
                h.handle()
            except (ConnectionError, OSError):
                pass
            except Exception as e:
                note("lpd", e, data)
            with sp._lock:
                held = {os.path.basename(j.path) for j in sp._jobs.values() if j.path}
                unshared = [j for j in sp._jobs.values() if j.printer_id == "two"]
            left = set(os.listdir(sp.folder)) - before - held
            if left:
                note("lpd-leak", RuntimeError("%d spool file(s) left behind" % len(left)), data)
            if unshared:
                note("lpd-unshared", RuntimeError("a job reached a printer that is not shared"), data)
            for name in left:
                os.unlink(os.path.join(sp.folder, name))
            with sp._lock:
                for j in list(sp._jobs.values()):
                    sp._unlink(j.path)
                sp._jobs.clear()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


TARGETS = {"codec": t_codec, "service": t_service, "mdns": t_mdns, "bonjour": t_bonjour_found, "raster": t_raster, "sniff": t_sniff,
           "text": t_text, "address": t_address, "deviceid": t_deviceid, "snmp": t_snmp, "capabilities": t_capabilities, "pickup": t_pickup,
           "lpd": t_lpd}

if __name__ == "__main__":
    args = sys.argv[1:]
    seed = 1
    if "--n" in args:
        N = int(args[args.index("--n") + 1])
        del args[args.index("--n"):args.index("--n") + 2]
    if "--seed" in args:
        seed = int(args[args.index("--seed") + 1])
        del args[args.index("--seed"):args.index("--seed") + 2]
    for name in args or TARGETS:
        before = len(found)
        try:
            TARGETS[name](random.Random(seed))
        except Exception as e:                               # the harness itself broke
            print("HARNESS %s: %s: %s" % (name, type(e).__name__, e))
            traceback.print_exc()
        print("%-13s %d new finding(s)" % (name, len(found) - before), flush=True)
    for (target, kind, where, line), (text, data) in found.items():
        print("FOUND %-14s %-16s %s:%d  %s" % (target, kind, where, line, text))
