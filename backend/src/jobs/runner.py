"""Supervises a worker process's background jobs."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Self
from uuid import uuid4

from src.base.logging import correlation_id

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    name: str
    interval_seconds: float
    run_once: Callable[[], Awaitable[None]]
    failure_pause_seconds: float = 0.0


class JobRunner:
    """Runs each job on its interval. A failing run is logged and tried again."""

    def __init__(self, jobs: list[Job]) -> None:
        self._jobs = jobs
        self._tasks: list[asyncio.Task[None]] = []

    async def __aenter__(self) -> Self:
        self.start()
        return self

    async def __aexit__(self, *error: object) -> None:
        await self.stop()

    def start(self) -> None:
        self._tasks = [asyncio.create_task(self._loop(job)) for job in self._jobs]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _loop(self, job: Job) -> None:
        while True:
            correlation_id.set(f"job-{job.name}-{uuid4().hex[:8]}")
            pause = job.interval_seconds
            try:
                await job.run_once()
            except Exception:
                logger.exception("job failed", extra={"fields": {"job": job.name}})
                pause = max(pause, job.failure_pause_seconds)
            await asyncio.sleep(pause)
