"""Releases reservations whose hold time has passed."""

from src.jobs.runner import Job
from src.service.inventory import InventoryService


def expiry_job(service: InventoryService, interval_seconds: float) -> Job:
    return Job("expiry", interval_seconds, service.expire_due)
