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

    try:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except Exception as e:  # BleakError, D-Bus errors when the adapter is powered off …
        raise TransportError(
            f"BLE scan failed: {e} (Bluetooth powered off? try: bluetoothctl power on)"
        ) from e
    ranked: list[tuple[int, int, str, str, int | None]] = []
    for addr, (dev, adv) in found.items():
        name = dev.name or adv.local_name or ""
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        has_service = SERVICE_UUID in uuids
        if has_service or any(h in name.lower() for h in NAME_HINTS):
            # Prefer devices that call themselves Carly, then ones advertising 0xFFE0,
            # then signal strength — so a neighbour's generic ELM isn't picked first.
            prio = 0 if "carly" in name.lower() else (1 if has_service else 2)
            ranked.append((prio, -(adv.rssi or -999), addr, name, adv.rssi))
    ranked.sort()
    return [(addr, name, rssi) for _, _, addr, name, rssi in ranked]


class CarlyBleTransport(Transport):
    is_real = True
    name = "carly-ble"

    def __init__(self, address: str | None = None, *, scan_timeout: float = 6.0) -> None:
        super().__init__()
        self.address = address
        self.scan_timeout = scan_timeout
        self._client: BleakClient | None = None
        self._char: BleakGATTCharacteristic | None = None
        self.device_name = ""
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
            self.device_name = devices[0][1]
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
        # Always 20-byte writes: many BLE-UART bridges drop data beyond the default
        # ATT payload even when a larger MTU is negotiated. ELM commands are < 20 bytes.
        self._chunk = 20
        try:
            await client.start_notify(char, self._on_notify)
        except Exception as e:
            with contextlib.suppress(Exception):
                await client.disconnect()
            raise TransportError(f"enable notifications on 0xFFE1 failed: {e}") from e
        self._client = client
        self._char = char
        self._closed = False

    def _on_notify(self, _sender: object, data: bytearray) -> None:
        self._feed(bytes(data))

    def _on_disconnect(self, _client: object) -> None:
        self._mark_closed()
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

    def describe(self) -> str:
        return f"{self.name} {self.address or '?'} {self.device_name}".strip()

    async def close(self) -> None:
        self._mark_closed()
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.stop_notify(CHAR_UUID)
            with contextlib.suppress(Exception):
                await client.disconnect()
