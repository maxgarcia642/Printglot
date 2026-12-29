"""Every way Printglot can reach a printer."""
from __future__ import annotations

from ..errors import PrintglotError
from .base import Address, Sending, Transport
from .ble import BLE
from .canon import BJNP
from .network import LPD, SMB, Bluetooth, Socket
from .oldbus import AppleTalk, CommodoreBus
from .pickup import Pickup
from .ports import USB, File, Parallel, Serial
from .system import Queue
from .upload import FTP, OBEX, Mail


def _classes():
    from .ipp import IPP, IPPS
    return (IPP, IPPS, Socket, USB, LPD, Serial, Parallel, Bluetooth, BLE, OBEX, BJNP, FTP, SMB, AppleTalk, CommodoreBus, Mail, Pickup, Queue, File)


_ALIAS = {"tcp": "socket", "raw": "socket", "jetdirect": "socket", "hp": "socket", "lpr": "lpd", "rfcomm": "bluetooth",
          "bt": "bluetooth", "com": "serial", "lpt": "parallel", "http": "ipp", "https": "ipps", "windows": "queue",
          "cups": "queue", "opp": "obex", "mailto": "mail", "cloudprnt": "pickup", "pap": "appletalk", "iec": "cbm"}


def transports():
    return {c.scheme: c for c in _classes()}


def open_transport(uri: str) -> Transport:
    a = Address(uri)
    scheme = _ALIAS.get(a.scheme, a.scheme)
    cls = transports().get(scheme)
    if not cls:
        raise PrintglotError("Unknown connection type '%s://'. Choose one of: %s."
                             % (a.scheme[:20], ", ".join(transports())))
    return cls(a)


__all__ = ["Address", "Sending", "Transport", "open_transport", "transports"]
