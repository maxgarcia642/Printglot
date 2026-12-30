"""Real printers that speak IPP."""
from __future__ import annotations

from typing import Any, Dict

from ..errors import SendFailed, Unreachable
from .base import Sending, Transport, pieces


class IPP(Transport):
    scheme = "ipp"
    title = "Network, IPP (AirPrint, IPP Everywhere, Mopria)"
    takes_ticket = True              # copies, sides and paper travel beside the document

    def __init__(self, a):
        super().__init__(a)
        a.need_host()

    def client(self, caps: Dict[str, Any] = None):
        from ..ipp.client import IppClient
        return IppClient(self.address.uri, (caps or {}).get("certificate"))

    def device_id(self):
        from ..errors import PrintglotError
        from ..ipp.client import capabilities
        try:
            return capabilities(self.client().attributes()).get("device_id") or None
        except PrintglotError:
            return None

    def print_again(self, make_chunks, ctx: Sending, caps: Dict[str, Any]) -> None:
        cl = self.client(caps)
        # A printer that cannot count copies gets the whole job once for each.
        can_count = caps.get("copies", 1)
        times = 1 if isinstance(can_count, int) and can_count > 1 else max(1, min(ctx.job.copies, 999))
        for n in range(times):
            try:
                job_id = cl.print_job(lambda: pieces(make_chunks()), ctx.content_type, ctx.job, caps, ctx)
            except Unreachable as e:
                if n == 0:
                    raise
                raise SendFailed("The printer stopped answering after copy %d of %d. %s" % (n, times, e))
            cl.watch(job_id, ctx)

    def send(self, chunks, ctx):
        data = list(chunks)
        self.print_again(lambda: iter(data), ctx, {})


class IPPS(IPP):
    scheme = "ipps"
    title = "Network, secure IPP"
