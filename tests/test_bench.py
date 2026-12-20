from carly_scanner.bench import run_bench


async def test_bench_runs(capsys):
    assert await run_bench(cycles=1) == 0
    out = capsys.readouterr().out
    assert "Speed-up" in out and "Host CPU" in out
