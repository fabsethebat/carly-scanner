"""CarlyBleTransport against a fake Bleak (no radio, no adapter)."""

import asyncio
from types import SimpleNamespace

import bleak
import pytest

from carly_scanner.core.session import Session
from carly_scanner.core.transport import carly_ble
from carly_scanner.core.transport.base import TransportError
from carly_scanner.core.transport.carly_ble import CarlyBleTransport, scan
from carly_scanner.core.transport.mock_elm import MockElm


def _adv(name, rssi, uuids=()):
    return (
        SimpleNamespace(name=name),
        SimpleNamespace(local_name=name, rssi=rssi, service_uuids=list(uuids)),
    )


async def test_scan_prefers_carly(monkeypatch):
    async def discover(timeout, return_adv):
        return {
            "AA:01": _adv("OBDII", -40),
            "AA:02": _adv("Carly Adapter", -80),
            "AA:03": _adv(None, -50, [carly_ble.SERVICE_UUID]),
            "AA:04": _adv("Headphones", -30),
        }

    monkeypatch.setattr(bleak.BleakScanner, "discover", staticmethod(discover))
    assert [a for a, _, _ in await scan()] == ["AA:02", "AA:03", "AA:01"]


async def test_scan_error_is_transport_error(monkeypatch):
    async def discover(timeout, return_adv):
        raise RuntimeError("org.bluez.Error.NotReady")

    monkeypatch.setattr(bleak.BleakScanner, "discover", staticmethod(discover))
    with pytest.raises(TransportError, match="bluetoothctl"):
        await scan()


class FakeClient:
    """Bridges GATT writes into a MockElm so the real ELM text protocol is exercised."""

    instances: list["FakeClient"] = []

    def __init__(self, address, disconnected_callback=None):
        self.address = address
        self.dc = disconnected_callback
        self.writes: list[bytes] = []
        self.elm = MockElm()
        self.notify_cb = None
        char = SimpleNamespace(
            uuid=carly_ble.CHAR_UUID, properties=["read", "write-without-response", "notify"]
        )
        self.services = SimpleNamespace(get_characteristic=lambda u: char)
        FakeClient.instances.append(self)

    async def connect(self):
        await self.elm.open()
        # forward the mock's output as BLE notifications
        self.elm._feed = lambda data: self.notify_cb(None, bytearray(data))

    async def start_notify(self, char, cb):
        self.notify_cb = cb

    async def write_gatt_char(self, char, data, response):
        assert not response  # write-without-response advertised
        self.writes.append(bytes(data))
        await self.elm.write(bytes(data))

    async def stop_notify(self, uuid):
        pass

    async def disconnect(self):
        await self.elm.close()


async def test_ble_session_over_fake_gatt(monkeypatch):
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    t = CarlyBleTransport("AA:BB:CC:DD:EE:FF")
    s = Session(t)
    info = await s.connect()
    assert info.protocol == 6
    r = await s.request(b"\x09\x02")
    assert r.messages[0].data.endswith(b"MOCK0VIN000E87001")
    fc = FakeClient.instances[-1]
    assert all(len(w) <= 20 for w in fc.writes)
    assert t.is_real  # BLE always counts as real hardware for the safety guard
    await s.close()


async def test_ble_disconnect_wakes_reader(monkeypatch):
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    t = CarlyBleTransport("AA:BB:CC:DD:EE:FF")
    s = Session(t, timeout=5.0)
    await s.connect()
    fc = FakeClient.instances[-1]
    fc.elm._handle = lambda line: ("", 0.0)  # adapter goes silent …
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, fc.dc, fc)  # … then the link drops
    t0 = loop.time()
    with pytest.raises(TransportError):
        await s.command("0100")
    assert loop.time() - t0 < 1.0
