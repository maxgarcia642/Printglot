"""Runs each job in a process of its own.

The PDF engine (PDFium) cannot be used from two threads at once, and a damaged
document can crash it.  Separate processes let several printers draw pages at the
same time, and mean that a bad document spoils one job instead of the service.

The parent writes the order to the child's input and closes it.  The child answers
with lines of JSON: progress and, at the end, how it went.  To cancel, the parent
creates a file that the child looks for.  (The child must not wait for messages on
its input: on Windows, a thread waiting there freezes every library being loaded.)
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from typing import Callable, Optional

from . import errors
from .config import Printer
from .errors import Canceled, DocumentError, PrintglotError
from .page import JobOptions
from .transports import Sending

GRACE = 8.0                            # seconds a canceled job gets to stop by itself


def is_running(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)              # only enough access to ask whether it ended
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259                             # "still active"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


# ---------------------------------------------------------------- the parent's side

def run_job(printer: Printer, path: str, job: JobOptions, fmt: Optional[str], ctx: Sending,
            on_page: Callable[[int, Optional[int]], None]) -> None:
    """Like pipeline.print_file, but in another process.  Raises the same errors."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (root, env.get("PYTHONPATH"))))
    extra = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
    child = subprocess.Popen([sys.executable, "-m", "printglot.worker"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, **extra)
    finished = threading.Event()
    stop = path + ".stop"
    threading.Thread(target=_watch_cancel, args=(child, ctx, finished, stop), daemon=True).start()
    result = None
    try:
        order = {"printer": asdict(printer), "options": asdict(job), "path": path, "format": fmt, "stop": stop,
                 "parent": os.getpid()}
        try:
            child.stdin.write(json.dumps(order).encode())
            child.stdin.close()
        except OSError:
            pass                                    # it has already gone; the exit code tells
        for line in child.stdout:
            try:
                news = json.loads(line)
            except ValueError:
                continue
            ctx.sent = news.get("sent", ctx.sent)
            if "message" in news:
                ctx.report(news["message"])
            if "page" in news and not ctx.cancel.is_set():
                on_page(news["page"], news.get("total"))
            if "result" in news:
                result = news
        code = child.wait()
    finally:
        finished.set()
        _kill(child)
        for pipe in (child.stdin, child.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        if os.path.exists(stop):
            os.unlink(stop)
    if result is None:
        if ctx.cancel.is_set():
            raise Canceled("The job was canceled.")
        if ctx.sent:
            raise errors.SendFailed("Printing stopped unexpectedly part of the way through (code %s)." % code)
        raise DocumentError("This document could not be drawn: the page renderer stopped unexpectedly (code %s)." % code)
    if result["result"] != "ok":
        raise getattr(errors, result["result"], PrintglotError)(result.get("error") or "Printing failed.")


def _watch_cancel(child, ctx: Sending, finished: threading.Event, stop: str):
    while not finished.is_set():
        if ctx.cancel.wait(0.5):
            break
    if finished.is_set():
        return
    try:
        open(stop, "w").close()
    except OSError:
        pass
    if not finished.wait(GRACE):
        _kill(child)


def _kill(child):
    if child.poll() is not None:
        return
    try:
        if os.name == "nt":
            child.kill()
        else:
            os.killpg(child.pid, signal.SIGKILL)    # with any driver it started
    except OSError:
        pass
    child.wait()


# ---------------------------------------------------------------- the child's side

def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)                                   # nothing else may write into the conversation
    talk = threading.Lock()

    def say(**news):
        with talk:
            out.write(json.dumps(news) + "\n")
            out.flush()

    order = json.loads(sys.stdin.buffer.read())
    o = order["options"]
    o["page_ranges"] = [tuple(r) for r in o["page_ranges"]]
    job, printer = JobOptions(**o), Printer(**order["printer"])
    ctx = Sending(job=job, report=lambda message: say(message=message))

    def mind():
        last = turn = 0
        while True:
            time.sleep(0.3)
            turn += 1
            # stop when asked to, or when the service itself has gone
            if os.path.exists(order["stop"]) or (turn % 10 == 0 and not is_running(order["parent"])):
                ctx.cancel.set()
            if ctx.sent != last:
                last = ctx.sent
                say(sent=last)

    threading.Thread(target=mind, daemon=True).start()

    def on_page(n, total):
        ctx.check()
        say(page=n, total=total)

    from .pipeline import print_file
    try:
        print_file(printer, order["path"], job, order["format"], ctx, on_page)
        say(result="ok", sent=ctx.sent)
    except PrintglotError as e:
        say(result=type(e).__name__, error=str(e), sent=ctx.sent)
    except MemoryError:
        say(result="DocumentError", error="This document needs more memory than this computer has free.", sent=ctx.sent)
    except Exception as e:
        say(result="PrintglotError", sent=ctx.sent,
            error="Something went wrong inside Printglot (%s: %s)." % (type(e).__name__, str(e)[:200]))
    out.flush()
    os._exit(0)                                     # do not wait for the listening thread


if __name__ == "__main__":
    sys.exit(main())
