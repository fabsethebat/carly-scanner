"""Speed benchmark of the live-data path (mock only — never touches hardware).

Simulated costs per request: ``latency`` (BLE round trip + ECU answer) and
``tail`` (the ELM327 waiting for further ECUs when no response count is
given). Real-world values vary per adapter; the *ratios* are what matter.
"""

from __future__ import annotations

import cProfile
import io
import pstats
import time
from collections.abc import Awaitable, Callable

from carly_scanner.core.obd2 import Obd2
from carly_scanner.core.session import Session
from carly_scanner.core.transport.mock_elm import MockElm

PIDS = [0x0C, 0x0D, 0x05, 0x04, 0x11, 0x10, 0x0F, 0x42, 0x06, 0x07, 0x0B, 0x0E]
LATENCY = 0.030
TAIL = 0.050


async def _setup(latency: float, tail: float) -> tuple[Session, Obd2, MockElm]:
    m = MockElm(latency=latency, tail_wait=tail)
    s = Session(m)
    await s.connect()
    obd = Obd2(s)
    await obd.discover_pids()
    return s, obd, m


async def _naive(obd: Obd2) -> None:
    """One PID per request, no response count (how simple ELM tools poll)."""
    for p in PIDS:
        await obd.s.request(bytes([0x01, p]))


async def _measure(
    name: str, fn: Callable[[Obd2], Awaitable[None]], obd: Obd2, m: MockElm, cycles: int
) -> tuple[float, float]:
    await fn(obd)  # warm-up
    sent0 = len(m.sent)
    t0 = time.perf_counter()
    for _ in range(cycles):
        await fn(obd)
    dt = (time.perf_counter() - t0) / cycles
    reqs = (len(m.sent) - sent0) / cycles
    print(f"  {name:<44} {dt * 1000:7.1f} ms/cyklus  {1 / dt:6.1f} Hz  {reqs:4.1f} kmd/cyklus")
    return dt, reqs


async def run_bench(cycles: int = 10) -> int:
    print(
        f"Live-cyklus med {len(PIDS)} PIDs, mock latency {LATENCY * 1000:.0f} ms, "
        f"ELM tail-wait {TAIL * 1000:.0f} ms\n"
    )
    s, obd, m = await _setup(LATENCY, TAIL)
    base, _ = await _measure("naiv: 1 PID/forespørgsel, intet tælle-ciffer", _naive, obd, m, cycles)

    async def batched(o: Obd2) -> None:
        await o.read_pids(PIDS)

    obd.count_multiframe_ok = False
    b1, _ = await _measure("batch ≤6 PIDs, ciffer kun på single-frame", batched, obd, m, cycles)
    await obd.calibrate_count_digit()
    b2, _ = await _measure(
        f"batch + kalibreret tælle-ciffer (ok={obd.count_multiframe_ok})", batched, obd, m, cycles
    )
    print(f"\n  Speed-up: {base / b1:.1f}× (batch)   {base / b2:.1f}× (batch + ciffer)")
    await s.close()

    # CPU cost of the host side (parse + decode), no simulated latency.
    s, obd, m = await _setup(0.0, 0.0)
    pr = cProfile.Profile()
    n = 300
    t0 = time.perf_counter()
    pr.enable()
    for _ in range(n):
        await obd.read_pids(PIDS)
    pr.disable()
    cpu = (time.perf_counter() - t0) / n
    print(f"\nVært-CPU (mock uden latens): {cpu * 1000:.2f} ms pr. cyklus inkl. mock-emulering")
    out = io.StringIO()
    pstats.Stats(pr, stream=out).sort_stats("tottime").print_stats(8)
    print("\n".join(out.getvalue().splitlines()[:22]))
    await s.close()
    return 0
