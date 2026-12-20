import asyncio

import pytest

from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import Session
from carly_scanner.core.transport.base import TransportError
from carly_scanner.core.transport.mock_elm import MockElm


async def test_init_sequence(mock):
    s = Session(mock)
    info = await s.connect()
    assert info.elm_version == "ELM327 v1.4"
    assert info.protocol == 6 and "CAN" in info.protocol_name
    assert mock.sent[:6] == ["ATZ", "ATE0", "ATL0", "ATS0", "ATH1", "ATAT1"]
    await s.close()


async def test_auto_protocol_detection():
    m = MockElm()
    s = Session(m, protocol="auto")
    info = await s.connect()
    assert info.protocol == 6
    assert "ATSP0" in m.sent
    await s.close()


async def test_header_cached(session, mock):
    mock.sent.clear()
    await session.set_header("7DF")
    await session.set_header("7DF")
    await session.set_header("7E0")
    assert [c for c in mock.sent if c.startswith("ATSH")] == ["ATSH7DF", "ATSH7E0"]


async def test_blocked_never_reaches_transport(real_like_mock):
    m = real_like_mock
    s = Session(m)
    await s.connect()
    m.sent.clear()
    for cmd in ("04", "2EF19001", "2701", "AT@BL", "ATBLUS"):
        with pytest.raises(BlockedCommand):
            await s.command(cmd)
    assert m.sent == []
    assert any(e.kind == "blocked" for e in s.raw.entries)
    await s.close()


async def test_byte_by_byte_fragmentation():
    m = MockElm(chunk=1)
    s = Session(m)
    await s.connect()
    r = await s.request(b"\x09\x02")
    assert r.messages[0].data.endswith(b"MOCK0VIN000E87001")
    await s.close()


class SilentMock(MockElm):
    """Swallows one specific command to simulate a lost response."""

    def __init__(self, drop: str):
        super().__init__()
        self.drop = drop

    def _handle(self, line):
        if line == self.drop:
            return "", 0.0
        return super()._handle(line)


async def test_timeout_does_not_resend(mock):
    m = SilentMock("0105")
    s = Session(m, timeout=0.2)
    await s.connect()
    m.sent.clear()
    with pytest.raises(TransportError):
        await s.command("0105")
    # recovery must NOT send a bare CR (ELM would repeat the last command)
    assert m.sent == ["0105"]
    # and the session keeps working afterwards
    r = await s.request(b"\x01\x0d")
    assert r.messages
    assert s.stats.timeouts == 1
    await s.close()


async def test_concurrent_commands_serialised(session):
    results = await asyncio.gather(*(session.request(bytes([1, p])) for p in (0x0C, 0x0D, 0x05)))
    pids = [r.messages[0].data[1] for r in results]
    assert pids == [0x0C, 0x0D, 0x05]


async def test_pretty_console(session):
    await session.request(b"\x01\x0d")
    rx = [e.text for e in session.raw.entries if e.kind == "rx"][-1]
    assert rx.startswith("7E8 03 41 0D")


async def test_closed_link_fails_fast():
    m = SilentMock("0105")
    s = Session(m, timeout=5.0)
    await s.connect()
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, m._mark_closed)
    t0 = loop.time()
    with pytest.raises(TransportError):
        await s.command("0105")
    assert loop.time() - t0 < 1.0


async def test_29bit_functional_header():
    m = MockElm()
    s = Session(m)
    await s.connect()
    s.header_len = 8
    s._header = None
    await s.obd_addressing()
    assert "ATSHDB33F1" in m.sent
    await s.close()


async def test_close_wakes_blocked_reader():
    """Closing must wake a reader at once (reconnect race on Python 3.11)."""
    m = SilentMock("0105")
    s = Session(m, timeout=5.0)
    await s.connect()
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, lambda: asyncio.ensure_future(m.close()))
    t0 = loop.time()
    with pytest.raises(TransportError, match="closed"):
        await s.command("0105")
    assert loop.time() - t0 < 1.0


async def test_reopen_drops_stale_bytes_from_old_connection():
    m = MockElm()
    s = Session(m)
    await s.connect()
    await s.close()
    m._feed(b"7E8100E410F3A4236F6\r")  # half a multi-frame answer, no prompt
    await s.connect()
    r = await s.request(b"\x01\x0d")
    assert r.messages and r.messages[0].data[:2] == b"\x41\x0d"
    assert not [e for e in s.raw.entries if e.kind == "error"]
    await s.close()


async def test_drain_discards_late_answer_after_open():
    m = MockElm()
    await m.open()
    loop = asyncio.get_running_loop()
    loop.call_later(0.02, m._feed, b"7E821053D04\r\r>")  # old answer arriving late
    dropped = await m.drain(quiet=0.1, max_wait=0.5)
    assert b"7E8" in dropped and m.discard_input() == b""
    await m.close()
