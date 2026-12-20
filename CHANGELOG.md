# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] — unreleased

First release. Read-only OBD-II + BMW D-CAN diagnostics for ELM327-compatible adapters,
primarily the Carly Universal over Bluetooth LE.

### Features

**Generic OBD-II**
- Live data: ~100 mode 01 PIDs (SAE J1979 formulas/units), batched requests (≤6 PIDs) with
  the ELM response-count digit, calibrated on connect — ~16× faster than one PID per request.
- Trouble codes: stored (03), pending (07), permanent (0A); dictionary of 136 well-established
  generic SAE J2012 codes, everything else shown as "unknown".
- Readiness monitors, freeze frame (02), vehicle info (09: VIN, CALID, ECU names).
- Clear codes (04): mock only, or a real car with `--allow-clear-dtc` + confirmation.

**BMW D-CAN** (everything BMW-specific is marked UNVERIFIED)
- Tester 0x6F1 + ISO-TP extended addressing (`ATCEA`) + custom flow control.
- Per-generation module tables: E-series D-CAN (03/2007+) and F-series; `--chassis auto|e|f|g`.
  `auto` reads only the model year (VIN position 10) and falls back to the E table when the
  generation isn't clear. Pre-2007 E-series: K-line warning (engine OBD-II only). G-series:
  DoIP warning, no module table.
- Quick scan (table candidates) and full scan 0x00–0x7F (independent of the table).
- Fault memory per module: UDS 0x19 02 with KWP2000 0x18 fallback; per-module summary line
  (address, label, dialect, DTC count, error).
- Optional user fault texts in `~/.config/carly_scanner/bmw_dtc_texts.json`.
- Write functions (CBS reset, coding, coding backup, adaptation reset) are stubs only.

**Safety**
- Whitelist guard for every command: read services only, no adapter-firmware commands,
  no control characters / multi-command strings, no `ATCAF0`.
- Addressing-aware check: no diagnostic payload under a 0x6xx (or unknown) header without
  `ATCEA` (the module would read the bytes shifted by one).
- Adapter-state cache follows every AT command and is reset by `ATZ`/`ATWS`/`ATD`.
- After a timeout an empty CR is never sent (the ELM327 would repeat the last command).

**Tooling**
- Textual TUI (Live · Trouble codes · Vehicle · BMW · Logs) with an always-available raw
  console; layout adapts down to 80×24.
- Headless `dump`, `scan-ble`, `bench`; JSONL session logs with a built-in browser.
- Transports: Carly BLE (0xFFE0/0xFFE1), serial ELM327, WiFi ELM327 (TCP), mock adapter with
  simulated E87 / pre-2007 E-series / F-series cars.

### Fixed (during release prep)
- Reconnect (`ctrl+r`) race: cancelled workers were not awaited before the session closed,
  the mock did not wake a blocked reader on close, and on Python 3.11 `asyncio.wait_for` could
  swallow the cancellation — a stale multi-frame answer from the old connection then surfaced
  as `timeout waiting for '>'`. Workers are now awaited, readers use `asyncio.timeout`, input
  is cleared on open and drained after connect.

### Verified on real hardware

Target: 2009 BMW E87 120d + Carly Universal (BLE), Linux + BlueZ.

> **TODO before tagging — fill in from the first real test.** Nothing in this repository
> records a run against real hardware yet; every item below is still **unverified**.
> Tick what worked and paste the session log path / notes.

- [ ] `scan-ble` finds the adapter (BLE UUIDs, write-without-response, 20-byte chunks)
- [ ] `dump --ble`: adapter init, protocol 6, VIN, live PIDs, generic DTCs, readiness
- [ ] Response-count digit calibration result ("count digit OK" / "single-frame only")
- [ ] `dump --ble --bmw`: `ATCEA` + custom flow control accepted by the Carly firmware
- [ ] Module list and DTCs match the Carly app (move confirmed names to `verified`)
- [ ] KWP2000 status byte meaning

### Known limitations
- All BMW module names/addresses, KWP status meanings and BMW fault texts are unverified;
  BMW codes are shown as hex unless you supply your own texts.
- Pre-03/2007 E-series modules (K-line, DS2/KWP) are not reachable with a stock ELM327/Carly
  adapter; K-line is not attempted.
- G-series module diagnostics (DoIP/Ethernet) are not implemented.
- No writes of any kind: coding, service resets and adaptations are stubs.
- BLE is tested only on Linux + BlueZ; Windows and macOS are untested.
- If `ATCEA` doesn't work on an adapter, the only alternative is raw CAN (`ATCAF0`) with an
  own ISO-TP layer — deliberately blocked by the safety guard for now.

[0.1.0]: https://github.com/fabsethebat/carly-scanner/releases/tag/v0.1.0
