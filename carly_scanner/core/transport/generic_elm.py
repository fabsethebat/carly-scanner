"""Generic ELM327 transports: serial (USB / Bluetooth SPP rfcomm) and TCP (WiFi adapters)."""

from __future__ import annotations

import asyncio
import contextlib
import threading

from carly_scanner.core.transport.base import Transport, TransportError


class TcpElmTransport(Transport):
    """WiFi ELM327 clones usually listen on 192.168.0.10:35000."""

    is_real = True
    name = "elm-tcp"

    def __init__(self, host: str, port: int = 35000) -> None:
        super().__init__()
        self.host, self.port = host, port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task[None] | None = None

    async def open(self) -> None:
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), 5
            )
        except (OSError, TimeoutError) as e:
            raise TransportError(f"TCP connect {self.host}:{self.port} failed: {e}") from e
        self._closed = False
        self._task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        assert self._reader is not None
        while True:
            data = await self._reader.read(4096)
            if not data:
                self._mark_closed()
                return
            self._feed(data)

    async def _write(self, data: bytes) -> None:
        if self._writer is None:
            raise TransportError("not connected")
        self._writer.write(data)
        await self._writer.drain()

    async def close(self) -> None:
        self._closed = True
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._writer:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()


class SerialElmTransport(Transport):
    """Serial port (needs the optional ``pyserial`` dependency)."""

    is_real = True
    name = "elm-serial"

    def __init__(self, port: str, baudrate: int = 38400) -> None:
        super().__init__()
        self.port, self.baudrate = port, baudrate
        self._ser = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def open(self) -> None:
        try:
            import serial
        except ImportError as e:
            raise TransportError("pyserial is not installed: pip install pyserial") from e
        try:
            self._ser = serial.Serial(self.port, self.baudrate, timeout=0.05)
        except Exception as e:
            raise TransportError(f"open {self.port} failed: {e}") from e
        self._loop = asyncio.get_running_loop()
        self._closed = False
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        assert self._loop is not None
        while not self._closed and self._ser is not None:
            try:
                data = self._ser.read(256)
            except Exception:
                self._loop.call_soon_threadsafe(self._mark_closed)
                return
            if data:
                self._loop.call_soon_threadsafe(self._feed, data)

    async def _write(self, data: bytes) -> None:
        if self._ser is None:
            raise TransportError("not connected")
        await asyncio.to_thread(self._ser.write, data)

    async def close(self) -> None:
        self._closed = True
        if self._thread:
            await asyncio.to_thread(self._thread.join, 1.0)
        if self._ser is not None:
            with contextlib.suppress(Exception):
                self._ser.close()
