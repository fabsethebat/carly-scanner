import asyncio

import pytest

from carly_scanner.core.isotp import EcuMessage
from carly_scanner.core.obd2 import Obd2
from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.core.uds import interpret, uds_status_text
from carly_scanner.profiles.bmw import BmwDcan, stubs
from carly_scanner.profiles.bmw.modules import FULL_SCAN, module_name
from carly_scanner.scanner import Scanner


def test_interpret_skips_response_pending():
    msgs = [EcuMessage(0x612, bytes.fromhex("7F1978")), EcuMessage(0x612, bytes.fromhex("5902FF"))]
    r = interpret(b"\x19\x02\xff", msgs, [])
    assert r.ok and r.data == bytes.fromhex("5902FF")


def test_interpret_nrc():
    r = interpret(b"\x22\xf1\x90", [EcuMessage(0x612, bytes.fromhex("7F2231"))], [])
    assert not r.ok and r.nrc == 0x31 and "requestOutOfRange" in r.describe()


def test_interpret_no_response():
    r = interpret(b"\x3e\x00", [], ["NO DATA"])
    assert not r.responded and r.describe() == "NO DATA"


def test_status_bits():
    assert uds_status_text(0x09) == "testFailed, confirmedDTC"
    assert uds_status_text(0) == "—"


def test_every_name_unverified_until_confirmed():
    for a in FULL_SCAN:
        name, verified = module_name(a)
        assert not verified and "UVERIFICERET" in name


@pytest.mark.parametrize("fn", [stubs.cbs_reset, stubs.coding_write, stubs.adaptation_reset])
def test_write_stubs_refuse(fn):
    with pytest.raises(stubs.NotImplementedWrite, match="IKKE IMPLEMENTERET"):
        fn()


async def test_scan_and_dtcs(session, mock):
    b = BmwDcan(session)
    present = [p.addr for p in await b.scan(FULL_SCAN) if p.present]
    assert present == [0x12, 0x18, 0x29, 0x40, 0x60]
    res = {m.addr: m for m in await b.read_all(present)}
    assert res[0x12].dialect == "KWP 0x18"
    assert [d.code_hex for d in res[0x12].dtcs] == ["2A8F", "2ED8"]
    assert res[0x60].dialect == "UDS 0x19"
    assert [d.code_hex for d in res[0x60].dtcs] == ["930000", "931100"]
    assert res[0x18].dtcs == [] and res[0x18].error is None
    # addressing restored for OBD afterwards
    assert mock.sent[-4:] == ["ATCEA", "ATCRA", "ATFCSM0", "ATSH7DF"]
    # only read-type services were ever sent
    payloads = [c for c in mock.sent if not c.startswith("AT")]
    assert {p[:2] for p in payloads} <= {"01", "02", "03", "07", "09", "0A", "3E", "19", "18", "1A"}


async def test_probe_skips_flow_control(session, mock):
    b = BmwDcan(session)
    mock.sent.clear()
    await b.scan([0x12, 0x29])
    assert not any(c.startswith("ATFCSD") for c in mock.sent)


async def test_no_race_between_live_poll_and_bmw(session):
    """Live polling running concurrently must never see BMW addressing or vice versa."""
    obd = Obd2(session)
    await obd.discover_pids()
    b = BmwDcan(session)
    stop = asyncio.Event()
    bad: list[str] = []

    async def poll():
        while not stop.is_set():
            vals = await obd.read_pids([0x0C, 0x0D])
            if {v.pid for v in vals} != {0x0C, 0x0D}:
                bad.append("live read lost values")
            await asyncio.sleep(0)

    task = asyncio.create_task(poll())
    for _ in range(3):
        res = await b.read_all([0x12, 0x60])
        if any(m.error for m in res):
            bad.append("bmw read failed")
    stop.set()
    await task
    assert bad == []


async def test_scanner_bmw_logs(tmp_path):
    sc = Scanner(MockElm(), log_dir=tmp_path)
    await sc.connect()
    await sc.bmw_scan()
    mods = await sc.bmw_read_dtcs()
    assert len(mods) == 5
    await sc.close()
    text = next(tmp_path.glob("*.jsonl")).read_text()
    assert '"bmw_scan"' in text and '"bmw_dtcs"' in text and "UVERIFICERET" in text
