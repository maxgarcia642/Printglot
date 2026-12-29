"""The page that phones print from: what it lets other devices do, what it does not, and the codes that lead to it."""
import http.client
import io
import json
import os
import zipfile
from urllib.parse import quote

import numpy as np
import pypdfium2
import pytest
from PIL import Image

import qr_reference
from printglot import qr
from printglot.app import App
from printglot.config import Printer
from printglot.httpd import Handler
from printglot.rasterfmt import RasterFile
from printglot.testpage import sign

OURS = {"X-Printglot": "1"}
RED, GREEN, BLUE = (200, 30, 30), (30, 160, 60), (30, 60, 200)


@pytest.fixture
def app(tmp_path):
    a = App(str(tmp_path / "home"), 0, announce=False).start()
    yield a
    a.stop()


@pytest.fixture
def afar(monkeypatch):
    """Every request seems to come from another device."""
    monkeypatch.setattr(Handler, "_local", lambda self: False)


def folder_printer(app, tmp_path, language="pwg", name="Front desk", **kw):
    out = tmp_path / name
    return app.add(out.as_uri() + "/", name, language, **kw), out


def web(app, method, path, body=None, headers=OURS):
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=60)
    h.request(method, path, body, headers)
    r = h.getresponse()
    data = r.read()
    h.close()
    return r.status, json.loads(data) if (r.getheader("Content-Type") or "").startswith("application/json") else data.decode("utf-8", "replace")


def follow(app, job):
    """Wait for a job the way the page does: by its key."""
    app.spooler.wait(app.spooler.by_key(job["key"]), 60)
    return web(app, "GET", "/api/guest/jobs/" + job["key"])[1]


# ---------------------------------------------------------------- what other devices see

def test_other_devices_get_the_print_page_and_nothing_else(app, tmp_path, afar):
    folder_printer(app, tmp_path, name="Front <b>desk</b>")
    folder_printer(app, tmp_path, name="Payroll", shared=False)
    for path in ("/", "/index.html", "/print", "/app.js"):
        status, page = web(app, "GET", path, headers={})
        assert status == 200 and "/print.js" in page and "/app.js" not in page and "openAdd" not in page
        assert "Front &lt;b&gt;desk&lt;/b&gt;" in page and "Payroll" not in page       # there without JavaScript too
    for path in ("/print.js", "/common.js", "/style.css"):
        assert web(app, "GET", path, headers={})[0] == 200
    for method, path in (("GET", "/api/state"), ("GET", "/api/log"), ("GET", "/api/discover"), ("POST", "/api/printers"), ("GET", "/api/phone/front-b-desk-b"),
                         ("POST", "/api/jobs/1/cancel"), ("POST", "/api/test/x"), ("POST", "/api/sign/x")):
        assert web(app, method, path, "{}" if method == "POST" else None)[0] == 403, path


def test_the_owner_still_gets_the_control_page(app):
    assert "/app.js" in web(app, "GET", "/", headers={})[1]
    assert "/print.js" in web(app, "GET", "/print", headers={})[1]


def test_what_a_guest_learns_about_printers(app, tmp_path, afar):
    p, out = folder_printer(app, tmp_path, color=True, location="Hall")
    folder_printer(app, tmp_path, name="Payroll", shared=False)
    status, got = web(app, "GET", "/api/guest/printers")
    assert status == 200 and [x["name"] for x in got["printers"]] == ["Front desk"] and got["office"] is False
    assert set(got["printers"][0]) == {"id", "name", "location", "color", "duplex", "kind", "accepting", "state", "waiting", "media", "media_default"}
    assert out.name not in json.dumps(got).replace("Front desk\"", "") and "file:" not in json.dumps(got)


def test_only_our_own_page_may_ask(app, tmp_path, afar):
    p, out = folder_printer(app, tmp_path)
    for headers in ({}, {"Origin": "http://evil.example"}, {"X-Printglot": "0"}):
        assert web(app, "GET", "/api/guest/printers", headers=headers)[0] == 403
        assert web(app, "POST", "/api/guest/print/" + p.id, b"hello", headers)[0] == 403
    status, said = web(app, "GET", "/api/guest/printers", headers=dict(OURS, Host="evil.example"))
    assert status == 421 and "localhost" in said["error"]
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)       # what a browser asks first, for a page of another site
    h.request("OPTIONS", "/api/guest/print/" + p.id, headers={"Origin": "http://evil.example", "Access-Control-Request-Headers": "x-printglot"})
    r = h.getresponse()
    assert r.status >= 400 and r.getheader("Access-Control-Allow-Origin") is None
    h.close()
    assert not out.exists() and not app.spooler.jobs()


# ---------------------------------------------------------------- printing

def phone_photo():
    """A photo as phones store it: lying on its side, with a note that says which way up it goes."""
    im = Image.new("RGB", (600, 900), "white")
    for at, color in (((0, 0), RED), ((400, 0), GREEN), ((0, 700), BLUE)):
        im.paste(color, (*at, at[0] + 200, at[1] + 200))
    note = Image.Exif()
    note[0x0112] = 6
    f = io.BytesIO()
    im.rotate(90, expand=True).save(f, "JPEG", exif=note, quality=95)
    return f.getvalue()


def where(image, color):
    """The middle of a colored area, as shares of the sheet: (down, across)."""
    a = np.asarray(image.convert("RGB")).astype(int)
    ys, xs = np.nonzero((abs(a - np.array(color)) < 40).all(axis=2))
    return ys.mean() / a.shape[0], xs.mean() / a.shape[1]


def test_a_photo_from_a_phone(app, tmp_path, afar):
    p, out = folder_printer(app, tmp_path, color=True)
    status, job = web(app, "POST", "/api/guest/print/%s?name=IMG_0001.jpg&copies=1&color=auto&scaling=fill" % p.id, phone_photo())
    assert status == 200 and job["title"] == "IMG_0001.jpg" and len(job["key"]) >= 20 and "id" not in job
    done = follow(app, job)
    assert done["state"] == "done" and done["pages"] == 1 and done["message"] == ""     # not where this computer saved it
    f = RasterFile(str(out / "IMG_0001.pwg"))
    sheet = next(iter(f.pages()))
    sheet = getattr(sheet, "image", sheet)
    (ry, rx), (gy, gx), (by, bx) = (where(sheet, x) for x in (RED, GREEN, BLUE))
    f.close()
    assert ry < .3 and rx < .4 and gy < .3 and gx > .6 and by > .7 and bx < .4          # upright


def test_the_choices_on_the_page(app, tmp_path, afar, sample):
    p, out = folder_printer(app, tmp_path, "pcl5", duplex=True)
    with open(sample, "rb") as f:
        body = f.read()
    status, job = web(app, "POST", "/api/guest/print/%s?name=report.pdf&copies=3&sides=two-sided-long-edge&media=iso_a4_210x297mm&pages=2" % p.id, body)
    real = app.spooler.by_key(job["key"])
    assert status == 200 and follow(app, job)["pages"] == 1
    o = real.options
    assert (o.copies, o.sides, o.media, o.page_ranges, o.user) == (3, "two-sided-long-edge", "iso_a4_210x297mm", [(2, 2)], "web page, 127.0.0.1")
    single, _ = folder_printer(app, tmp_path, "pcl5", "One side", duplex=False)
    job = web(app, "POST", "/api/guest/print/%s?name=x.txt&sides=two-sided-long-edge" % single.id, b"hello")[1]
    assert app.spooler.by_key(job["key"]).options.sides == "one-sided"
    for wrong in ("media=roll_80mm", "copies=many", "pages=x"):
        assert web(app, "POST", "/api/guest/print/%s?name=x.txt&%s" % (p.id, wrong), b"hello")[0] == 400, wrong


def test_what_a_guest_may_not_print(app, tmp_path, afar):
    p, out = folder_printer(app, tmp_path)
    hidden, _ = folder_printer(app, tmp_path, name="Payroll", shared=False)
    closed, _ = folder_printer(app, tmp_path, name="Closed", accepting=False)
    office = io.BytesIO()
    with zipfile.ZipFile(office, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w/>")
    for pid, body, status in ((hidden.id, b"hello", 404), ("nobody", b"hello", 404), (closed.id, b"hello", 400), (p.id, b"", 400),
                              (p.id, bytes(range(256)) * 20, 400), (p.id, office.getvalue(), 400), (p.id, b"<html><body>hi</body></html>", 400)):
        got = web(app, "POST", "/api/guest/print/" + pid, body)
        assert got[0] == status, (pid, body[:20], got)
    assert not app.spooler.jobs() and os.listdir(app.spooler.folder) == []              # and nothing is left behind


def test_a_refused_upload_does_not_spoil_the_next_request(app, tmp_path, afar):
    p, _ = folder_printer(app, tmp_path)
    h = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    for path in ("/api/guest/print/nobody", "/api/guest/nothing", "/api/guest/print/" + p.id):
        h.request("POST", path, b"GET / HTTP/1.1\r\n\r\n" * 5000, OURS)
        r = h.getresponse()
        assert r.status in (404, 200) and json.loads(r.read())
    h.close()


# ---------------------------------------------------------------- jobs

def test_a_guest_sees_and_cancels_only_its_own_jobs(app, tmp_path, afar):
    p = app.add("socket://127.0.0.1:9", "Off", "pcl5")                                  # nothing answers there
    mine = web(app, "POST", "/api/guest/print/%s?name=mine.txt" % p.id, b"hello")[1]
    theirs = web(app, "POST", "/api/guest/print/%s?name=theirs.txt" % p.id, b"hello")[1]
    owner = app.spooler.create(p, app._wishes({"name": "salaries.txt"}, "you"))
    assert mine["key"] != theirs["key"] and not owner.key
    for key in ("1", str(owner.id), "", "x" * 22, mine["key"][:-1], mine["key"] + "x", "\u00e9"):
        assert web(app, "GET", "/api/guest/jobs/" + quote(key))[0] == 404, key
    status, gone = web(app, "POST", "/api/guest/jobs/%s/cancel" % mine["key"])
    assert status == 200 and follow(app, mine)["state"] == "canceled"
    assert web(app, "GET", "/api/guest/jobs/" + theirs["key"])[1]["state"] in ("waiting", "printing", "stopped")
    app.spooler.cancel(app.spooler.by_key(theirs["key"]))
    app.spooler.cancel(owner)


def test_where_files_go_stays_on_this_computer(app, tmp_path, afar):
    """Over IPP too, a printer that saves to a folder does not tell other devices which folder."""
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder")
    p = app.add((blocked / "sub").as_uri() + "/", "Blocked", "text")
    good, _ = folder_printer(app, tmp_path, "text")
    for q in (p, good):
        job = web(app, "POST", "/api/guest/print/%s?name=x.txt" % q.id, b"hello")[1]
        real = app.spooler.by_key(job["key"])
        for _ in range(200):
            if real.message:
                break
            app.spooler.wait(real, .05)
        assert tmp_path.name in real.message                                            # the owner is told
        assert tmp_path.name not in json.dumps(web(app, "GET", "/api/guest/jobs/" + job["key"])[1])
        everything = app.service._job_group(q, real, lambda name: True).get("job-state-message") + app.service._state(q)[2]
        assert tmp_path.name not in everything
        app.spooler.cancel(real)


def test_the_owner_can_switch_the_page_off(app, tmp_path, afar):
    p, out = folder_printer(app, tmp_path)
    app.settings["no_print_page"] = True
    status, page = web(app, "GET", "/print", headers={})
    assert status == 200 and "<script" not in page and "Front desk" in page             # the printers can still be added
    for method, path in (("GET", "/api/guest/printers"), ("POST", "/api/guest/print/" + p.id)):
        assert web(app, method, path, b"hello" if method == "POST" else None)[0] == 400
    assert not out.exists()
    with pytest.raises(LookupError):
        app.phone(p.id)


# ---------------------------------------------------------------- the code and the sign

def test_codes_match_another_program():
    """Square for square the same as Project Nayuki's generator, for every size Printglot can draw."""
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "qrcodegen.json"), encoding="utf-8") as f:
        known = json.load(f)
    assert {len(qr.matrix(t)) for t in known} == {17 + 4 * v for v in range(1, 10)}
    masks = set()
    for text, drawn in known.items():
        mine = qr_reference.checksum(qr.matrix(text).tolist())
        assert mine in drawn, text
        masks.add(drawn.index(mine))
    assert len(masks) >= 5                                                              # not always the same one
    with pytest.raises(ValueError):
        qr.matrix("x" * 181)


def test_the_picture_of_a_code():
    text = "http://192.168.1.20:8631/print#front-desk"
    size, parts = qr.rectangles(text)
    m = np.zeros((size, size), bool)
    for x, y, w in parts:
        assert not m[y, x:x + w].any()
        m[y, x:x + w] = True
    assert (m == qr.matrix(text)).all()
    s = qr.svg(text)
    assert 'viewBox="0 0 %d %d"' % (size + 8, size + 8) in s and s.count("M") == len(parts) + 1


@pytest.mark.parametrize("language, media", [("pcl5", "letter"), ("pcl5", "a4"), ("escpos", None), ("zpl", None), ("brother_ql", None),
                                             ("urf", "4x6"), ("dymo", None), ("ptouch", None), ("cpcl", None)])
def test_the_sign(language, media):
    p = Printer("t", "Front desk (caf\u00e9)", "file:///tmp/x", language, media=media)
    address = "http://192.168.1.20:8631/print#front-desk"
    page = pypdfium2.PdfDocument(sign(p, address))[0]
    picture = np.asarray(page.render(scale=4, grayscale=True).to_pil()) < 128
    ys, xs = np.nonzero(picture)
    h, w = picture.shape
    assert xs.min() > w * .04 and xs.max() < w * .96 and ys.min() > h * .02 and ys.max() < h * .99     # nothing is cut off
    text = page.get_textpage().get_text_bounded()
    assert "Print here" in text and address in text and "caf\u00e9" in text
    zxing = pytest.importorskip("zxingcpp", reason="needs zxing-cpp")
    assert [b.text for b in zxing.read_barcodes(np.asarray(page.render(scale=4, grayscale=True).to_pil()))] == [address]


def test_the_owner_prints_a_sign(app, tmp_path):
    p, out = folder_printer(app, tmp_path, "pdf")
    status, got = web(app, "GET", "/api/phone/" + p.id)
    assert status == 200 and got["address"] == "http://localhost:%d/print#front-desk" % app.port and got["qr"].startswith("<svg")
    job = web(app, "POST", "/api/sign/" + p.id)[1]
    assert app.spooler.wait(app.spooler.get(job["id"]), 60).state == 9 and os.listdir(out) == ["Sign for phones.pdf"]
    assert web(app, "GET", "/api/phone/nobody")[0] in (400, 404)