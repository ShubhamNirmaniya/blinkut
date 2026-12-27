import asyncio

from src.jobs.runner import Job, JobRunner


async def test_a_failing_run_does_not_stop_the_job() -> None:
    runs = 0
    done = asyncio.Event()

    async def flaky() -> None:
        nonlocal runs
        runs += 1
        if runs == 1:
            raise RuntimeError("boom")
        done.set()

    runner = JobRunner([Job("flaky", 0, flaky)])
    runner.start()
    await asyncio.wait_for(done.wait(), timeout=2)
    await runner.stop()
    assert runs >= 2
