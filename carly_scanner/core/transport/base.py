"""Transport interface: a byte pipe to an ELM327-compatible adapter.

Transports only move bytes. Framing on the ELM ``>`` prompt is done here in the
base class so every transport (BLE, serial, TCP, mock) behaves identically.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod

PROMPT = b">"


class TransportError(Exception):
    """Raised when the underlying link fails or times out."""


class Transport(ABC):
    #: True when this transport talks to physical hardware. The safety guard
    #: uses this to decide what may be sent (e.g. mode 04 is mock-only by default).
    is_real: bool = True
    name: str = "transport"

    def __init__(self) -> None:
        self._buf = bytearray()
        self._data_event = asyncio.Event()
        self._closed = False

    # -- implemented by subclasses ---------------------------------------
    @abstractmethod
    async def open(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def _write(self, data: bytes) -> None: ...

    # -- shared machinery -----------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed

    def _feed(self, data: bytes) -> None:
        """Called by subclasses whenever bytes arrive from the adapter."""
        if data:
            self._buf.extend(data)
            self._data_event.set()

    def describe(self) -> str:
        """Human readable identity for status lines and logs."""
        return self.name

    def _mark_closed(self) -> None:
        """Subclasses call this on close and when the link drops; wakes any
        waiting reader so it fails at once instead of waiting out its timeout."""
        self._closed = True
        self._data_event.set()

    def _mark_open(self) -> None:
        """Subclasses call this when (re)opened: bytes left over from a previous
        connection (e.g. half of a multi-frame answer) must not be read as the
        answer to the first command of the new one."""
        self._buf.clear()
        self._data_event.clear()
        self._closed = False

    def discard_input(self) -> bytes:
        """Drop anything buffered (stale bytes from a previous timeout)."""
        stale = bytes(self._buf)
        self._buf.clear()
        self._data_event.clear()
        return stale

    async def drain(self, quiet: float = 0.1, max_wait: float = 0.5) -> bytes:
        """Discard input until the link has been quiet for ``quiet`` seconds
        (at most ``max_wait``). Used right after opening: an adapter may still
        be printing the answer to a command from the previous connection."""
        loop = asyncio.get_running_loop()
        end = loop.time() + max_wait
        dropped = bytearray(self.discard_input())
        while not self._closed and loop.time() < end:
            try:
                async with asyncio.timeout(min(quiet, max(0.0, end - loop.time()))):
                    await self._data_event.wait()
            except TimeoutError:
                break  # quiet
            dropped += self.discard_input()
        return bytes(dropped)

    async def write(self, data: bytes) -> None:
        if self._closed:
            raise TransportError(f"{self.name}: transport is closed")
        await self._write(data)

    async def read_until_prompt(self, timeout: float) -> bytes:
        """Return everything up to (not including) the next ``>`` prompt."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if self._closed and PROMPT not in self._buf:
                raise TransportError(f"{self.name}: connection closed")
            idx = self._buf.find(PROMPT)
            if idx >= 0:
                out = bytes(self._buf[:idx])
                del self._buf[: idx + 1]
                if not self._buf:
                    self._data_event.clear()
                return out
            self._data_event.clear()
            remaining = deadline - loop.time()
            if remaining <= 0:
                partial = bytes(self._buf)
                raise TransportError(f"{self.name}: timeout waiting for '>' (got {partial!r})")
            # asyncio.timeout, not wait_for: on Python 3.11 wait_for can swallow a
            # cancellation that arrives as the wait completes, leaving a
            # "cancelled" caller reading on (and holding the session lock).
            try:
                async with asyncio.timeout(remaining):
                    await self._data_event.wait()
            except TimeoutError:
                continue
