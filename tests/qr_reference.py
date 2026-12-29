"""Make tests/fixtures/qrcodegen.json: the QR codes another program draws for the same texts.

    pip install qrcodegen
    python tests/qr_reference.py

qrcodegen is Project Nayuki's generator (MIT).  The file holds one checksum of its squares for
each text and each of the eight masks, because the two programs need not choose the same mask.
"""
import hashlib
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))


def texts():
    """Both ends of every size from 1 to 9, and addresses as Printglot writes them."""
    rnd = random.Random(8631)
    some = lambda n: "".join(rnd.choice("abcdefghijklmnopqrstuvwxyzABCXYZ0123456789:/.-_#%?=&") for _ in range(n))
    yield from (some(n) for n in (1, 13, 14, 15, 26, 27, 42, 43, 62, 63, 84, 85, 106, 107, 122, 123, 152, 153, 179, 180))
    yield from ("http://192.168.1.20:8631/print#front-desk", "https://printer.example:8631/print#caf\u00e9", "http://10.0.0.7:8631/print")


def checksum(rows) -> str:
    return hashlib.sha256("\n".join("".join("1" if v else "0" for v in row) for row in rows).encode()).hexdigest()[:24]


def drawn(text: str, mask: int) -> str:
    import qrcodegen
    part = qrcodegen.QrSegment.make_bytes(text.encode("utf-8"))
    q = qrcodegen.QrCode.encode_segments([part], qrcodegen.QrCode.Ecc.MEDIUM, 1, 9, mask, False)
    return checksum([[q.get_module(x, y) for x in range(q.get_size())] for y in range(q.get_size())])


if __name__ == "__main__":
    with open(os.path.join(HERE, "fixtures", "qrcodegen.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({t: [drawn(t, mask) for mask in range(8)] for t in texts()}, f, indent=1, ensure_ascii=True)
        f.write("\n")