"""Bluetooth Low Energy: pocket printers and small label makers.

These have no serial port.  They offer "services", and inside them a channel to write
to and one that answers.  The table below lists the ones printers are known to use.
The radio itself is handled by bleak (https://github.com/hbldh/bleak), which works on
Windows, macOS and Linux:  pip install bleak
"""
from __future__ import annotations

import asyncio
import importlib.util
import queue
import re
import sys
import threading
import time
from typing import Any, Dict, List, NamedTuple

from ..errors import PrintglotError, SendFailed, Unreachable
from ..talk import in_turns
from .base import Sending, Transport, how_to_add

_BASE = "0000%s-0000-1000-8000-00805f9b34fb"


def _uuid(short: str) -> str:
    return _BASE % short if len(short) == 4 else short


class Layout(NamedTuple):
    service: str
    write: str                 # takes commands
    answer: str = ""           # says something back
    data: str = ""             # takes pictures, where that is a channel of its own
    size: int = 200            # most bytes in one go; radios often allow fewer
    # (a channel that confirms each write takes up to 512, and a message must not be split there)
    pace: float = 0.02         # seconds between two goes


LAYOUTS = [
    Layout("ae30", "ae01", "ae02", "ae03"),                                                # "cat" printers
    Layout("e7810a71-73ae-499d-8c15-faa9aef0c3f2", "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
           "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f", pace=0.01),                             # Niimbot
    Layout("70954782-2d83-473d-9e5f-81e1d02d5273", "70954783-2d83-473d-9e5f-81e1d02d5273",
           "70954784-2d83-473d-9e5f-81e1d02d5273", size=182, pace=0.0),                    # Fujifilm Instax Link
    Layout("be3dd650-2b3d-42f1-99c1-f0f749dd0678", "be3dd651-2b3d-42f1-99c1-f0f749dd0678",
           "be3dd652-2b3d-42f1-99c1-f0f749dd0678", size=512, pace=0.0),                    # Dymo LetraTag 200B
    Layout("ff00", "ff02", "ff03", size=128),                                              # Phomemo and others
    Layout("18f0", "2af1", "2af0", size=128),                                              # receipt printers: Xprinter, MPT-II
    Layout("49535343-fe7d-4ae5-8fa9-9fafd205e455", "49535343-8841-43f4-a8d4-ecbe34729bb3",
           "49535343-1e4d-4bd9-ba61-23c647249616", size=128),                              # Epson TM-P, Star SM-L
    Layout("ae00", "ae01", "ae04"), Layout("ab00", "ab01", "ab03"), Layout("ffe0", "ffe1", "ffe1", size=128),
]
_SERVICES = {_uuid(x.service): x for x in LAYOUTS}
_SERVICES[_uuid("af30")] = LAYOUTS[0]                    # how some computers report ae30

MISSING = "Bluetooth Low Energy needs one more part on this computer. Run:  "
LINGER = 1.0                                             # seconds to stay connected after the last byte, at least


def available() -> bool:
    return "bleak" in sys.modules or importlib.util.find_spec("bleak") is not None


def _plain(name: str) -> str:
    return re.sub(r"\s+", " ", name or "").strip().lower()


def pick(services, wish: Dict[str, str]):
    """The channels to use: (layout, write, answer or None, data or None).  Raises when nothing fits."""
    found = {s.uuid.lower(): {c.uuid.lower(): c for c in s.characteristics} for s in services}
    if wish.get("write"):
        own = Layout(*(wish.get(k, "").lower() for k in ("service", "write", "answer", "data")))
        for service, chars in found.items():
            if _uuid(own.write) in chars and _uuid(own.service) in ("", service):
                return (own,) + tuple(chars.get(_uuid(u)) if u else None for u in own[1:4])
        raise PrintglotError("The printer has no Bluetooth channel %s." % own.write[:40])
    for uuid, layout in _SERVICES.items():
        chars = found.get(uuid)
        if chars and _uuid(layout.write) in chars:
            return (layout,) + tuple(chars.get(_uuid(u)) if u else None for u in layout[1:4])
    for uuid, chars in found.items():                    # an unknown maker: a channel that takes writes beside one that answers
        if uuid.startswith("000018"):                    # name, battery and other housekeeping
            continue
        into = next((c for c in chars.values() if "write-without-response" in c.properties), None)
        back = next((c for c in chars.values() if "notify" in c.properties), None)
        if into and back:
            return Layout(uuid, into.uuid, back.uuid, size=100), into, back, None
    raise PrintglotError("This Bluetooth device does not look like a printer. If it is one, name its channel in the address, "
                         "for example ble://NAME?write=ff02")


def nearby(seconds: float = 4.0) -> List[Dict[str, Any]]:
    """Devices that answer to a scan: [{address, name, services}].  Empty when there is no radio."""
    if not available():
        return []
    from bleak import BleakScanner

    async def look():
        return await BleakScanner.discover(timeout=seconds, return_adv=True)
    try:
        seen = asyncio.run(look())
    except Exception:                                    # no adapter, switched off, or not allowed
        return []
    return [{"address": dev.address, "name": adv.local_name or dev.name or "",
             "services": [u.lower() for u in adv.service_uuids or []]} for dev, adv in seen.values()]


# Bluetooth names say little to a person, so spell out the maker.  Service number or start of the name -> maker and model.
_NAMES = [(r"^(d11s?|d110\w*|d101|b1|b21\w*|b18s?|b3s\w*|b31|b4|n1|h1s?|k3|m2_h|s6)[-_ ]", "Niimbot %s"), (r"^instax-", "Fujifilm Instax mini Link"),
              (r"^letratag", "Dymo LetraTag 200B"), (r"^(m0[2-4]\w*|t02\w*|m1[0-9]{2}\w*|m2[0-9]{2}|d30|d35|q30\w*)\b", "Phomemo %s"),
              (r"^(peripage\S*)", "PeriPage A6"), (r"^(paperang\S*)", "Paperang P1")]
_MAKERS = {"e7810a71-73ae-499d-8c15-faa9aef0c3f2": "Niimbot", "70954782-2d83-473d-9e5f-81e1d02d5273": "Fujifilm Instax mini Link",
                 "be3dd650-2b3d-42f1-99c1-f0f749dd0678": "Dymo LetraTag 200B", "0000ae30-0000-1000-8000-00805f9b34fb": "Cat printer",
                 "0000af30-0000-1000-8000-00805f9b34fb": "Cat printer", "000018f0-0000-1000-8000-00805f9b34fb": "ESC/POS receipt printer"}


def model_of(entry: Dict[str, Any]) -> str:
    """Maker and model of something a scan found, as far as its name and services give them away.  Empty for anything but a printer."""
    from ..guide import brand_of
    name = entry["name"]
    for rule, words in _NAMES:
        m = re.match(rule, name, re.I)
        if m:
            return words % m.group(1).upper() if "%s" in words else words
    if brand_of(name) == "Cat printer":
        return "Cat printer " + name
    return next((_MAKERS[u] for u in entry["services"] if u in _MAKERS), "")


class BLE(Transport):
    scheme = "ble"
    title = "Bluetooth Low Energy (pocket printers, small label makers)"

    def __init__(self, a):
        super().__init__(a)
        self.name = a.plain.strip("/")
        if not self.name or len(self.name) > 80:
            raise PrintglotError("A Bluetooth Low Energy address looks like ble://AA:BB:CC:DD:EE:FF, or ble:// and the "
                                 "name the printer shows. Run 'printglot discover' to find yours.")
        self.by_address = bool(re.match(r"^([0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}$|^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-"
                                        r"[0-9A-Fa-f]{12}$", self.name))
        if self.by_address:                              # Macs give a printer a long code instead of its address
            self.name = (self.name.replace("-", ":") if len(self.name) == 17 else self.name).upper()
        for key in ("write", "answer", "data", "service"):
            if not re.match(r"^([0-9A-Fa-f]{4}|[0-9A-Fa-f\-]{36})?$", a.query.get(key, "")):
                raise PrintglotError("A Bluetooth channel is written like ff02 or in full, with 36 characters.")
        self.size = int(a.number("size", 0))
        self.pace = a.number("pace", -1)

    def device_id(self):
        for e in nearby():
            if (e["address"].upper() == self.name) if self.by_address else (_plain(e["name"]) == _plain(self.name)):
                model = model_of(e)
                return {"MFG": "", "MDL": model} if model else None
        return None

    def send(self, chunks, ctx: Sending):
        if not available():
            raise PrintglotError(MISSING + how_to_add("bleak"))
        job = []
        for c in chunks:                                 # draw first: a printer that is kept waiting goes to sleep
            ctx.check()
            job.append(c)
        link = _Link(self, ctx)
        try:
            in_turns(job, link.pour, link.read, ctx)
            link.settle()
        finally:
            link.close()


class _Link:
    """One connection, kept in a thread of its own so that the rest can wait in the ordinary way."""

    def __init__(self, who: BLE, ctx: Sending):
        self.who, self.ctx = who, ctx
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="ble").start()
        self.heard: "queue.Queue[bytes]" = queue.Queue()
        self.clear = threading.Event()                   # not set while the printer says that its memory is full
        self.clear.set()
        self.client = None
        try:
            self._do(self._connect(), 60)
        except PrintglotError:
            self.close()
            raise
        except Exception as e:
            self.close()
            raise Unreachable("The Bluetooth printer %s could not be reached (%s). Switch it on, keep it close, and close its "
                              "phone app, because only one device can be connected at a time." % (who.name, type(e).__name__))

    def _do(self, work, seconds: float):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(seconds)

    async def _connect(self):
        from bleak import BleakClient, BleakScanner
        who = self.who

        def match(dev, adv):
            if who.by_address:
                return dev.address.upper() == who.name
            return _plain(adv.local_name or dev.name) == _plain(who.name)
        dev = await BleakScanner.find_device_by_filter(match, timeout=15)
        if dev is None:
            raise Unreachable("The Bluetooth printer %s was not found. Switch it on, keep it close, and close its phone app, "
                              "because it hides while something else is connected to it." % who.name)
        self.client = BleakClient(dev, timeout=20)
        await self.client.connect()
        self.layout, self.write, answer, self.data = pick(self.client.services, who.address.query)
        if answer is not None and "notify" in answer.properties:
            await self.client.start_notify(answer, self._said)
        ask = getattr(getattr(self.client, "_backend", None), "_acquire_mtu", None)
        if ask is not None:                              # older BlueZ only then says how much fits in one go
            try:
                await ask()
            except Exception:
                pass

    def _said(self, _channel, data):
        data = bytes(data)
        if data[:2] in (b"\x51\x78", b"\x22\x21") and data[2:3] == b"\xae" and len(data) > 6:
            (self.clear.clear if data[6] == 0x10 else self.clear.set)()        # "wait" and "go on"
            return
        self.heard.put(data)

    def read(self, seconds: float) -> bytes:
        try:
            out = self.heard.get(timeout=seconds)
        except queue.Empty:
            return b""
        while True:
            try:
                out += self.heard.get_nowait()
            except queue.Empty:
                return out

    def pour(self, chunks):
        for c in chunks:
            into = self.data if getattr(c, "lane", "") == "data" and self.data is not None else self.write
            quick = "write-without-response" in into.properties and self.layout.size <= 200
            fits = (getattr(into, "max_write_without_response_size", 0) or 20) if quick else 512
            size = max(20, min(self.who.size or self.layout.size, fits))
            pace = self.who.pace if self.who.pace >= 0 else self.layout.pace
            for i in range(0, len(c), size):
                self._hold()
                part = bytes(c[i:i + size])
                self.ctx.begin()
                try:
                    self._do(self.client.write_gatt_char(into, part, response=not quick), 30)
                except Exception:
                    raise SendFailed("The Bluetooth connection was lost in the middle of the job.")
                self.ctx.sent += len(part)
                if pace:
                    time.sleep(pace)

    def _hold(self):
        start = time.monotonic()
        while not self.clear.wait(0.2):
            self.ctx.check()
            self.ctx.waits()
            if time.monotonic() - start > 60:            # it forgot to say "go on"; try rather than hang
                self.clear.set()
        self.ctx.check()

    def settle(self):
        """Leave time to print: hanging up too early makes some of them stop."""
        time.sleep(LINGER * min(6.0, 1.0 + self.ctx.sent / 20000.0))

    def close(self):
        if self.client is not None:
            try:
                self._do(self.client.disconnect(), 10)
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)
