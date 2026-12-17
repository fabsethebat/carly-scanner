"""Carly Universal adapter over Bluetooth Low Energy (Bleak).

The adapter exposes a transparent UART-style GATT service:
service 0xFFE0, characteristic 0xFFE1 (write + notify). It speaks plain
ELM327 v1.4 ASCII: commands end with ``\\r``, answers end with ``>``.

NOTE: the original ``carly_elm.py`` referenced in the build brief was not
present on disk; this transport was written from the documented parameters
(service/characteristic UUIDs, ELM327 ASCII framing). It has NOT been run
against the real adapter during the autonomous build.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from carly_scanner.core.transport.base import Transport, TransportError

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

log = logging.getLogger(__name__)

SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHAR_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
NAME_HINTS = ("carly", "obd", "elm", "vlink", "ios-vlink")


async def scan(timeout: float = 6.0) -> list[tuple[str, str, int | None]]:
    """Return ``(address, name, rssi)`` for devices advertising 0xFFE0 or a likely name."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    out: list[tuple[str, str, int | None]] = []
    for addr, (dev, adv) in found.items():
        name = dev.name or adv.local_name or ""
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        if SERVICE_UUID in uuids or any(h in name.lower() for h in NAME_HINTS):
            out.append((addr, name, adv.rssi))
    out.sort(key=lambda t: -(t[2] or -999))
    return out


class CarlyBleTransport(Transport):
    is_real = True
    name = "carly-ble"

    def __init__(self, address: str | None = None, *, scan_timeout: float = 6.0) -> None:
        super().__init__()
        self.address = address
        self.scan_timeout = scan_timeout
        self._client: BleakClient | None = None
        self._char: BleakGATTCharacteristic | None = None
        self._chunk = 20
        self._write_response = False
        self.on_disconnect: list[Callable[[], None]] = []

    async def open(self) -> None:
        from bleak import BleakClient

        if not self.address:
            devices = await scan(self.scan_timeout)
            if not devices:
                raise TransportError("no Carly/ELM BLE adapter found (is it plugged in and awake?)")
            self.address = devices[0][0]
            log.info("auto-selected %s (%s)", devices[0][1], self.address)
        client = BleakClient(self.address, disconnected_callback=self._on_disconnect)
        try:
            await client.connect()
        except Exception as e:  # bleak raises several backend-specific types
            raise TransportError(f"BLE connect to {self.address} failed: {e}") from e
        char = client.services.get_characteristic(CHAR_UUID)
        if char is None:
            await client.disconnect()
            raise TransportError("characteristic 0xFFE1 not found on device")
        props = set(char.properties)
        self._write_response = "write-without-response" not in props
        # Payload per write: ATT MTU - 3. Stay at 20 unless the stack reports more.
        mtu = getattr(client, "mtu_size", 23) or 23
        self._chunk = max(20, min(180, mtu - 3))
        await client.start_notify(char, self._on_notify)
        self._client = client
        self._char = char
        self._closed = False

    def _on_notify(self, _sender: object, data: bytearray) -> None:
        self._feed(bytes(data))

    def _on_disconnect(self, _client: object) -> None:
        self._closed = True
        for cb in list(self.on_disconnect):
            try:
                cb()
            except Exception:  # never let a UI callback kill the BLE thread
                log.exception("disconnect callback failed")

    async def _write(self, data: bytes) -> None:
        if self._client is None or self._char is None:
            raise TransportError("not connected")
        try:
            for i in range(0, len(data), self._chunk):
                await self._client.write_gatt_char(
                    self._char, data[i : i + self._chunk], response=self._write_response
                )
        except Exception as e:
            raise TransportError(f"BLE write failed: {e}") from e

    async def close(self) -> None:
        self._closed = True
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.stop_notify(CHAR_UUID)
            with contextlib.suppress(Exception):
                await client.disconnect()
