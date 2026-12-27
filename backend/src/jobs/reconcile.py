"""Corrects the admission counter from the database."""

from src.jobs.runner import Job
from src.service.inventory import InventoryService


def reconcile_job(service: InventoryService, interval_seconds: float) -> Job:
    return Job("reconcile", interval_seconds, service.reconcile)
