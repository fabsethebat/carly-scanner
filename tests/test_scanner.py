import json

import pytest

from carly_scanner.core.logstore import list_sessions, read_session
from carly_scanner.core.safety import BlockedCommand
from carly_scanner.core.transport.mock_elm import MockElm
from carly_scanner.scanner import Scanner
from tests.conftest import RealLikeMock


async def test_full_flow_and_logs(tmp_path):
    sc = Scanner(MockElm(), log_dir=tmp_path)
    await sc.connect()
    assert sc.gauge_pids()[:2] == [0x0C, 0x0D]
    res = await sc.full_scan()
    p171 = next(d for d in res.dtcs if d.code == "P0171")
    assert p171.known and "Lean" in p171.text
    assert res.readiness[0x7E8].mil_on
    vals = await sc.read_live(sc.gauge_pids())
    assert len(vals) == len(sc.gauge_pids())
    await sc.close()
    files = list_sessions(tmp_path)
    assert len(files) == 1
    types = [r["type"] for r in read_session(files[0])]
    for t in (
        "session_start",
        "vehicle_info",
        "dtc_snapshot",
        "readiness",
        "freeze_frame",
        "session_end",
    ):
        assert t in types
    for line in files[0].read_text().splitlines():
        json.loads(line)


async def test_clear_on_mock(tmp_path):
    m = MockElm()
    sc = Scanner(m, log_dir=tmp_path)
    await sc.connect()
    assert sc.can_clear
    assert await sc.clear_dtcs()
    left = await sc.read_dtcs()
    assert [(d.code, d.status) for d in left] == [("P0171", "permanent")]
    assert "04" in m.sent
    await sc.close()


async def test_clear_refused_on_real_without_flag(tmp_path):
    m = RealLikeMock()
    sc = Scanner(m, log_dir=tmp_path)
    await sc.connect()
    assert not sc.can_clear
    with pytest.raises(BlockedCommand):
        await sc.clear_dtcs()
    assert "04" not in m.sent
    await sc.close()


async def test_no_logs_flag(tmp_path):
    sc = Scanner(MockElm(), log_dir=tmp_path, write_logs=False)
    await sc.connect()
    await sc.read_dtcs()
    await sc.close()
    assert list_sessions(tmp_path) == []
