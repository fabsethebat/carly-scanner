import pytest

from carly_scanner.core.obd2 import (
    Obd2,
    decode_dtc,
    decode_pid,
    decode_readiness,
    parse_dtc_payload,
)
from carly_scanner.data.dtc_generic import describe


@pytest.mark.parametrize(
    "pid,data,expected",
    [
        (0x0C, "1AF8", 1726.0),
        (0x0D, "32", 50.0),
        (0x05, "7B", 83.0),
        (0x04, "FF", 100.0),
        (0x06, "80", 0.0),
        (0x07, "00", -100.0),
        (0x0E, "80", 0.0),
        (0x10, "0190", 4.0),
        (0x42, "3A98", 15.0),
        (0x3C, "1964", 610.0),
        (0x1F, "0102", 258.0),
        (0x5C, "5A", 50.0),
        (0x5E, "0064", 5.0),
    ],
)
def test_pid_formulas(pid, data, expected):
    v = decode_pid(pid, bytes.fromhex(data))
    assert v.value == pytest.approx(expected)


def test_unknown_pid_is_raw_not_guessed():
    v = decode_pid(0x9A, b"\x12\x34")
    assert v.value is None and "raw" in v.display()


def test_o2_sensor_dict():
    v = decode_pid(0x14, bytes([90, 0xFF]))
    assert v.value == {"V": 0.45}


@pytest.mark.parametrize(
    "raw,code",
    [
        ("0171", "P0171"),
        ("0300", "P0300"),
        ("1234", "P1234"),
        ("4123", "C0123"),
        ("8001", "B0001"),
        ("C100", "U0100"),
        ("D234", "U1234"),
        ("2A8F", "P2A8F"),
    ],
)
def test_dtc_decode(raw, code):
    assert decode_dtc(bytes.fromhex(raw)) == code


def test_dtc_payload_can_count_byte():
    assert parse_dtc_payload(bytes.fromhex("43020171 0300".replace(" ", ""))) == ["P0171", "P0300"]
    assert parse_dtc_payload(bytes.fromhex("4300")) == []


def test_dtc_payload_non_can_padding():
    data = bytes.fromhex("430171030000000000")[:7]
    assert parse_dtc_payload(data, can=False) == ["P0171", "P0300"]


def test_readiness_spark():
    r = decode_readiness(bytes([0x82, 0x07, 0x65, 0x05]))
    assert r.mil_on and r.dtc_count == 2 and not r.diesel
    by = {m.name: m for m in r.monitors}
    assert by["Catalyst"].supported and not by["Catalyst"].complete
    assert by["Oxygen sensor"].supported and by["Oxygen sensor"].complete
    assert not by["EGR system"].supported
    assert not r.ready


def test_readiness_diesel():
    r = decode_readiness(bytes([0x00, 0x0F, 0x40, 0x00]))
    assert r.diesel
    assert any(m.name == "PM filter" and m.supported for m in r.monitors)
    assert r.ready


def test_describe_unknown_never_guessed():
    assert describe("P0171") == ("System Too Lean (Bank 1)", True)
    text, known = describe("P1A2B")
    assert not known and text.startswith("unknown")
    text, known = describe("P0999")
    assert not known and text.startswith("unknown")


async def test_discover_and_cache(session):
    obd = Obd2(session)
    sup = await obd.discover_pids()
    assert 0x0C in sup[0x7E8] and 0x1C in sup[0x7E9]
    assert 0x60 not in sup[0x7E8]  # 0x40 bitmap says "no more"


async def test_batching_six_per_request(session, mock):
    obd = Obd2(session)
    await obd.discover_pids()
    mock.sent.clear()
    pids = [0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10, 0x11, 0x42]
    vals = await obd.read_pids(pids)
    assert {v.pid for v in vals} == set(pids)
    obd_cmds = [c for c in mock.sent if not c.startswith("AT")]
    assert len(obd_cmds) == 2  # 6 + 2
    # uncalibrated: multi-frame answer → no count digit; single-frame answer → "1"
    assert obd_cmds == ["0104050C0D0F10", "0111421"]


async def test_dtcs_freeze_vin(session):
    obd = Obd2(session)
    await obd.discover_pids()
    dtcs = await obd.read_dtcs()
    assert {(d.code, d.status) for d in dtcs} >= {
        ("P0171", "stored"),
        ("P0300", "stored"),
        ("P0420", "pending"),
        ("P0171", "permanent"),
    }
    ff = await obd.freeze_frame()
    assert ff[0].dtc == "P0171" and any(v.pid == 0x0C for v in ff[0].values)
    vi = await obd.vehicle_info()
    assert vi.vin == "MOCK0VIN000E87001"
    assert vi.calibration_ids == ["MOCKCAL000000001"]


async def test_count_digit_calibration_messages(session, mock):
    obd = Obd2(session)
    await obd.discover_pids()
    assert await obd.calibrate_count_digit() is True
    mock.sent.clear()
    await obd.read_pids([0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10])
    assert next(c for c in mock.sent if not c.startswith("AT")).endswith("1")


async def test_count_digit_calibration_frames():
    from carly_scanner.core.session import Session
    from carly_scanner.core.transport.mock_elm import MockElm

    m = MockElm(count_mode="frames")
    s = Session(m)
    await s.connect()
    obd = Obd2(s)
    await obd.discover_pids()
    assert await obd.calibrate_count_digit() is False
    m.sent.clear()
    pids = [0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10]
    vals = await obd.read_pids(pids)
    assert {v.pid for v in vals} == set(pids)  # nothing truncated
    cmds = [c for c in m.sent if not c.startswith("AT")]
    assert cmds == ["010405000C0D0F10"[:2] + "04050C0D0F10"]  # no count digit
    # single-frame answers still get the digit
    m.sent.clear()
    await obd.read_pids([0x0D])
    assert [c for c in m.sent if not c.startswith("AT")] == ["010D1"]
    await s.close()
