# PROGRESS — Carly BMW OBD scanner

## TODO (autonom natkørsel)
- [ ] 0. Projektopsætning (pyproject, venv, git, LICENSE)
- [ ] 1. Transport-lag: base, mock_elm, carly_ble, generic_elm (serial/TCP)
- [ ] 2. Sikkerhedsvagt (whitelist af kommandoer mod rigtig hardware)
- [ ] 3. ELM-svarparser + ISO-TP reassembly (core/isotp.py)
- [ ] 4. Session: init, protokol-detektion, kommando-kø, PID-cache
- [ ] 5. OBD2: modes 01-0A, PID-afkodning, readiness, freeze frame, VIN, DTC
- [ ] 6. Generisk P-kode-ordbog (kun verificerbare koder)
- [ ] 7. Sessionslog (JSONL) + log-browser
- [ ] 8. Textual TUI: status, live data, DTC, log, rå-konsol, ryd-DTC m. bekræftelse
- [ ] 9. Fase 2: core/uds.py (0x10/0x19/0x22, read-only) + KWP2000-læsning
- [ ] 10. Fase 2: profiles/bmw (D-CAN adressering, modul-scan, multi-modul DTC, stubs)
- [ ] 11. README, LICENSE
- [ ] 12. Selv-fejlsøgningsrunder (tests, ruff, mypy, review, profilering)

## Log
