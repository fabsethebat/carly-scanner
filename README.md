# Carly Scanner

Read-only OBD-II + BMW D-CAN diagnoseprogram (Textual TUI) til ELM327-kompatible
adaptere — primært **Carly Universal** over Bluetooth LE, men også serielle
(USB / rfcomm) og WiFi ELM327-kloner. Bygget og testet mod en simuleret adapter
(mock) så alt kan køres uden bil.

## Installation

```bash
cd ~/Work/carly
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev,serial]"
# eller: python -m venv .venv && .venv/bin/pip install -e ".[dev,serial]"
```

## Start

```bash
# MOCK (standard, sikker): simuleret ELM327 v1.4 + simuleret E87
.venv/bin/python -m carly_scanner

# RIGTIG Carly-adapter over BLE (auto-scan efter 0xFFE0 / "Carly"-navn)
.venv/bin/python -m carly_scanner --ble
.venv/bin/python -m carly_scanner --ble AA:BB:CC:DD:EE:FF    # fast adresse
.venv/bin/python -m carly_scanner scan-ble                   # list adaptere i nærheden

# Andre ELM327-adaptere
.venv/bin/python -m carly_scanner --serial /dev/rfcomm0
.venv/bin/python -m carly_scanner --tcp 192.168.0.10:35000

# Headless rapport (ingen TUI) — godt til første test i bilen
.venv/bin/python -m carly_scanner dump --ble
.venv/bin/python -m carly_scanner dump --ble --bmw          # + BMW-modulscan

# Hastigheds-benchmark (kun mock)
.venv/bin/python -m carly_scanner bench
```

Vigtige flag:

| Flag | Betydning |
|---|---|
| `--protocol 6` | ELM-protokol (standard 6 = ISO 15765-4 CAN 11-bit 500k, som E87). `auto` = ATSP0 |
| `--allow-clear-dtc` | Tillad OBD mode 04 (ryd fejlkoder) mod **rigtig** bil. Uden flaget blokeres 04 altid mod rigtig hardware. Der vises altid en bekræftelsesdialog. |
| `--log-dir DIR` | Hvor sessionslogs gemmes (standard `~/.local/share/carly_scanner/sessions`) |
| `--no-log` | Gem ingen sessionslogs |
| `--mock-latency S` | Mock: simuleret rundtur pr. forespørgsel |

### Før første test i bilen

1. Tænding ON (motor kan køre). Adapteren i OBD-stikket, LED tændt.
2. Bluetooth tændt på PC'en (`bluetoothctl power on`). BLE kræver **ingen parring**.
3. Luk Carly-appen på telefonen — adapteren tager kun én forbindelse ad gangen.
4. Kør `python -m carly_scanner scan-ble`, derefter `dump --ble`, derefter TUI'en.

## TUI

| Tast | Funktion |
|---|---|
| `1`–`5` | Faner: Live · Fejlkoder · Køretøj · BMW · Logs |
| `r` | Læs fejlkoder (stored/pending/permanent), readiness og freeze frame |
| `c` | Ryd fejlkoder (bekræftelse; blokeret mod rigtig bil uden `--allow-clear-dtc`) |
| `p` | Pause/start live-data |
| `F2` | Rå-konsol: normal → stor → skjult |
| `F3` | Vis/skjul live-polling i rå-konsollen |
| `ctrl+l` / `ctrl+r` | Ryd konsol / genforbind |
| `q` | Afslut |

Rå-konsollen nederst viser **hver** kommando sendt (→) og svaret (←) med
latenstid. Blokerede kommandoer vises med rødt ✖.

## BMW (fase 2) — UVERIFICERET

Fanen **4 BMW** (eller `dump --bmw`) adresserer E-seriens D-CAN-moduler: tester 0x6F1,
modul-adresse som ISO-TP extended address (`ATCEA`), svar på 0x600+adresse.

- `s` hurtig-scan (9 kandidat-adresser) · `S` fuld scan 0x00–0x7F · `m` læs fejlhukommelse
- Fejlkoder læses med UDS 0x19 02, med fallback til KWP2000 0x18 (ældre E-moduler).
- **Alt BMW-specifikt er markeret UVERIFICERET**: modulnavne, adresser, KWP-statusbits.
  BMW-fejlkoder vises kun som hex + rå bytes — programmet har ingen BMW-fejltekster.
- D-CAN findes på OBD-stikket fra **03/2007**. Svarer ingen moduler på en ældre E87, er
  det sandsynligvis årsagen (generisk OBD virker stadig).
- Service/CBS-reset, kodning m.m. er **ikke implementeret** (kræver writes).

Bekræft et modulnavn ved at sammenligne med et kendt værktøj, og flyt det så fra
`CANDIDATES` til `VERIFIED` i `carly_scanner/profiles/bmw/modules.py`.

## Hastighed

`python -m carly_scanner bench` (mock, 30 ms rundtur, 12 PIDs): naiv polling 1,0 Hz →
batching 6,2 Hz → batching + kalibreret ELM-svartælle-ciffer 16,5 Hz.
PID-support caches pr. ECU, og ATSH/ATCEA/ATCRA/flow-control-tilstand caches så der
ikke sendes overflødige AT-kommandoer.

## Fejlfinding

| Symptom | Prøv |
|---|---|
| `no Carly/ELM BLE adapter found` | Tænding på? Carly-appen lukket? `bluetoothctl power on`, `scan-ble` |
| `BLE scan failed … bluetoothctl` | Bluetooth er slukket / bluetoothd kører ikke |
| `NO DATA` på alt | Tænding ON; prøv `--protocol auto` |
| Timeouts i konsollen | Kør `dump` og send rå-konsollen / sessionsloggen med |
| BMW: 0 moduler | Bil før 03/2007 (ingen D-CAN), eller adapterens firmware håndterer ikke `ATCEA` |

Sessionslogs (JSONL) ligger i `~/.local/share/carly_scanner/sessions/` og kan browses i fanen **5 Logs**.

## Sikkerhed (read-only)

Alt der sendes til adapteren går gennem `core/safety.py`, som er en **whitelist**:

- Kun læse-services: OBD 01/02/03/06/07/09/0A, UDS 0x10 (kun default/extended
  session), 0x19, 0x22, 0x3E; KWP2000 0x17/0x18/0x1A/0x21.
- Alt andet afvises — bl.a. UDS 0x2E/0x27/0x31/0x11/0x14/0x28/0x2F/0x3B/0x34-37/0x85,
  OBD 08, samt adapter-firmwarekommandoer (AT@BL, ATBLUS, AT HEALTH, ATPP, ATBRD, ATCAF0, ST/VT-udvidelser).
- OBD 04 (ryd) kun mod mock, eller mod rigtig bil med `--allow-clear-dtc` + bekræftelse.
- Efter en timeout sendes **aldrig** en tom CR (ELM327 gentager så forrige kommando).

## Arkitektur

```
carly_scanner/
  core/transport/   base (Transport + '>'-framing), carly_ble, generic_elm (serial/TCP), mock_elm
  core/safety.py    kommando-whitelist (eneste vej ud til adapteren)
  core/isotp.py     ELM-svarparser + ISO-TP-reassembly pr. CAN-ID (headers on/off, 11/29-bit, ext. addr.)
  core/session.py   init, protokol-detektion, serialiseret kommando-kø, rå-log, ATSH/ATCEA-cache
  core/obd2.py      modes 01-0A, PID-tabel m. formler/enheder, readiness, freeze frame, VIN, DTC
  core/uds.py       UDS/KWP2000 read-only klient (fase 2)
  core/logstore.py  JSONL-sessionslogs
  data/             generisk DTC-ordbog
  profiles/bmw/     BMW D-CAN adressering, modulscan, multi-modul DTC, stubs (fase 2)
  scanner.py        controller (bruges af både TUI og headless CLI)
  ui/               Textual TUI
tests/              mock-baserede tests (pytest)
```

## Udvikling

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check carly_scanner tests && .venv/bin/mypy carly_scanner
```

Licens: MIT (se `LICENSE`). Ingen BMW-proprietære datafiler (SGBD/SP-DATEN) og
ingen GPL-kode er inkluderet.
