"""Independent decoders: other people's software that reads what Printglot writes."""
import os
import shutil
import subprocess
import tempfile

import pytest
from PIL import Image

GPCL = os.environ.get("GPCL6") or shutil.which("gpcl6")          # free from ghostscript.com
GS = shutil.which("gs")


def _pages(prefix):
    out, i = [], 1
    while os.path.exists("%s-%d.png" % (prefix, i)):
        im = Image.open("%s-%d.png" % (prefix, i))
        im.load()
        out.append(im)
        i += 1
    return out


def ghost(exe, data, dpi, device="png16m", extra=()):
    """Render printer data with Ghostscript (PostScript, PDF) or GhostPCL (PCL 5, PCL XL)."""
    if not exe:
        pytest.skip("needs Ghostscript (gs) or GhostPCL (set GPCL6 to its program file)")
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "job")
        with open(src, "wb") as f:
            f.write(data)
        res = "%dx%d" % (dpi if isinstance(dpi, tuple) else (dpi, dpi))
        cmd = [exe, "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=" + device, "-r" + res,
               "-dTextAlphaBits=1", "-dGraphicsAlphaBits=1", *extra, "-sOutputFile=" + os.path.join(d, "p-%d.png"), src]
        r = subprocess.run(cmd, capture_output=True, timeout=300)
        if r.returncode:
            raise AssertionError(r.stdout.decode("latin-1")[-600:] + r.stderr.decode("latin-1")[-600:])
        return _pages(os.path.join(d, "p"))
