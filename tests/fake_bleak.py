"""A stand-in for the bleak library: one device, its channels, and a printer that answers.

It lets the Bluetooth Low Energy code run without a radio.  It shows that the right bytes go to
the right channel in pieces that fit, not that a real radio link works.
"""
import asyncio
import types


class Channel:
    def __init__(self, uuid, properties, size=20):
        self.uuid, self.properties, self.max_write_without_response_size = uuid, properties, size


class Service:
    def __init__(self, uuid, characteristics):
        self.uuid, self.characteristics = uuid, characteristics


class Device:
    def __init__(self, address, name, services, printer, lanes=None, pause_after=0):
        self.address, self.name, self.services, self.printer = address, name, services, printer
        self.lanes = lanes or {}
        self.pause_after, self.held, self.while_held = pause_after, False, 0
        self.pieces, self.connected, self.broken = [], 0, False


class Advert:
    def __init__(self, name, uuids):
        self.local_name, self.service_uuids = name, uuids


def module(devices):
    """Something that can stand in sys.modules['bleak']."""
    m = types.ModuleType("bleak")

    class BleakScanner:
        @staticmethod
        async def discover(timeout=5.0, return_adv=False):
            return {d.address: (d, Advert(d.name, [s.uuid for s in d.services])) for d in devices}

        @staticmethod
        async def find_device_by_filter(match, timeout=10.0):
            for d in devices:
                if match(d, Advert(d.name, [s.uuid for s in d.services])):
                    return d
            return None

    class BleakClient:
        def __init__(self, device, timeout=10.0):
            self.d, self.heard, self.services = device, None, None

        async def connect(self):
            if self.d.broken:
                raise OSError("no link")
            self.d.connected += 1
            self.services = self.d.services

        async def disconnect(self):
            self.d.connected -= 1

        async def start_notify(self, channel, callback):
            self.heard = callback

        async def write_gatt_char(self, channel, data, response=None):
            assert ("write" if response else "write-without-response") in channel.properties
            assert len(data) <= (512 if response else channel.max_write_without_response_size)
            d = self.d
            d.while_held += d.held
            d.pieces.append((channel.uuid[4:8], bytes(data)))
            answer = d.printer.hear(bytes(data), d.lanes.get(channel.uuid, ""))
            loop = asyncio.get_running_loop()
            if answer and self.heard:                    # in pieces of 20, as a small radio does it
                for i in range(0, len(answer), 20):
                    loop.call_later(0.01, self.heard, channel, bytearray(answer[i:i + 20]))
            if d.pause_after and len(d.pieces) == d.pause_after:
                def tell(wait):
                    d.held = wait
                    self.heard(channel, bytearray(bytes.fromhex("5178ae010100" + ("1070" if wait else "0000") + "ff")))
                tell(True)
                loop.call_later(0.6, tell, False)
    m.BleakScanner, m.BleakClient = BleakScanner, BleakClient
    return m
