# PROGRESS — Carly BMW OBD scanner

## TODO (autonom natkørsel)
- [x] 0. Projektopsætning (pyproject, venv, git, LICENSE)
- [x] 1. Transport-lag: base, mock_elm, carly_ble, generic_elm (serial/TCP)
- [x] 2. Sikkerhedsvagt (whitelist af kommandoer mod rigtig hardware)
- [x] 3. ELM-svarparser + ISO-TP reassembly (core/isotp.py)
- [x] 4. Session: init, protokol-detektion, kommando-kø, PID-cache
- [x] 5. OBD2: modes 01-0A, PID-afkodning, readiness, freeze frame, VIN, DTC
- [x] 6. Generisk P-kode-ordbog (kun verificerbare koder)
- [x] 7. Sessionslog (JSONL) + log-browser
- [x] 8. Textual TUI: status, live data, DTC, log, rå-konsol, ryd-DTC m. bekræftelse
- [ ] 9. Fase 2: core/uds.py (0x10/0x19/0x22, read-only) + KWP2000-læsning
- [ ] 10. Fase 2: profiles/bmw (D-CAN adressering, modul-scan, multi-modul DTC, stubs)
- [~] 11. README, LICENSE (fase 1-version skrevet)
- [ ] 12. Selv-fejlsøgningsrunder (tests, ruff, mypy, review, profilering)

## Log

### 2026-12-17 — Opstart
- **VIGTIGT:** `carly_elm.py` fandtes ikke — hverken i `~/Work/carly` (mappen fandtes ikke)
  eller andre steder på disken. Carly-BLE-transporten (`core/transport/carly_ble.py`) er
  derfor skrevet fra bunden ud fra de oplyste parametre (service 0xFFE0 / char 0xFFE1,
  ELM327 v1.4 ASCII, `\r`-termineret, svar afsluttet af `>`). Den er **ikke** kørt mod
  rigtig adapter (forbudt i natkørslen) → første rigtige test bør være `scan-ble` + `dump --ble`.
- Python 3.13 venv i `.venv` (uv). Deps: textual 8, bleak, pyserial; dev: pytest, ruff, mypy.

### Fase 1 færdig
- Transport-lag: `Transport`-base med fælles `>`-framing; mock, BLE, serial, TCP.
- Sikkerhedsvagt (`core/safety.py`) som whitelist; testet med 60+ parametriserede cases.
- ISO-TP/ELM-parser: headers on/off, med/uden mellemrum, 11/29-bit, interleavede ECU'er,
  CAN extended addressing, sekvensfejl, padding, ELM-fejltekster.
- Session: init (ATZ/E0/L0/S0/H1/AT1/SPx), protokol-detektion via 0100+ATDPN,
  asyncio.Lock-serialiseret kø, ATSH/ATCEA/ATCRA-cache, rå-log med latenstid,
  timeout-recovery der aldrig sender en tom CR.
- OBD2: modes 01/02/03/04/07/09/0A, ~100 PIDs med J1979-formler, readiness (gnist + diesel),
  freeze frame, VIN/CALID/ECU-navn. PID-support caches pr. ECU (0100/0120/0140…);
  batching op til 6 PIDs pr. forespørgsel + ELM-svartælle-ciffer når antallet af svarende
  ECU'er er kendt (sparer adapterens ventetid).
- Generisk DTC-ordbog: 136 koder (kun veletablerede SAE J2012-koder). Alt andet → "ukendt".
- Sessionslog: JSONL pr. session (vehicle_info, dtc_snapshot, readiness, freeze_frame, clear…).
- Textual TUI: statuslinje (MOCK/RIGTIG farvekodet), 5 faner, gauges, DTC-liste m. farvet
  status, readiness, freeze frame, køretøjsinfo, log-browser, altid-synlig rå-konsol.
- Ryd-DTC: bekræftelsesdialog; blokeret mod rigtig hardware uden `--allow-clear-dtc`.
- Tests: 123 grønne (inkl. headless Textual-pilot-tests). ruff + mypy rene.
