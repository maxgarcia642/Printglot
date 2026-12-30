"""IEEE 1284 device IDs: the text a printer uses to introduce itself.

Example (USB, parallel or SNMP):
    MFG:HP;MDL:officejet 5740 series;CMD:PCL3GUI,PCL3,PJL,URF,JPEG;CLS:PRINTER;

The CMD list says which languages the printer understands.  Mapping those
tokens to an encoder is how Printglot supports models it has never heard of.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

_KEYS = {
    "manufacturer": "MFG", "mfg": "MFG", "mfr": "MFG",
    "model": "MDL", "mdl": "MDL",
    "command set": "CMD", "cmd": "CMD", "commandset": "CMD",
    "class": "CLS", "cls": "CLS",
    "description": "DES", "des": "DES",
    "serialnumber": "SN", "sern": "SN", "sn": "SN", "serial": "SN",
}


def clean(text: str, limit: int = 127) -> str:
    """Printers are untrusted input: keep printable text only, and keep it short."""
    text = "".join(c if c.isprintable() else " " for c in text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def parse(raw) -> Dict[str, str]:
    """Parse a device ID into {'MFG':..., 'MDL':..., 'CMD':...}."""
    if isinstance(raw, (bytes, bytearray)):
        b = bytes(raw)
        # USB and parallel IDs start with a two-byte big-endian length.  Many
        # printers get that length wrong, so detect the header by its shape:
        # no real ID starts with a control character.
        if len(b) >= 2 and (b[0] < 0x20 or b[0] * 256 + b[1] == len(b)):
            b = b[2:]
        raw = b.split(b"\0", 1)[0].decode("latin-1")
    out: Dict[str, str] = {}
    for part in raw[:4096].split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        key = _KEYS.get(k, k.upper()[:20])
        if key and key not in out:
            out[key] = clean(v, 1024 if key == "CMD" else 127)
    return out


def commands(did: Dict[str, str]) -> List[str]:
    return [c.strip().upper() for c in re.split(r"[,\s]+", did.get("CMD", "")) if c.strip()]


def make_and_model(did: Dict[str, str]) -> str:
    make, model = did.get("MFG", ""), did.get("MDL", "")
    if make.lower() in ("hewlett-packard", "hewlett packard"):
        make = "HP"
    if model.lower().startswith(make.lower()):
        return model
    return clean(("%s %s" % (make, model)).strip())


# Command-set token (regular expression) -> encoder, best first.  A later entry
# is used only when nothing above it matches, so quality order matters here.
COMMAND_MAP: List[Tuple[str, str]] = [
    (r"^PDF$|^PDF\d|^APPLICATION/PDF$", "pdf"),
    (r"^PCLXL(:.*)?$|^PCL6$|^PCL-?XL$|^XL$|^PXL", "pclxl"),
    (r"^POSTSCRIPT|^PS$|^PS[23]$|^BR-?SCRIPT|^KPDL|^BRSCRIPT", "postscript"),
    (r"^ESCPR|^ESCPR\d", "escpr"),
    (r"^PCLM$", "pclm"),
    (r"^PCL3GUI2$", "pcl3gui2"),
    (r"^PCL5C$|^PCL5C?E?$|^PCL$|^PCL4$|^PCL5E$", "pcl5"),
    (r"^PCL3GUI$|^PCL3$|^DESKJET$", "pcl3"),
    (r"^ESCPL2|^ESC/?P2", "escp2"),
    (r"^ESCPL?$|^ESC/?P$|^EPSONFX|^EPSON$", "escp24"),
    (r"^PROPRINTER|^IBMPRO|^PPDS", "proprinter"),
    (r"^ZPL", "zpl"),
    (r"^EPL", "epl2"),
    (r"^TSPL", "tspl"),
    (r"^CPCL", "cpcl"),
    (r"^DPL$", "dpl"),
    (r"^SBPL", "sbpl"),
    (r"^ESC/?POS|^EPSON-?TM|^TM", "escpos"),
    (r"^STAR", "starprnt"),
    (r"^PT-CBP|^PT-CBPE|^PTCBP", "ptouch"),
    (r"^HPGL2?$|^HP-GL", "hpgl"),
    (r"^URF$", "urf"),
    (r"^PWG", "pwg"),
    (r"^XQX$", "xqx"),
    (r"^HIPERC", "hiperc"),
    (r"^LAVAFLOW$", "lavaflow"),
    (r"^OAKRAS$|^OAKT$", "oakt"),
]

# Host-based languages: the PC's driver does all the work and the format is
# private.  Several makers use one name for formats that differ from model to
# model (langs/hostlaser.py writes some of them), so the name alone does not
# settle it.  The guide decides by model; the rest need an existing driver
# (see langs/external.py).
HOST_BASED = {
    "SPL": "Samsung SPL", "SPLC": "Samsung SPL-C", "QPDL": "Samsung QPDL", "GDI": "generic GDI",
    "HBP": "Brother host-based", "XL2HB": "Brother host-based", "ZJS": "ZjStream", "ACL": "ZjStream variant",
    "HBPL": "HBPL", "CAPT": "Canon CAPT",
    "LIPSLX": "Canon LIPS LX", "UFRII": "Canon UFR II", "LIDIL": "HP LIDIL",
    "DPL": "Dell's own DPL", "BJRASTER3": "Canon BJ Raster", "BJL": "Canon BJL", "IVEC": "Canon IVEC", "PRESCRIBE": "Kyocera",
}


def best_language(did: Dict[str, str]) -> Tuple[Optional[str], str]:
    """Return (encoder id or None, explanation)."""
    cmds = commands(did)
    for pattern, lang in COMMAND_MAP:
        for c in cmds:
            if lang == "dpl" and re.search("dell|xerox", did.get("MFG", "") + did.get("MDL", ""), re.I):
                continue                          # the same three letters for a different, private format
            if re.match(pattern, c):
                return lang, "printer lists %s in its command set" % c
    for c in cmds:
        if c in HOST_BASED:
            return None, ("this model only speaks %s, a private host-based format; it needs an "
                          "existing driver on this computer" % HOST_BASED[c])
    return None, "the printer did not say which languages it understands"
