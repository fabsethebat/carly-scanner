"""Session-level guard: payloads are judged together with the addressing mode.

With header 0x6xx and no ATCEA the ELM sends [PCI, payload...]; a BMW module
expecting extended addressing reads [addr, PCI, service...], so the stateless
whitelist would check the wrong byte. These tests pin that down.
"""

import pytest

from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.session import Session
from carly_scanner.core.transport.base import TransportError
from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.profiles.bmw import BmwDcan

# "02 11 01" passes the stateless whitelist as OBD mode 02 (freeze frame),
# but a module would execute 0x11 01 = ECUReset (hard reset).
SHIFTED_ECU_RESET = "021101"


class DropMock(MockElm):
    """Swallows one command (simulates a lost response)."""

    def __init__(self, drop: str):
        super().__init__()
        self.drop = drop

    def _handle(self, line):
        if line == self.drop:
            return "", 0.0
        return super()._handle(line)


@pytest.mark.parametrize("use_real", [False, True])
async def test_shifted_payload_blocked(use_real, real_like_mock):
    m = real_like_mock if use_real else MockElm()
    s = Session(m)
    await s.connect()
    await s.set_header("6F1")
    assert s._cea == ""
    m.sent.clear()
    for cmd in (SHIFTED_ECU_RESET, "3E00", "190204"):
        with pytest.raises(BlockedCommand, match="extended address"):
            await s.command(cmd)
    assert m.sent == []
    assert sum(e.kind == "blocked" for e in s.raw.entries) == 3
    await s.close()


async def test_shifted_payload_blocked_when_header_set_raw(session, mock):
    """The cache follows AT commands sent directly, not only via set_header()."""
    await session.command("ATSH6F1")
    assert session._header == "6F1"
    mock.sent.clear()
    with pytest.raises(BlockedCommand):
        await session.command(SHIFTED_ECU_RESET)
    assert mock.sent == []


async def test_normal_dcan_path_still_works(session, mock):
    await session.at("ATSH6F1")
    await session.at("ATCEA29")
    await session.set_receive_filter("629")
    r = await session.request(b"\x3e\x00", ext_addressing=True)
    assert r.messages and r.messages[0].data == b"\x7e\x00"
    assert mock.sent[-1] == "3E00"
    # the BMW profile takes the same path
    probes = await BmwDcan(session).scan([0x29, 0x60])
    assert all(p.present for p in probes)


async def test_turning_cea_off_under_6f1_blocks_again(session, mock):
    await session.set_header("6F1")
    await session.set_ext_address(0x29)
    await session.request(b"\x3e\x00", ext_addressing=True)
    await session.set_ext_address(None)
    with pytest.raises(BlockedCommand):
        await session.command("3E00")


async def test_obd_addressing_after_bmw_is_allowed(session):
    await session.set_header("6F1")
    await session.set_ext_address(0x12)
    await session.obd_addressing()
    assert session._header == "7DF" and session._cea == ""
    r = await session.request(b"\x01\x0d")
    assert r.messages


@pytest.mark.parametrize("reset", ["ATD", "ATZ", "ATWS"])
async def test_cache_reset_after_adapter_reset(reset, session, mock):
    await session.set_timeout_ms(200)
    await session.set_header("6F1")
    await session.set_ext_address(0x12)
    await session.set_receive_filter("612")
    await session.set_flow_control("6F1", "12300000")
    assert session._fc == "1"

    await session.at(reset, timeout=4.0)
    assert session._header == ""
    assert session._cea == ""
    assert session._cra == ""
    assert session._fc == "0"
    assert session._fc_header is None and session._fc_data is None
    assert session._st is None

    # Nothing is skipped as "already set": every command is re-sent.
    mock.sent.clear()
    await session.set_timeout_ms(200)
    await session.set_header("6F1")
    await session.set_receive_filter("612")
    await session.set_flow_control("6F1", "12300000")
    assert mock.sent == ["ATST32", "ATSH6F1", "ATCRA612", "ATFCSH6F1", "ATFCSD12300000", "ATFCSM1"]
    # ...and the extended address is gone, so a payload under 6F1 is refused.
    with pytest.raises(BlockedCommand):
        await session.command("3E00")


async def test_unanswered_atsh_makes_header_unknown_and_blocks():
    m = DropMock("ATSH6F1")
    s = Session(m, timeout=0.2)
    await s.connect()
    with pytest.raises(TransportError):
        await s.set_header("6F1")
    assert s._header is None  # the adapter may or may not have applied it
    m.sent.clear()
    with pytest.raises(BlockedCommand, match="header unknown"):
        await s.command(SHIFTED_ECU_RESET)
    assert m.sent == []
    # recovering to a known header re-enables OBD requests
    await s.obd_addressing()
    assert (await s.request(b"\x01\x0d")).messages
    await s.close()


async def test_29bit_and_7xx_headers_unaffected(session):
    await session.set_header("7E0")
    assert (await session.request(b"\x01\x0d")).messages
    await session.set_header("DA12F1")  # 29-bit physical: no 0x6xx shift issue
    await session.command("0100")  # not blocked (mock just answers NO DATA)
