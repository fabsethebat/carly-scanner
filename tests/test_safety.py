import pytest

from carly_scanner.core.safety import BlockedCommand, check_command

READS = [
    "ATZ",
    "AT Z",
    "ATE0",
    "ATH1",
    "ATSP6",
    "ATSPA6",
    "ATSH7DF",
    "ATSH6F1",
    "ATCEA12",
    "ATCEA",
    "ATCRA612",
    "ATCRA",
    "ATST32",
    "ATDPN",
    "ATRV",
    "AT@1",
    "0100",
    "010C0D",
    "010C0D1",
    "0902",
    "03",
    "07",
    "0A",
    "020200",
    "3E00",
    "1003",
    "1001",
    "190209",
    "22F190",
    "1A80",
    "1802FF00",
    "2101",
]
WRITES = [
    "AT@BL",
    "ATBLUS",
    "AT BLUS",
    "AT HEALTH",
    "ATHEALTH",
    "AT@3 ABC",
    "ATPP 0C SV 23",
    "ATPP0CON",
    "ATBRD23",
    "ATCAF0",
    "ATMA",
    "ATWM8110F13E",
    "2EF19001",
    "2701",
    "2702AABB",
    "3101FF00",
    "1101",
    "14FFFFFF",
    "1002",
    "1085",
    "2F123403",
    "3B9001",
    "3400",
    "3601",
    "3D12",
    "8502",
    "2800",
    "0801",
    "05",
    "STDI",
    "VTVERS",
    "hello",
    "",
]


@pytest.mark.parametrize("cmd", READS)
def test_reads_allowed_on_real(cmd):
    check_command(cmd, is_real=True)


@pytest.mark.parametrize("cmd", WRITES)
def test_writes_blocked_everywhere(cmd):
    with pytest.raises(BlockedCommand):
        check_command(cmd, is_real=True)
    with pytest.raises(BlockedCommand):
        check_command(cmd, is_real=False)
    with pytest.raises(BlockedCommand):
        check_command(cmd, is_real=True, allow_clear=True)


def test_mode04_mock_only_by_default():
    check_command("04", is_real=False)
    with pytest.raises(BlockedCommand):
        check_command("04", is_real=True)
    check_command("04", is_real=True, allow_clear=True)


def test_mode04_with_params_blocked():
    with pytest.raises(BlockedCommand):
        check_command("0401", is_real=False)


@pytest.mark.parametrize(
    "cmd", ["0100\r2701", "0100\n2EF190", "ATI\rAT@BL", "0100\x002701", "0100\t", "01>00"]
)
def test_multi_command_injection_blocked(cmd):
    with pytest.raises(BlockedCommand):
        check_command(cmd, is_real=False)
