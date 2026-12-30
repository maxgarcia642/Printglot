"""Answers "why won't it print?" in plain language."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from typing import Iterator, Tuple

from . import guide, langs
from .config import Printer
from .deviceid import make_and_model
from .discovery import identify, is_open, probe
from .errors import PrintglotError
from .langs import external
from .render import find_program
from .transports import ble, open_transport
from .transports.base import how_to_add

GOOD, WARN, BAD, NOTE = "ok", "check", "problem", "note"


def computer(settings: str) -> Iterator[Tuple[str, str]]:
    """What this computer has that Printglot can use."""
    yield NOTE, "Printers and settings are kept in %s" % settings
    for mod, what in (("pypdfium2", "PDF pages"), ("PIL", "pictures"), ("numpy", "fast page processing")):
        try:
            __import__(mod)
            yield GOOD, "%s: ready" % what
        except ImportError:
            yield BAD, "%s will not work: run  %s" % (what, how_to_add({"PIL": "pillow"}.get(mod, mod)))
    yield (GOOD, "Office documents: LibreOffice found") if find_program("soffice", "libreoffice") else (
        NOTE, "Office documents: install LibreOffice to print them without opening them first (optional)")
    devices = external.ghostscript_devices()
    yield (GOOD, "Ghostscript found: it opens PostScript documents and has drivers for %d kinds of older printers" % len(devices)) if devices else (
        NOTE, "Ghostscript: install it to accept PostScript documents and for its drivers for older printers (optional)")
    yield (GOOD, "Bluetooth Low Energy: ready for pocket printers and small label makers") if ble.available() else (
        NOTE, "Bluetooth Low Energy: to use pocket printers and small label makers, run  %s" % how_to_add("bleak"))
    if os.name != "nt":
        if external.available():
            yield GOOD, "Borrowed drivers: %d installed" % len(external.search_drivers("", 100000))
        else:
            yield NOTE, "Borrowed drivers: install CUPS to use existing open drivers for host-based printers (optional)"
        if sys.platform.startswith("linux") and not os.access("/dev/usb", os.F_OK):
            yield NOTE, "USB: no USB printer is connected right now"
        if sys.platform == "darwin":
            if not importlib.util.find_spec("usb"):
                yield NOTE, "USB: to reach a printer that macOS has no queue for, run  %s" % how_to_add("pyusb libusb-package")
            yield NOTE, "Network: on macOS 15 or later, System Settings, Privacy & Security, Local Network has to allow Printglot or Python"
    if shutil.which("ufw") or os.name == "nt":
        yield NOTE, "Sharing: allow port 8631 (TCP) and 5353 (UDP) through the firewall if phones cannot see the printers"


def address(host: str) -> Iterator[Tuple[str, str]]:
    """Look at one network printer from the outside."""
    ports = {631: "IPP (AirPrint, IPP Everywhere)", 9100: "raw printing", 515: "LPD", 80: "its own web page"}
    seen = {p: is_open(host, p, 2) for p in ports}
    if not any(seen.values()):
        yield BAD, "%s does not answer on any printing port. It may be off, asleep, or on another network." % host
        return
    for p, title in ports.items():
        yield (GOOD, "Port %d answers: %s" % (p, title)) if seen[p] else (NOTE, "Port %d is closed: %s" % (p, title))
    for e in probe(host):
        yield GOOD, "%s at %s" % (e["make_model"] or "A printer", e["uri"])
        if e["language"]:
            yield GOOD, "Best language: %s, because %s" % (langs.get(e["language"]).title, e["why"])
        else:
            yield WARN, "Language not known: %s" % e["why"]
        if e["uri"].startswith("ipp"):
            yield from windows_advice(e["uri"])


def windows_advice(uri: str) -> Iterator[Tuple[str, str]]:
    """Would Windows' own driverless printing work with this printer?"""
    try:
        caps = identify(uri)["caps"]
    except PrintglotError:
        return
    have = {f.lower() for f in caps.get("formats", [])}
    if "image/pwg-raster" in have or "application/pdf" in have:
        yield NOTE, ("Windows' built-in IPP driver may work directly, since this printer accepts %s."
                     % (" and ".join(n for f, n in (("image/pwg-raster", "PWG Raster"), ("application/pdf", "PDF")) if f in have)))
    elif "image/urf" in have:
        yield NOTE, ("This printer accepts Apple's format but neither PWG Raster nor PDF. That suits Macs and iPhones and "
                     "leaves Windows depending on the maker's driver. Printglot bridges that gap.")


def printer(p: Printer) -> Iterator[Tuple[str, str]]:
    lang = langs.get(p.language)
    yield NOTE, "%s speaks %s over %s" % (p.name, lang.title, p.uri)
    try:
        link = open_transport(p.uri)
    except PrintglotError as e:
        yield BAD, str(e)
        return
    if link.scheme in ("ipp", "ipps", "socket", "lpd"):
        yield from address(link.address.need_host())
    elif link.scheme in ("usb", "parallel"):
        did = link.device_id()
        yield (GOOD, "Connected: %s %s" % (did.get("MFG", ""), did.get("MDL", ""))) if did else (
            WARN, "The printer is not connected, is off, or does not identify itself")
        if did and "FWVER" not in did and guide.forgets_firmware(make_and_model(did)):
            yield (NOTE, "It has no firmware at the moment. Printglot sends it with the next job.") if p.options.get("firmware") else (
                BAD, "It has no firmware, which it forgets whenever it is switched off, and prints nothing without it. HP's driver or HPLIP "
                "sends it. Printglot does too: printglot set %s --option firmware=FILE" % p.id)
    elif link.scheme == "file":
        yield GOOD, "Output is saved under %s" % link.path
    else:
        yield NOTE, "This connection cannot be checked without printing. Send a test page."
    if p.language == "ppd" and not external.available():
        yield BAD, "This printer uses a borrowed driver, and CUPS is not installed here"
