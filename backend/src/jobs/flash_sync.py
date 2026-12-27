"""Keeps the waiting room's list of flash products in step with the database."""

from src.jobs.runner import Job
from src.service.flash import FlashSaleService


def flash_sync_job(service: FlashSaleService, interval_seconds: float) -> Job:
    return Job("flash-sync", interval_seconds, service.sync)
