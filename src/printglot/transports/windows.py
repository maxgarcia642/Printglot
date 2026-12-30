"""Windows only: print queues, USB, parallel and serial ports through the Win32 API.

No vendor driver, pywin32 or administrator rights are needed.  USB printers are
opened through usbprint.sys, the USB printing driver that ships with Windows.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as W
from typing import Dict, List

from ..deviceid import parse
from ..errors import PrintglotError, SendFailed, Unreachable
from ..page import LONG_EDGE, SHORT_EDGE, JobOptions
from ..talk import in_turns
from .base import Sending, pieces

if os.name != "nt":                                      # pragma: no cover
    raise ImportError("this module only works on Windows")

_spool = ctypes.WinDLL("winspool.drv", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_gdi = ctypes.WinDLL("gdi32", use_last_error=True)
_setup = ctypes.WinDLL("setupapi", use_last_error=True)
ULONG_PTR = ctypes.c_size_t
INVALID = ctypes.c_void_p(-1).value


class PRINTER_INFO_2(ctypes.Structure):
    _fields_ = [("server", W.LPWSTR), ("name", W.LPWSTR), ("share", W.LPWSTR), ("port", W.LPWSTR),
                ("driver", W.LPWSTR), ("comment", W.LPWSTR), ("location", W.LPWSTR), ("devmode", ctypes.c_void_p),
                ("sepfile", W.LPWSTR), ("processor", W.LPWSTR), ("datatype", W.LPWSTR), ("parameters", W.LPWSTR),
                ("security", ctypes.c_void_p), ("attributes", W.DWORD), ("priority", W.DWORD),
                ("default_priority", W.DWORD), ("start", W.DWORD), ("until", W.DWORD), ("status", W.DWORD),
                ("jobs", W.DWORD), ("average_ppm", W.DWORD)]


class DOC_INFO_1(ctypes.Structure):
    _fields_ = [("name", W.LPWSTR), ("output", W.LPWSTR), ("datatype", W.LPWSTR)]


class DOCINFO(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("name", W.LPWSTR), ("output", W.LPWSTR), ("datatype", W.LPWSTR),
                ("type", W.DWORD)]


class DEVMODE(ctypes.Structure):
    """The public part of DEVMODEW, printer layout."""
    _fields_ = [("device", W.WCHAR * 32), ("spec", W.WORD), ("driver_version", W.WORD), ("size", W.WORD),
                ("extra", W.WORD), ("fields", W.DWORD), ("orientation", ctypes.c_short), ("paper", ctypes.c_short),
                ("length", ctypes.c_short), ("width", ctypes.c_short), ("scale", ctypes.c_short),
                ("copies", ctypes.c_short), ("source", ctypes.c_short), ("quality", ctypes.c_short),
                ("color", ctypes.c_short), ("duplex", ctypes.c_short)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG), ("planes", W.WORD), ("bits", W.WORD),
                ("compression", W.DWORD), ("image_size", W.DWORD), ("xppm", W.LONG), ("yppm", W.LONG),
                ("used", W.DWORD), ("important", W.DWORD)]


class GUID(ctypes.Structure):
    _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", ctypes.c_ubyte * 8)]


class INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("guid", GUID), ("flags", W.DWORD), ("reserved", ULONG_PTR)]


class DCB(ctypes.Structure):
    _fields_ = [("DCBlength", W.DWORD), ("BaudRate", W.DWORD), ("flags", W.DWORD), ("reserved", W.WORD),
                ("XonLim", W.WORD), ("XoffLim", W.WORD), ("ByteSize", W.BYTE), ("Parity", W.BYTE),
                ("StopBits", W.BYTE), ("XonChar", ctypes.c_char), ("XoffChar", ctypes.c_char),
                ("ErrorChar", ctypes.c_char), ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char),
                ("reserved1", W.WORD)]


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, args
    return fn


P = ctypes.POINTER
EnumPrinters = _sig(_spool.EnumPrintersW, W.BOOL, W.DWORD, W.LPWSTR, W.DWORD, ctypes.c_void_p, W.DWORD,
                    P(W.DWORD), P(W.DWORD))
OpenPrinter = _sig(_spool.OpenPrinterW, W.BOOL, W.LPWSTR, P(W.HANDLE), ctypes.c_void_p)
ClosePrinter = _sig(_spool.ClosePrinter, W.BOOL, W.HANDLE)
StartDocPrinter = _sig(_spool.StartDocPrinterW, W.DWORD, W.HANDLE, W.DWORD, ctypes.c_void_p)
StartPagePrinter = _sig(_spool.StartPagePrinter, W.BOOL, W.HANDLE)
WritePrinter = _sig(_spool.WritePrinter, W.BOOL, W.HANDLE, ctypes.c_void_p, W.DWORD, P(W.DWORD))
EndPagePrinter = _sig(_spool.EndPagePrinter, W.BOOL, W.HANDLE)
EndDocPrinter = _sig(_spool.EndDocPrinter, W.BOOL, W.HANDLE)
AbortPrinter = _sig(_spool.AbortPrinter, W.BOOL, W.HANDLE)
DocumentProperties = _sig(_spool.DocumentPropertiesW, W.LONG, W.HWND, W.HANDLE, W.LPWSTR, ctypes.c_void_p,
                          ctypes.c_void_p, W.DWORD)
CreateFile = _sig(_k32.CreateFileW, W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD,
                  W.HANDLE)
WriteFile = _sig(_k32.WriteFile, W.BOOL, W.HANDLE, ctypes.c_void_p, W.DWORD, P(W.DWORD), ctypes.c_void_p)
CloseHandle = _sig(_k32.CloseHandle, W.BOOL, W.HANDLE)
DeviceIoControl = _sig(_k32.DeviceIoControl, W.BOOL, W.HANDLE, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p,
                       W.DWORD, P(W.DWORD), ctypes.c_void_p)
GetCommState = _sig(_k32.GetCommState, W.BOOL, W.HANDLE, P(DCB))
ReadFile = _sig(_k32.ReadFile, W.BOOL, W.HANDLE, ctypes.c_void_p, W.DWORD, P(W.DWORD), ctypes.c_void_p)
SetCommTimeouts = _sig(_k32.SetCommTimeouts, W.BOOL, W.HANDLE, ctypes.c_void_p)
SetCommState = _sig(_k32.SetCommState, W.BOOL, W.HANDLE, P(DCB))
BuildCommDCB = _sig(_k32.BuildCommDCBW, W.BOOL, W.LPCWSTR, P(DCB))
CreateDC = _sig(_gdi.CreateDCW, W.HDC, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, ctypes.c_void_p)
DeleteDC = _sig(_gdi.DeleteDC, W.BOOL, W.HDC)
StartDoc = _sig(_gdi.StartDocW, ctypes.c_int, W.HDC, P(DOCINFO))
EndDoc = _sig(_gdi.EndDoc, ctypes.c_int, W.HDC)
AbortDoc = _sig(_gdi.AbortDoc, ctypes.c_int, W.HDC)
StartPage = _sig(_gdi.StartPage, ctypes.c_int, W.HDC)
EndPage = _sig(_gdi.EndPage, ctypes.c_int, W.HDC)
GetDeviceCaps = _sig(_gdi.GetDeviceCaps, ctypes.c_int, W.HDC, ctypes.c_int)
StretchDIBits = _sig(_gdi.StretchDIBits, ctypes.c_int, W.HDC, *([ctypes.c_int] * 8), ctypes.c_void_p,
                     ctypes.c_void_p, W.UINT, W.DWORD)
SetupDiGetClassDevs = _sig(_setup.SetupDiGetClassDevsW, W.HANDLE, P(GUID), W.LPCWSTR, W.HWND, W.DWORD)
SetupDiEnumDeviceInterfaces = _sig(_setup.SetupDiEnumDeviceInterfaces, W.BOOL, W.HANDLE, ctypes.c_void_p, P(GUID),
                                   W.DWORD, P(INTERFACE_DATA))
SetupDiGetDeviceInterfaceDetail = _sig(_setup.SetupDiGetDeviceInterfaceDetailW, W.BOOL, W.HANDLE, P(INTERFACE_DATA),
                                       ctypes.c_void_p, W.DWORD, P(W.DWORD), ctypes.c_void_p)
SetupDiDestroyDeviceInfoList = _sig(_setup.SetupDiDestroyDeviceInfoList, W.BOOL, W.HANDLE)

GENERIC_READ, GENERIC_WRITE, SHARE_RW, OPEN_EXISTING = 0x80000000, 0x40000000, 3, 3
IOCTL_USBPRINT_GET_1284_ID = 0x220034
# GUID_DEVINTERFACE_USBPRINT
USBPRINT = GUID(0x28D78FAD, 0x5A12, 0x11D1, (ctypes.c_ubyte * 8)(0xAE, 0x5B, 0x00, 0x00, 0xF8, 0x03, 0xA8, 0xC2))


# ---------------------------------------------------------------- queues

def queues() -> List[Dict[str, str]]:
    flags = 2 | 4                                        # local printers and network connections
    need, count = W.DWORD(), W.DWORD()
    EnumPrinters(flags, None, 2, None, 0, ctypes.byref(need), ctypes.byref(count))
    if not need.value:
        return []
    buf = ctypes.create_string_buffer(need.value)
    if not EnumPrinters(flags, None, 2, buf, need, ctypes.byref(need), ctypes.byref(count)):
        return []
    arr = ctypes.cast(buf, P(PRINTER_INFO_2))
    return [{"name": arr[i].name or "", "device": arr[i].port or "", "driver": arr[i].driver or ""}
            for i in range(count.value)]


def _open(name: str):
    h = W.HANDLE()
    if not OpenPrinter(name, ctypes.byref(h), None):
        raise Unreachable("This computer has no printer called '%s'." % name)
    return h


def write_queue(name: str, chunks, ctx: Sending) -> None:
    """Send printer-language data straight through an existing queue."""
    h = _open(name)
    try:
        info = DOC_INFO_1(ctx.job.title[:200] or "job", None, "RAW")
        if not StartDocPrinter(h, 1, ctypes.byref(info)):
            raise Unreachable("Windows refused to start the job on '%s'." % name)
        try:
            StartPagePrinter(h)
            for piece in pieces(chunks, 65536):
                ctx.check()
                data = bytes(piece)
                done = W.DWORD()
                ctx.begin()
                if not WritePrinter(h, data, len(data), ctypes.byref(done)) or done.value != len(data):
                    raise SendFailed("Windows stopped accepting the job for '%s'." % name)
                ctx.sent += len(data)
        except BaseException:
            AbortPrinter(h)
            raise
        EndPagePrinter(h)
        EndDocPrinter(h)
    finally:
        ClosePrinter(h)


_PAPER = {"na_letter_8.5x11in": 1, "na_ledger_11x17in": 3, "na_legal_8.5x14in": 5, "na_invoice_5.5x8.5in": 6,
          "na_executive_7.25x10.5in": 7, "iso_a3_297x420mm": 8, "iso_a4_210x297mm": 9, "iso_a5_148x210mm": 11,
          "na_number-10_4.125x9.5in": 20, "iso_dl_110x220mm": 27, "iso_c5_162x229mm": 28, "iso_a6_105x148mm": 70}


def _devmode(name: str, job: JobOptions):
    """The driver's own settings, adjusted for this job."""
    h = _open(name)
    try:
        size = DocumentProperties(None, h, name, None, None, 0)
        if size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        if DocumentProperties(None, h, name, buf, None, 2) < 0:                    # DM_OUT_BUFFER
            return None
        dm = ctypes.cast(buf, P(DEVMODE)).contents
        dm.copies = max(1, min(999, job.copies))
        dm.duplex = {LONG_EDGE: 2, SHORT_EDGE: 3}.get(job.sides, 1)
        dm.fields |= 0x100 | 0x1000
        if job.color in ("color", "monochrome"):
            dm.color = 2 if job.color == "color" else 1
            dm.fields |= 0x800
        paper = _PAPER.get(job.media or "")
        if paper:
            dm.paper, dm.orientation = paper, 1
            dm.fields |= 0x2 | 0x1
        DocumentProperties(None, h, name, buf, buf, 8 | 2)                         # DM_IN_BUFFER | DM_OUT_BUFFER
        return buf
    finally:
        ClosePrinter(h)


def print_pdf(name: str, path: str, ctx: Sending) -> None:
    """Draw a PDF through the maker's own Windows driver."""
    from ..media import from_size
    from ..render import Document, Target, fit_resolution
    dm = _devmode(name, ctx.job)
    dc = CreateDC("WINSPOOL", name, None, dm)
    if not dc:
        raise Unreachable("Windows could not open the printer '%s'." % name)
    try:
        cap = lambda i: GetDeviceCaps(dc, i)
        lx, ly = cap(88), cap(90)                                                   # dots per inch
        pw, ph, ox, oy = cap(110), cap(111), cap(112), cap(113)                     # sheet and unprintable edge
        if min(lx, ly, pw, ph) <= 0:
            raise PrintglotError("The driver for '%s' did not report its page size." % name)
        sheet = from_size(pw * 2540.0 / lx, ph * 2540.0 / ly)
        dpi = fit_resolution(min(300, lx), sheet)
        info = DOCINFO(ctypes.sizeof(DOCINFO), ctx.job.title[:200] or "job", None, None, 0)
        if StartDoc(dc, ctypes.byref(info)) <= 0:
            raise Unreachable("Windows refused to start the job on '%s'." % name)
        try:
            plain = JobOptions(title=ctx.job.title)
            with Document(path) as doc:
                for page in doc.pages(Target(dpi, dpi, "RGB", sheet), plain):
                    ctx.check()
                    img = page.image
                    stride = (img.width * 3 + 3) & ~3
                    data = img.tobytes("raw", "BGR", stride, -1)                    # bottom row first
                    head = BITMAPINFOHEADER(40, img.width, img.height, 1, 24, 0, len(data), 0, 0, 0, 0)
                    ctx.begin()
                    if StartPage(dc) <= 0:
                        raise SendFailed("Windows stopped accepting the job for '%s'." % name)
                    StretchDIBits(dc, -ox, -oy, pw, ph, 0, 0, img.width, img.height, data, ctypes.byref(head), 0,
                                  0x00CC0020)
                    if EndPage(dc) <= 0:
                        raise SendFailed("Windows stopped accepting the job for '%s'." % name)
                    ctx.sent += len(data)
        except BaseException:
            AbortDoc(dc)
            raise
        EndDoc(dc)
    finally:
        DeleteDC(dc)


# ---------------------------------------------------------------- USB, LPT and COM

def usb_printers() -> List[Dict[str, object]]:
    out: List[Dict[str, object]] = []
    devs = SetupDiGetClassDevs(ctypes.byref(USBPRINT), None, None, 0x12)            # present + interfaces
    if devs in (None, INVALID):
        return out
    try:
        i = 0
        while True:
            d = INTERFACE_DATA()
            d.size = ctypes.sizeof(INTERFACE_DATA)
            if not SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(USBPRINT), i, ctypes.byref(d)):
                break
            i += 1
            need = W.DWORD()
            SetupDiGetDeviceInterfaceDetail(devs, ctypes.byref(d), None, 0, ctypes.byref(need), None)
            if need.value < 8:
                continue
            buf = ctypes.create_string_buffer(need.value)
            ctypes.cast(buf, P(W.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if SetupDiGetDeviceInterfaceDetail(devs, ctypes.byref(d), buf, need, None, None):
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                out.append({"path": path, "id": _device_id(path)})
    finally:
        SetupDiDestroyDeviceInfoList(devs)
    return out


def _device_id(path: str) -> Dict[str, str]:
    h = CreateFile(path, GENERIC_READ | GENERIC_WRITE, SHARE_RW, None, OPEN_EXISTING, 0, None)
    if h in (None, INVALID):
        return {}
    try:
        buf = ctypes.create_string_buffer(1024)
        got = W.DWORD()
        if DeviceIoControl(h, IOCTL_USBPRINT_GET_1284_ID, None, 0, buf, 1024, ctypes.byref(got), None):
            return parse(buf.raw[:got.value])
        return {}
    finally:
        CloseHandle(h)


def _pour(h, chunks, ctx: Sending, size: int) -> None:
    for piece in pieces(chunks, size):
        data = bytes(piece)
        while data:
            ctx.check()
            done = W.DWORD()
            ctx.begin()
            ctx.waits()                                      # Windows comes back only when the printer has taken it all
            if not WriteFile(h, data, len(data), ctypes.byref(done), None):
                raise SendFailed("The printer was disconnected in the middle of the job.")
            ctx.sent += done.value
            data = data[done.value:]


def write_device(path: str, chunks, ctx: Sending) -> None:
    h = CreateFile(path, GENERIC_WRITE, SHARE_RW, None, OPEN_EXISTING, 0, None)
    if h in (None, INVALID):
        raise Unreachable("Windows could not open the printer port. Another program or driver may be using it.")
    try:
        _pour(h, chunks, ctx, 8192)
    finally:
        CloseHandle(h)


def write_serial(port, chunks, ctx: Sending) -> None:
    h = CreateFile("\\\\.\\" + port.path, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
    if h in (None, INVALID):
        raise Unreachable("%s is not available. Check the port number in Device Manager." % port.path)
    try:
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        GetCommState(h, ctypes.byref(dcb))
        text = "baud=%d parity=%s data=%d stop=%g" % (port.baud, port.parity.upper(), port.bits, port.stop)
        text += {"rtscts": " octs=on rts=hs xon=off", "xonxoff": " xon=on octs=off rts=on",
                 "none": " xon=off octs=off rts=on"}[port.flow]
        if not BuildCommDCB(text, ctypes.byref(dcb)) or not SetCommState(h, ctypes.byref(dcb)):
            raise PrintglotError("%s cannot use these serial settings." % port.path)

        def read(seconds: float) -> bytes:
            # Wait at most this long for the first byte, then take what has come.
            limits = (W.DWORD * 5)(0xFFFFFFFF, 0xFFFFFFFF, max(1, int(seconds * 1000)), 0, 0)
            buf, got = ctypes.create_string_buffer(4096), W.DWORD()
            if not SetCommTimeouts(h, limits) or not ReadFile(h, buf, len(buf), ctypes.byref(got), None):
                raise SendFailed("The printer was disconnected in the middle of the job.")
            return buf.raw[:got.value]
        in_turns(chunks, lambda part: _pour(h, part, ctx, 256), read, ctx)
    finally:
        CloseHandle(h)
