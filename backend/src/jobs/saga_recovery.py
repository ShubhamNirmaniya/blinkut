"""Times out overdue orders and finishes interrupted ones."""

from src.jobs.runner import Job
from src.service.checkout import CheckoutService


def saga_recovery_job(service: CheckoutService, interval_seconds: float) -> Job:
    return Job("saga_recovery", interval_seconds, service.recover)
