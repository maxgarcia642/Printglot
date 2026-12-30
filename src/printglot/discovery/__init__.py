"""Finding printers, and working out how to talk to them.

Discovery only ever makes a list.  Nothing is added until a person chooses it,
and nothing a printer says about itself is ever run, because announcements on a
network can come from anyone (that was the lesson of CVE-2024-47176).
"""
from __future__ import annotations

import re
import select
import socket
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from .. import guide, langs, mdns
from ..deviceid import HOST_BASED, best_language, clean, commands, make_and_model, parse
from ..errors import PrintglotError, Unreachable
from ..ipp.client import IppClient, capabilities, choose_language
from ..langs import external
from ..transports import ble, canon, open_transport
from ..transports.ports import usb_printers
from ..transports.system import system_queues
from . import snmp

USUAL = {"obex": ("jpeg", "small photo printers take pictures as JPEG files"),
         "mail": ("pdf", "printers with a mail address take PDF files"),
         "pickup": ("png", "Star CloudPRNT printers take PNG pictures")}
IPP_PATHS = ("/ipp/print", "/ipp/printer", "/ipp", "/ipp/lp", "/printers/printer", "/")


def _entry(name, uri, source, make_model="", language=None, why="", **extra) -> Dict[str, Any]:
    if extra.get("driver_needed"):                        # its format is private; is somebody's driver for it here?
        extra["installed_driver"] = external.borrowed(clean(make_model), extra.get("device", ""))[2]
        extra["advice"] = guide.find(make_model)["text"] if guide.lookup(make_model) else (
            "It uses a private format, so Printglot has to borrow a driver. Look for one with: printglot drivers MODEL")
    return dict({"name": clean(name) or "Printer", "uri": uri, "source": source, "make_model": clean(make_model),
                 "language": language, "why": why}, **extra)


# ---------------------------------------------------------------- one address at a time

def is_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False


def recognize(did: Dict[str, str]) -> Dict[str, Any]:
    """What a printer's introduction of itself adds up to.

    What the printer says about its languages comes first.  The guide fills in what it
    leaves out: a language when it names none, the settings its family needs, and whose
    driver to borrow when its format is private.
    """
    name = make_and_model(did) if did else ""
    said, why = best_language(did)
    out: Dict[str, Any] = {"language": said, "why": why, "settings": {}, "driver": "", "device": ""}
    known = guide.lookup(name) if name else None
    if not known:
        return out
    hosted = any(c in HOST_BASED for c in commands(did))
    private = not said and hosted
    unsure = (None, "pcl3", "pcl5") + (("pclm", "urf", "pwg") if known.known else ())
    if hosted and known.driver and said in (None, "pclm", "urf", "pwg") and external.driver_for(name):
        out["language"] = None                            # on a cable, a driver made for it is surer than a format meant for networks
    elif known.brand == "HP" and known.language in ("pcl3", "pcl3gui2") and said in unsure and not private:
        # HP's inkjets call their language plain "PCL", but they mean PCL 3.  Many also list formats meant for
        # printing over a network; on a cable, what HP's own driver sends is the safer choice.
        out.update(language=known.language, why="HP's own driver uses this language for this family")
    elif known.language and known.known and _hosted(said) and _hosted(known.language):
        # These printers call several formats by one name, so the model decides.
        out.update(language=known.language, why="%s printers of this family speak it" % known.brand)
    elif not said and known.language and not (private and not known.known):
        out.update(language=known.language, why="%s printers of this family speak it" % known.brand if known.known else
                   "most %s printers speak it" % known.brand)
    if out["language"] and out["language"] == known.language:
        out["settings"] = known.settings
    if not out["language"]:
        out["driver"], out["device"] = known.driver, known.device
        out["why"] = " ".join(x for x in (known.note, why if private else "") if x) or why
    return out


def _hosted(lang: Optional[str]) -> bool:
    return bool(lang) and langs.get(lang).group == "Host-based lasers"


def identify(uri: str) -> Dict[str, Any]:
    """Ask a printer what it is.  Returns make, language, reason and capabilities."""
    link = open_transport(uri)
    out: Dict[str, Any] = {"uri": uri, "make_model": "", "language": None, "why": "", "caps": {}, "options": {}}
    if link.scheme in ("ipp", "ipps"):
        cl = IppClient(uri)
        caps = capabilities(cl.attributes())
        if cl.seen_pin:
            caps["certificate"] = cl.seen_pin
        if cl.http == 10:
            caps["http"] = "1.0"
        lang, why, more = _or_by_name(*choose_language(caps), caps.get("device_id") or {}, caps["make_model"])
        out.update(make_model=caps["make_model"], language=lang, why=why, caps=caps,
                   duplex=len(caps["sides"]) > 1, location=caps["location"], **more)
        return out
    if link.scheme == "queue":
        out.update(language="system", why="it uses the driver this computer already has", make_model=link.name)
        return out
    if link.scheme == "file":
        out.update(language="pdf", why="files are saved as PDF", make_model="Folder")
        return out
    if link.scheme in USUAL:                              # it cannot be asked, but this road is made for one format
        out["language"], out["why"] = USUAL[link.scheme]
        return out
    did = link.device_id() or {}
    if not commands(did) and link.scheme in ("socket", "lpd"):
        got = snmp.get(link.host, [snmp.IEEE1284, snmp.HP_ID, snmp.DEVICE_DESCR, snmp.SYS_DESCR])
        for oid in (snmp.IEEE1284, snmp.HP_ID):
            more = parse(got.get(oid, b""))
            if commands(more):
                did = more
                break
        if not did:
            text = (got.get(snmp.DEVICE_DESCR) or got.get(snmp.SYS_DESCR) or b"").decode("latin-1")
            if text:
                did = {"MFG": "", "MDL": clean(text)}
    out["make_model"] = make_and_model(did) if did else ""
    got = recognize(did)
    out["language"], out["why"] = got["language"], got["why"]
    if re.search(r"colou?r", out["make_model"], re.I):    # "Color LaserJet"; PCL itself cannot say
        out["color"] = True
    for k, v in got["settings"].items():
        out[k] = v
    if got["driver"] or not got["language"] and any(c in HOST_BASED for c in commands(did)):
        out["driver_needed"], out["driver"], out["device"] = True, got["driver"], got["device"]
    return out


def probe(host: str) -> List[Dict[str, Any]]:
    """Try the usual doors on one computer or printer."""
    open_transport("socket://%s" % host)                  # checks that the name makes sense
    out = []
    with ThreadPoolExecutor(8) as pool:
        ports = dict(zip((631, 443, 9100, 515), pool.map(lambda p: is_open(host, p), (631, 443, 9100, 515))))
    if ports[631]:
        for path in IPP_PATHS:
            uri = "ipp://%s:631%s" % (host, path)
            try:
                i = identify(uri)
            except PrintglotError:
                continue
            out.append(_entry(i["make_model"], uri, "IPP", i["make_model"], i["language"], i["why"], **_borrow(i)))
            break
    if ports[9100]:
        i = identify("socket://%s:9100" % host)
        out.append(_entry(i["make_model"] or host, "socket://%s:9100" % host, "port 9100", i["make_model"],
                          i["language"], i["why"], **_borrow(i)))
    if ports[515] and not out:
        i = identify("lpd://%s/lp" % host)
        out.append(_entry(i["make_model"] or host, "lpd://%s/lp" % host, "LPD", i["make_model"], i["language"], i["why"], **_borrow(i)))
    if not out:
        try:                                              # an older PIXMA has none of these, but answers in Canon's own way
            canon.ask(host, canon.STATUS, tries=1, wait=0.7)
            i = identify("bjnp://%s" % host)
            out.append(_entry(i["make_model"] or host, "bjnp://%s" % host, "Canon BJNP", i["make_model"], i["language"], i["why"], **_borrow(i)))
        except PrintglotError:
            pass
    return out


def _borrow(i: Dict[str, Any]) -> Dict[str, Any]:
    return {"driver_needed": i.get("driver_needed", False), "driver": i.get("driver", ""), "device": i.get("device", "")}


# ---------------------------------------------------------------- the whole network

def _from_bonjour(f: mdns.Found) -> Optional[Dict[str, Any]]:
    host = f.addresses[0] if f.addresses else f.host.rstrip(".")
    if not host or not f.port or not re.match(r"^[\w.\-:]+$", host):
        return None
    t = f.txt
    model = t.get("ty") or t.get("product", "").strip("()")
    did = {"MFG": t.get("usb_mfg", ""), "MDL": t.get("usb_mdl", ""), "CMD": t.get("usb_cmd", "")}
    if f.type in ("_ipp._tcp", "_ipps._tcp"):
        rp = re.sub(r"[^\w./\-~%]", "", t.get("rp", "ipp/print")).lstrip("/")
        scheme = f.type[1:-5]
        uri = "%s://%s:%d/%s" % (scheme, host, f.port, rp)
        caps = {"formats": [x.strip() for x in t.get("pdl", "").split(",")],
                "urf": [x for x in t.get("urf", "").split(",") if x and x.lower() != "none"], "device_id": did}
        lang, why, more = _or_by_name(*choose_language(caps), did, model)
        return _entry(f.instance, uri, "Bonjour", model, lang, why, rank=0 if scheme == "ipp" else 1,
                      uuid=t.get("uuid", ""), host=host, **more)
    if f.type == "_pdl-datastream._tcp":
        lang, why = choose_language({"formats": [x.strip() for x in t.get("pdl", "").split(",")
                                                 if not x.startswith("image/")], "device_id": did})
        lang, why, more = _or_by_name(lang, why, did, model)
        return _entry(f.instance, "socket://%s:%d" % (host, f.port), "Bonjour", model, lang, why, rank=2, host=host, **more)
    if f.type == "_printer._tcp":
        lang, why, more = _or_by_name(*best_language(did), did, model)
        queue = re.sub(r"[^\w.\-/ ]", "", t.get("rp", "lp")) or "lp"
        return _entry(f.instance, "lpd://%s:%d/%s" % (host, f.port, quote(queue)), "Bonjour", model, lang, why,
                      rank=3, host=host, **more)
    return None


def _or_by_name(lang: Optional[str], why: str, did: Dict[str, str], model: str) -> Tuple[Optional[str], str, Dict[str, Any]]:
    """An announcement that names no language still has a name, and the guide may know it."""
    if lang and not _hosted(lang):
        return lang, why, {}
    got = recognize(did if did.get("MDL") else {"MDL": clean(model)})
    if lang and not got["language"]:
        return lang, why, {}
    return got["language"], got["why"], dict(got["settings"], driver=got["driver"], device=got["device"],
                                             driver_needed=not got["language"] and bool(got["driver"]))


def by_radio(seconds: float) -> List[Dict[str, Any]]:
    """Pocket printers that answer to a Bluetooth Low Energy scan."""
    out = []
    for e in ble.nearby(seconds):
        model = ble.model_of(e)
        if model:
            i = recognize({"MDL": model})
            out.append(_entry(e["name"] or model, "ble://" + e["address"], "Bluetooth", model, i["language"], i["why"], **_borrow(i)))
    return out


def ipp_over_usb() -> List[Dict[str, Any]]:
    """Printers that the ipp-usb service of Linux makes look like network printers of this computer."""
    out = []
    for port in range(60000, 60010) if sys.platform.startswith("linux") else ():
        if not is_open("127.0.0.1", port, 0.2):
            continue
        uri = "ipp://localhost:%d/ipp/print" % port
        try:
            i = identify(uri)
        except PrintglotError:
            continue
        out.append(_entry(i["make_model"], uri, "USB (ipp-usb)", i["make_model"], i["language"], i["why"], **_borrow(i)))
    return out


def wsd_hosts(addresses: Iterable[str], seconds: float = 2.0) -> List[str]:
    """Printers that only answer Windows' own discovery (WS-Discovery)."""
    ask = ('<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope" '
           'xmlns:wsa="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
           'xmlns:wsd="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
           'xmlns:wprt="http://schemas.microsoft.com/windows/2006/08/wdp/print"><soap:Header>'
           '<wsa:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</wsa:To>'
           '<wsa:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</wsa:Action>'
           '<wsa:MessageID>urn:uuid:%s</wsa:MessageID></soap:Header><soap:Body><wsd:Probe>'
           '<wsd:Types>wprt:PrintDeviceType</wsd:Types></wsd:Probe></soap:Body></soap:Envelope>' % uuid.uuid4()).encode()
    socks, found = [], []
    for ip in addresses:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            s.sendto(ask, ("239.255.255.250", 3702))
            socks.append(s)
        except OSError:
            s.close()
    end = time.monotonic() + seconds
    try:
        while socks and time.monotonic() < end:
            for s in select.select(socks, [], [], max(0, end - time.monotonic()))[0]:
                try:
                    d, who = s.recvfrom(65535)
                except OSError:
                    continue
                if b"ProbeMatch" in d and who[0] not in found:
                    found.append(who[0])
    finally:
        for s in socks:
            s.close()
    return found


def discover(seconds: float = 3.0, own_uuids: Iterable[str] = (), network: bool = True,
             local: bool = True) -> List[Dict[str, Any]]:
    """Everything that looks like a printer, best connection first, one line per printer."""
    out: List[Dict[str, Any]] = []
    own = {u.lower() for u in own_uuids}
    if network:
        addresses = mdns.local_addresses()
        with ThreadPoolExecutor(5) as pool:
            cn = pool.submit(canon.nearby, min(seconds, 1.5))
            a = pool.submit(mdns.browse, mdns.PRINTER_TYPES, seconds)
            b = pool.submit(snmp.broadcast, addresses, min(seconds, 2.0))
            w = pool.submit(wsd_hosts, addresses, min(seconds, 2.0))
            best: Dict[tuple, Dict[str, Any]] = {}
            for f in a.result():
                if f.txt.get("uuid", "").lower() in own and own:
                    continue
                e = _from_bonjour(f)
                if e:
                    key = (e["host"], e["name"].lower())
                    if key not in best or e["rank"] < best[key]["rank"]:
                        best[key] = e
            out += sorted(best.values(), key=lambda e: e["name"].lower())
            seen = {e["host"] for e in out}
            quiet = [h for h in dict.fromkeys(b.result() + w.result() + [str(c["host"]) for c in cn.result()])
                     if h not in seen and h not in addresses]
            for found in pool.map(probe, quiet[:32]):
                for e in found[:1]:
                    e["source"] = "SNMP, Windows or Canon discovery"
                    out.append(e)
    if local:
        for f in usb_printers():
            did = f["id"]
            model = make_and_model(did)
            i = recognize(did)
            out.append(_entry(model or "USB printer", f["uri"], "USB", model, i["language"], i["why"], driver=i["driver"], device=i["device"],
                              driver_needed=not i["language"] and (bool(i["driver"]) or any(c in HOST_BASED for c in commands(did)))))
        out += ipp_over_usb()
        out += by_radio(min(seconds, 4.0))
        for q in system_queues():
            if "printglot" in q.get("device", "").lower() or "/ipp/print/" in q.get("device", "") and ":8631" in q["device"]:
                continue
            out.append(_entry(q["name"], "queue://" + q["name"], "This computer", q.get("driver", ""), "system",
                              "it uses the driver this computer already has"))
    for e in out:
        e.pop("rank", None)
        if e["language"]:
            e["language_title"] = langs.get(e["language"]).title
    return out


__all__ = ["discover", "identify", "probe", "recognize", "Unreachable"]
