"""Jobs for printers that answer back.

Most printers take a stream of bytes and say nothing.  Many pocket printers want a
conversation instead: one message, an answer, the next message.  A language says so
with a Step, a piece of the job that knows what to wait for.  Connections that can
listen do wait; for every other one, and in a file, a Step is just its bytes.
"""
from __future__ import annotations

import time
from typing import Callable, Iterable, Optional

from .errors import SendFailed


class Step(bytes):
    """Bytes that go out in one piece, and what has to happen before more are sent.

    wait     looks at everything heard since the step went out and says whether that is the
             answer.  It raises a PrintglotError when the printer reports a problem.
    timeout  how long to wait, in seconds.
    need     True stops the job when no answer comes; False carries on.
    again    asks once more every so many seconds, for questions such as "are you done?"
    pause    seconds of quiet afterwards, for printers that cannot say when they are ready.
    lane     "data" for the second channel some Bluetooth printers have for pictures.
    """
    wait: Optional[Callable[[bytes], bool]]

    def __new__(cls, data: bytes, wait=None, timeout: float = 5.0, need: bool = False, again: float = 0.0,
                pause: float = 0.0, lane: str = "") -> "Step":
        self = super().__new__(cls, data)
        self.wait, self.timeout, self.need, self.again, self.pause, self.lane = wait, timeout, need, again, pause, lane
        return self


def in_turns(chunks: Iterable[bytes], pour: Callable[[Iterable[bytes]], None], read: Callable[[float], bytes], ctx) -> None:
    """Send a job in which some pieces wait for an answer.

    pour(chunks) sends a stretch of the job.  read(seconds) gives what the printer says within that time, or b"".
    """
    rest = iter(chunks)
    stop = []

    def stretch():
        for c in rest:
            yield c                              # a step goes out with the stretch that it ends
            if isinstance(c, Step) and (c.wait or c.pause):
                stop.append(c)
                return

    while True:
        stop.clear()
        pour(stretch())
        if not stop:
            return
        _listen(stop[0], pour, read, ctx)


def _listen(step: Step, pour, read, ctx) -> None:
    heard = b""
    start = asked = time.monotonic()
    while step.wait:
        ctx.check()
        heard += read(0.1)
        if step.wait(heard):
            break
        now = time.monotonic()
        if now - start > step.timeout:
            if step.need:
                raise SendFailed("The printer stopped answering. Check that it is on, close by and has paper.")
            break
        if step.again and now - asked > step.again:
            asked = now
            pour([bytes(step)])
    if step.pause:
        time.sleep(step.pause)
