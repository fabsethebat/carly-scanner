# Technical notes

Design decisions and findings from building and debugging the tool. User-facing changes are
in [`CHANGELOG.md`](../CHANGELOG.md); this file keeps the "why".

## Layering

`profiles/bmw` (job level) → `core/uds.py` / `core/obd2.py` (services) → `Session` (queue,
caching, safety) → `Transport` (bytes). This mirrors EdiabasLib/Deep OBD (job interpreter over
an interface layer over the adapter) without their SGBD files.

## EdiabasLib / Deep OBD (GPL-3.0 — read as reference only, no code copied)

- A stock ELM327 (v1.4b/1.5/2.1) supports **only D-CAN** (BMW from 03/2007). K-line / DS2 /
  KWP needs replacement firmware. ARM-cloned ELMs are "often not 100% compatible".
- BLE isn't covered there (Bluetooth SPP, WiFi, USB only) — hence our own transport
  abstraction instead of a BLE→serial bridge.
- An E87 built before 03/2007 most likely has no BMW modules on the OBD socket's CAN, only
  emissions OBD (0x7DF/0x7E8). If the BMW scan returns 0 modules, that is the first suspect.

## Why not udsoncan / can-isotp

Both expect a raw CAN interface (socketcan etc.). The ELM327 does ISO-TP in firmware and only
exposes "send payload / print frames", so their transport layer doesn't fit. We use thin
implementations of the standardised parts (NRC names, DTC status bits from ISO 14229).

## D-CAN addressing

`ATSH6F1` + `ATCEA<addr>` + `ATCRA6xx` + custom flow control (`ATFCSH6F1`,
`ATFCSD<addr>300000`, `ATFCSM1`). Everything is cached, so switching modules costs only the
AT commands that change. Discovery = TesterPresent `3E 00` without FC setup (single-frame
answer). The parser strips the extended-address byte only if it is 0xF1 (a PCI byte can never
start with 0xF), so it works whether or not the ELM shows that byte.

**Addressing-aware guard.** `check_command()` is stateless and judges `payload[0]` as the
service. With header 0x6xx and no `ATCEA` the ELM puts the PCI first; a module reads the PCI as
its address and `payload[1]` as the service (`02 11 01` = OBD 02 to the guard, ECUReset to the
module). `Session.command()` therefore refuses payloads while the header is 0x6xx or unknown
and the extended address is off or unknown. The check runs under the session lock.

## Session / concurrency

- `Session.transaction()` (re-entrant per task) holds the adapter across "set addressing +
  request". Before it existed, live polling could switch headers in the middle of a BMW
  request; a test proves that bug without the fix.
- After a timeout the session never sends a bare CR (the ELM would repeat the previous
  command, which could be mode 04); it only waits briefly for a late prompt.
- Reconnect: cancelled workers are awaited before the session closes; `Transport.close()`
  wakes blocked readers; `open()` clears the buffer and `connect()` drains late input.
  `read_until_prompt` uses `asyncio.timeout` because `asyncio.wait_for` on Python 3.11 can
  swallow a cancellation that races with completion — the "cancelled" poll worker then kept
  reading the old link while holding the session lock.

## ELM response-count digit

Unknown whether an ELM counts ISO-TP messages or CAN frames. If frames, a 6-PID batch would be
truncated. So the digit is only used for single-frame answers unless a read-only calibration
on connect proves multi-frame is safe. The mock can simulate both behaviours.

## BLE transport (Carly Universal)

Service 0xFFE0 / characteristic 0xFFE1, ELM327 v1.4 ASCII, `\r`-terminated, responses end with
`>`. Writes are always ≤20 bytes (many BLE-UART bridges drop larger writes even with a big
MTU). Auto-select prefers a name containing "Carly", then advertised 0xFFE0, then RSSI (so a
neighbour's adapter isn't picked by signal strength). Scan/notify errors become
`TransportError` with a hint (`bluetoothctl power on`). The transport was written from the
given parameters and is tested only against a fake Bleak client.

## Safety guard history

- CR/LF injection: the guard normalised away CR/LF but the session sent the original string,
  so `"0100\r2701"` passed as service 0x01 while the adapter would have run 0x27 too. All
  control characters and `>` are now rejected.
- `ATCAF0` (raw CAN) is blocked: payload bytes would bypass the service check.

## Performance (`python -m carly_scanner bench`, mock: 30 ms round trip, 50 ms tail wait)

| Variant | ms/cycle | Hz | cmd/cycle |
|---|---:|---:|---:|
| Naive: 1 PID per request, no count digit | 964 | 1.0 | 12 |
| Batch ≤6 PIDs, digit on single-frame only | 161 | 6.2 | 2 |
| Batch + calibrated count digit | 61 | 16.5 | 2 |

Host CPU (parse + decode + mock) is ~0.7 ms/cycle; the bottleneck is bus/BLE round trips.

## TUI

- Workers run with `exit_on_error=False`; failures go to the console and a notification, so
  garbled adapter data can't kill the app. Live polling catches everything and continues.
- Reconnect must `await remove_children()` before re-mounting gauges (`DuplicateIds`).
- Layout uses Textual breakpoints (`-narrow/-medium/-wide`, `-short/-tall`). A widget's
  `DEFAULT_CSS` is scoped, so `Screen.-short Gauge` rules live in the app CSS.
- The header title uses " · ": Textual's " — " is ambiguous-width and some terminals draw it
  over the preceding space.
- Screenshots: `python docs/screenshots/capture.py OUT_DIR` (mock only).

## Open questions (need the real car)

1. BLE transport against the real Carly adapter.
2. Count-digit behaviour on multi-frame answers (calibration result in the console).
3. `ATCEA` + custom flow control on the Carly firmware.
4. All module names/addresses (`profiles/bmw/modules.py`).
5. KWP2000 DTC status byte meaning.
6. BMW fault texts (none shipped; users can supply their own).

Next steps after a successful test: move confirmed modules to `verified`; then possibly UDS
0x22 DID reads — only for DIDs that can be verified.
