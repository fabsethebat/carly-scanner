from carly_scanner.core.isotp import parse_response


def test_single_frame_spaces_and_padding():
    r = parse_response("7E8 04 41 0C 1A F8 55 55 55\r\r", headers=True)
    assert len(r.messages) == 1
    m = r.messages[0]
    assert m.can_id == 0x7E8 and m.data == bytes.fromhex("410C1AF8")


def test_single_frame_no_spaces():
    r = parse_response("7E804410C1AF8", headers=True)
    assert r.messages[0].data == bytes.fromhex("410C1AF8")


def test_vin_multiframe():
    raw = "7E8 10 14 49 02 01 57 42 41\r7E8 21 41 42 43 44 45 46 47\r7E8 22 48 4A 4B 4C 4D 4E 31\r"
    r = parse_response(raw)
    assert len(r.messages) == 1
    d = r.messages[0].data
    assert len(d) == 0x14
    assert d[3:].decode() == "WBAABCDEFGHJKLMN1"


def test_interleaved_ecus_kept_apart():
    raw = "7E8 10 0B 41 00 BE 3F A8 13\r7E9 06 41 00 98 18 00 01\r7E8 21 00 00 00 00 00 00 00\r"
    r = parse_response(raw)
    ids = sorted(m.can_id for m in r.messages)
    assert ids == [0x7E8, 0x7E9]
    m8 = next(m for m in r.messages if m.can_id == 0x7E8)
    assert len(m8.data) == 11


def test_headers_off_multiframe():
    raw = "014\r0: 49 02 01 57 42 41\r1: 41 42 43 44 45 46 47\r2: 48 4A 4B 4C 4D 4E 31\r"
    r = parse_response(raw, headers=False)
    assert r.messages[0].data[3:].decode() == "WBAABCDEFGHJKLMN1"


def test_headers_off_single():
    r = parse_response("41 0C 1A F8\r", headers=False)
    assert r.messages[0].data == bytes.fromhex("410C1AF8")


def test_noise_and_errors():
    r = parse_response("SEARCHING...\rNO DATA\r")
    assert r.no_data and r.errors == ["NO DATA"]
    r = parse_response("SEARCHING...\r7E8 03 41 0D 32\r")
    assert r.messages[0].data == bytes.fromhex("410D32") and not r.errors


def test_sequence_error_reports_incomplete():
    raw = "7E8 10 14 49 02 01 57 42 41\r7E8 22 41 42 43 44 45 46 47\r"
    r = parse_response(raw)
    assert any("sequence" in e for e in r.errors)
    assert all(not m.complete for m in r.messages)


def test_29bit_headers():
    r = parse_response("18DAF110 03 41 0D 32\r", header_len=8)
    assert r.messages[0].can_id == 0x18DAF110
    r = parse_response("18 DA F1 10 03 41 0D 32\r", header_len=8)
    assert r.messages[0].data == bytes.fromhex("410D32")


def test_extended_addressing():
    raw = "612 F1 10 0A 59 02 FF 93 00\r612 F1 21 00 09 93 11 00 01\r"
    r = parse_response(raw, ext_addressing=True)
    m = r.messages[0]
    assert m.can_id == 0x612 and m.ext_addr == 0xF1
    assert m.data == bytes.fromhex("5902FF93000009931100")


def test_garbage_line_is_error_not_crash():
    r = parse_response("7E8 04 41 0C ZZ\r")
    assert r.errors and not r.messages


def test_extended_addressing_when_adapter_already_stripped_f1():
    raw = "612 10 0A 59 02 FF 93 00 00\r612 21 09 93 11 00 01 55 55\r"
    r = parse_response(raw, ext_addressing=True)
    assert r.messages[0].data == bytes.fromhex("5902FF93000009931100")


def test_truncated_single_frame_is_error():
    r = parse_response("7E8 06 41 0C 1A\r")
    assert r.errors and not r.messages
